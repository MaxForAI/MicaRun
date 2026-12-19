"""Measure the cost of changing FFN bit width between two real FastMetal steps."""
import io
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
import mlx.core as mx
import numpy as np
from micarun.catalog import read_catalog, valid
from micarun.machine import Mac, GIB
from micarun.motion_spec import MODEL
from micarun.wan import encode, Denoiser, noise
from micarun.wan_decoder import Decoder

PROMPTS = [
    "A calm turquoise wave curls onto a white sandy beach, with warm evening light on distant cliffs.",
    "清晨的雪山和松林倒映在平静的湖面，微风吹动细小的水波，镜头缓缓向前。",
    "A red vintage tram moves down an empty cobblestone street on a rainy evening. Reflections shimmer.",
]


class Experiment(Denoiser):
    def __init__(self, folder, text, shape):
        self.folder = folder
        self.bits = 8
        self.keys = {f"blocks.{i}.ffn.fc_{name}" for i in range(7,23) for name in ("in","out")}
        super().__init__(folder,text,shape)

    def linear(self, x, key):
        if self.bits == 8 or key not in self.keys:
            return super().linear(x,key)
        w = key+".weight"
        return mx.quantized_matmul(x,self.w[w],self.w[w+".scales"],self.w[w+".biases"],
                                   group_size=64,bits=self.bits)+self.w[key+".bias"]

    def change(self, bits):
        if self.bits != 8 and bits != 8:
            raise ValueError("Always requantize from verified 8-bit source")
        mx.synchronize()
        mx.clear_cache()
        mx.reset_peak_memory()
        before=mx.get_active_memory()
        start=time.monotonic()
        source=mx.load(str(self.folder / "dit.safetensors")) if bits==8 else None
        for key in sorted(self.keys):
            names=[key+".weight"+ext for ext in ("",".scales",".biases")]
            if source is not None:
                arrays=tuple(source[k] for k in names)
            else:
                x=mx.dequantize(*(self.w[k] for k in names), bits=8,group_size=64)
                arrays=mx.quantize(x,bits=bits,group_size=64)
                del x
            mx.eval(*arrays)
            self.w.update(zip(names,arrays))
        self.bits=bits
        del source
        mx.synchronize()
        mx.clear_cache()
        return dict(bits=bits,savedBytes=before-mx.get_active_memory(),
                    extraPeak=mx.get_peak_memory()-before,ms=round((time.monotonic()-start)*1000))


def ignore(*_):
    pass


def run(folder,prompt,seed):
    shape=(1,16,5,22,40)
    text=encode(folder,prompt,ignore)
    model=Experiment(folder,text,shape)
    def step(z,i):
        x=model.step(z,seed,i,ignore)
        mx.eval(x)
        return x
    first=step(noise(seed,0,shape),0)
    second=step(first,1)
    base=step(second,2)
    variants=[]
    for bits in (6,4):
        down=model.change(bits)
        changed=step(first,1)
        last=step(second,2)
        up=model.change(8)
        restored=step(second,2)
        assert mx.array_equal(restored,base).item()
        mid=step(changed,2)
        variants.append((bits,down,up,mid,last))
    del model
    mx.clear_cache()
    def rgb(z):
        with io.BytesIO() as buffer:
            Decoder(folder).decode(z,buffer,ignore)
            return np.frombuffer(buffer.getvalue(),np.uint8).astype(np.float32)
    reference=rgb(base)
    def measure(z):
        delta=rgb(z)-reference
        return dict(mae=round(float(np.mean(np.abs(delta))),3),
                    psnr=round(float(20*np.log10(255/np.sqrt(np.mean(delta**2)))),2),
                    relativeError=round(float(mx.sqrt(mx.mean((z-base)**2)/mx.mean(base**2)).item()),5))
    return dict(seed=seed,prompt=prompt,variants=[dict(bits=b,down=down,up=up,
                middleStep=measure(mid),lastStep=measure(last)) for b,down,up,mid,last in variants])


if __name__=="__main__":
    folder=ROOT/".build/video-pack"/MODEL
    assert valid(read_catalog(ROOT/"resources/catalog.json")[MODEL],folder)
    host=Mac()
    mx.set_cache_limit(128*1024**2)
    data=[]
    for i,prompt in enumerate(PROMPTS):
        if host.pressure()!="normal" or (host.available() or 0)<6*GIB:
            raise RuntimeError("Insufficient headroom for this experiment")
        row=run(folder,prompt,42+i)
        print(json.dumps(row,ensure_ascii=False),flush=True)
        data.append(row)
    Path(sys.argv[1]).write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n")
