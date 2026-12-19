"""Compare bounded and original decoder output for the same real speech features."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
sys.path.insert(0,str(ROOT/"tools"))
from micarun.catalog import read_catalog, valid
from micarun.routing import VOX
from micarun.voice_decode import VoxDecoder
from speech_smoke import TEXT, split_text


def compare(pack):
    import mlx.core as mx
    import numpy as np
    from mlx_audio.tts.utils import load_model

    model = read_catalog(ROOT/"resources/catalog.json")[VOX]
    if not valid(model, pack):
        raise ValueError("Expected a verified VoxCPM2 folder")
    mx.set_cache_limit(128*1024**2)
    net = load_model(pack, strict=True)
    measures = {}

    class Compare(VoxDecoder):
        def decode(self, z, sr_cond=None):
            mx.eval(z)
            measures.update(latents=z.shape[1], history=self.history, window=self.window)
            outputs = {}
            for name, fn in (("original", self.vae.decode), ("windowed", super().decode)):
                if name=="windowed":
                    mx.set_memory_limit(self.memory_hint)
                mx.synchronize()
                mx.clear_cache()
                mx.reset_peak_memory()
                start = time.monotonic()
                result = fn(z, sr_cond)
                mx.eval(result)
                measures[name] = dict(peakBytes=mx.get_peak_memory(),
                                      seconds=round(time.monotonic()-start,3))
                outputs[name] = np.asarray(result.astype(mx.float32)).copy()
                del result
            a,b = outputs.values()
            assert a.shape==b.shape and a.shape[0]==1
            assert z.shape[1]*self.decode_chunk_size <= a.shape[1] < (z.shape[1]+1)*self.decode_chunk_size
            diff = a-b
            measures.update(samples=a.size, maxDiff=float(np.max(np.abs(diff))),
                            rmsDiff=float(np.sqrt(np.mean(diff**2))),
                            referenceRMS=float(np.sqrt(np.mean(a**2))),
                            equalPCM=bool(np.array_equal(np.rint(a*32767),np.rint(b*32767))))
            print(json.dumps(measures,indent=2))
            assert measures["windowed"]["peakBytes"]<measures["original"]["peakBytes"]
            assert measures["rmsDiff"]<measures["referenceRMS"]*.0001
            assert measures["maxDiff"]<1/32767
            return mx.array(b)

    net.audio_vae = Compare(net.audio_vae)
    mx.random.seed(42)
    segment=split_text(TEXT)[0]
    for result in net.generate(text=segment, instruct="自然平静，清晰的普通话",
                               max_tokens=40+5*len(segment), verbose=False):
        assert result.sample_rate==48000
    assert "samples" in measures
    return measures


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--pack",type=Path,required=True)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                          HF_HOME=tmp, TOKENIZERS_PARALLELISM="false")
        values=compare(args.pack.resolve())
    if args.output:
        args.output.write_text(json.dumps(values,indent=2)+"\n")
