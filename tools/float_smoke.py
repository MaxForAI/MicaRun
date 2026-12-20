"""Exercise FP16 and BF16 layouts without fetching or retaining another model.

This expands a test fixture only to exercise the file formats. It does not
recover any original training precision, and is never used as a quality test.
Run with the staged Python and its native MLX runtime.
"""
import gc
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

os.environ.update(HF_HUB_OFFLINE="1",TOKENIZERS_PARALLELISM="false")
root=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(root))
from micarun.calibration import calibrate
from micarun.elastic import Dense,switch
from micarun.capabilities import inspect
from micarun.repack import convert, WEIGHTS, INDEX, metadata
import mlx.core as mx
from mlx_lm import load


def expand(src,folder,typ):
    cfg=json.loads((src/"config.json").read_bytes())
    q=cfg.pop("quantization")
    cfg.pop("quantization_config",None)
    weights=mx.load(str(src/WEIGHTS))
    for key in list(weights):
        if not key.endswith(".scales"):
            continue
        name=key[:-6]
        weights[name+"weight"]=mx.dequantize(weights[name+"weight"],weights.pop(key),
                                              weights.pop(name+"biases"),bits=q["bits"],
                                              group_size=q["group_size"]).astype(typ)
    weights={n:x.astype(typ) for n,x in weights.items()}
    mx.save_safetensors(str(folder/WEIGHTS),weights,metadata={"format":"mlx"})
    for name,blob in metadata(cfg,weights,sum(x.nbytes for x in weights.values())).items():
        (folder/name).write_bytes(blob)
    for p in src.iterdir():
        if p.is_file() and p.name not in ("config.json",INDEX,WEIGHTS,".micarun"):
            shutil.copyfile(p,folder/p.name)


def run(src,typ):
    with tempfile.TemporaryDirectory(prefix="MicaRun floating ") as temp:
        folder=Path(temp)
        expand(src,folder,typ)
        row=dict(id="unknown",kind="chat",bits=16,files=[dict(name=p.name,bytes=p.stat().st_size) for p in folder.iterdir()])
        inspect(row,folder)
        assert row["inspection"]["targets"]==[8,6,4,3]
        model,tok=load(folder,trust_remote_code=False,tokenizer_config={"local_files_only":True})
        ids=mx.array([[22,49,258,312]])
        orig=model(ids)
        mx.eval(orig)
        adapter=Dense(model,folder)
        # Simulate a layer rearranged by a loader. This must fail before
        # any replacement, even for the exact same shape, dtype and size.
        slot=next(iter(adapter.blocks.values()))[0][0]
        weight=slot.weight
        slot.current.weight=weight+mx.ones_like(weight)
        try:
            adapter.verify_sources()
            raise AssertionError("transformed source was accepted")
        except ValueError as ex:
            assert "transformed" in str(ex)
        slot.current.weight=weight
        del slot,weight
        note=calibrate(adapter,tok)
        assert note["counts"][1]
        change=switch(adapter,2)
        assert change["after"]<change["before"]
        assert not mx.array_equal(orig,model(ids)).item()
        switch(adapter,0)
        assert mx.array_equal(orig,model(ids)).item()
        del model,tok,adapter
        gc.collect()
        mx.clear_cache()
        target=folder/"test"
        target.mkdir()
        for p in folder.iterdir():
            if p.is_file() and p.name not in ("config.json",INDEX,WEIGHTS):
                shutil.copyfile(p,target/p.name)
        packed=convert(folder,target,16,8,lambda *_:None)
        lite,tok=load(target,trust_remote_code=False,tokenizer_config={"local_files_only":True})
        answer=lite(ids)
        assert answer.shape==orig.shape and mx.isfinite(answer).all().item()
        assert packed["bytes"]<(folder/WEIGHTS).stat().st_size
        print(json.dumps(dict(dtype=str(typ),counts=note["counts"],bytesFreed=change["before"]-change["after"],
                   exactRestore=True,mismatchRejected=True,sourceBytes=(folder/WEIGHTS).stat().st_size,copyBytes=packed["bytes"],
                   projections=packed["projections"],reloaded=True)),flush=True)


if __name__=="__main__":
    mx.set_cache_limit(32*1024**2)
    for dt in (mx.float16,mx.bfloat16):
        run(Path(sys.argv[2]),dt)
        gc.collect()
        mx.clear_cache()
