"""Check that unloading the Fish reference encoder leaves the same decoder output."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
from micarun.catalog import read_catalog, valid
from micarun.routing import FISH
from micarun.voice_decode import prepare_fish_decoder


def compare(folder):
    from mlx_audio.codec.models.fish_s1_dac import DAC
    import mlx.core as mx
    import numpy as np

    spec = read_catalog(ROOT/"resources/catalog.json")[FISH]
    if not valid(spec,folder):
        raise ValueError("Expected a verified Fish S2 Pro folder")
    mx.set_cache_limit(128*1024**2)
    codec = DAC.from_pretrained(str(folder))
    mx.random.seed(42)
    n = 236
    codes = mx.random.randint(0,512,(1,10,n))
    mx.eval(codes)

    def decode():
        codec.reset_streaming_state()
        mx.synchronize()
        mx.clear_cache()
        mx.reset_peak_memory()
        active = mx.get_active_memory()
        started = time.monotonic()
        parts = []
        window = int(2*codec.sample_rate/codec.frame_length)
        for i in range(0,n,window):
            y = codec.streaming_step(codes[:,:,i:i+window])
            mx.eval(y)
            parts.append(y)
        audio = mx.concatenate(parts,axis=2)
        signal = np.asarray(audio.astype(mx.float32)).copy()
        assert signal.shape==(1,1,n*codec.frame_length) and np.isfinite(signal).all()
        return (signal,dict(activeBytes=active, peakBytes=mx.get_peak_memory(),
                            elapsed=round(time.monotonic()-started,3),framesPerWindow=window))

    base, original = decode()
    codec.reset_streaming_state()
    prepare_fish_decoder(codec)
    result, reduced = decode()
    assert np.array_equal(base,result)
    assert reduced["activeBytes"] < original["activeBytes"] and reduced["peakBytes"] < original["peakBytes"]
    return dict(original=original,decodeOnly=reduced,syntheticFrames=n,identicalSamples=int(result.size))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--pack",required=True,type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun DAC ") as folder:
        os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HOME=folder,
                          HF_HUB_DISABLE_TELEMETRY="1",TOKENIZERS_PARALLELISM="false")
        data=json.dumps(compare(args.pack.resolve()),indent=2)+"\n"
    print(data,end="")
    if args.output:
        args.output.write_text(data)
