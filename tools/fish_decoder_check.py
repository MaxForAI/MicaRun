"""Check the Fish speech projection, decoder-only loader and streaming windows."""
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
from micarun.voice_load import fish_codec
from micarun.fish_decode import SpeechEmbedding, code_batches


def compare_projection(folder, config):
    import mlx.core as mx
    import mlx.nn as nn
    from mlx_audio.tts.models.fish_qwen3_omni.tokenizer import FishTokenizer, IM_END_TOKEN

    text = config["text_config"]
    full = nn.QuantizedEmbedding(text["vocab_size"],text["dim"],**config["quantization"])
    prefix = "model.embeddings."
    weights = [(k[len(prefix):],v) for k,v in mx.load(str(folder/"model.safetensors")).items()
               if k.startswith(prefix)]
    full.load_weights(weights,strict=True)
    mx.eval(full.parameters())
    stop = FishTokenizer(str(folder)).get_token_id(IM_END_TOKEN)
    first, last = config["semantic_start_token_id"], config["semantic_end_token_id"]
    sparse = SpeechEmbedding(full, min(first,stop), max(last,stop))
    errors = {}
    mx.random.seed(112)
    for length in (1,75,163):
        x = mx.random.normal((1,length,text["dim"])).astype(mx.bfloat16)
        a,b = full.as_linear(x)[:,-1:,:], sparse.as_linear(x)
        assert a.shape==b.shape
        delta = mx.abs(a-b)
        errors[str(length)] = max(delta[:,:,first:last+1].max().item(),delta[0,0,stop].item())
        assert errors[str(length)]==0
    return errors


def compare(folder):
    from mlx_audio.codec.models.fish_s1_dac import DAC
    import mlx.core as mx
    import numpy as np

    spec = read_catalog(ROOT/"resources/catalog.json")[FISH]
    if not valid(spec,folder,parallel=True):
        raise ValueError("Expected a verified Fish S2 Pro folder")
    mx.set_cache_limit(128*1024**2)
    config = json.loads((folder/"config.json").read_text())
    projection = compare_projection(folder,config)
    codec = DAC.from_pretrained(str(folder))
    mx.random.seed(42)
    n = 236
    codes = mx.random.randint(0,512,(1,10,n))
    mx.eval(codes)

    def decode(live=False):
        codec.reset_streaming_state()
        mx.synchronize()
        mx.clear_cache()
        mx.reset_peak_memory()
        active = mx.get_active_memory()
        started = time.monotonic()
        parts = []
        window = int(2*codec.sample_rate/codec.frame_length)
        intervals = (code_batches(range(n)) if live else
                     (range(i,min(i+window,n)) for i in range(0,n,window)))
        for interval in intervals:
            y = codec.streaming_step(codes[:,:,interval[0]:interval[-1]+1])
            mx.eval(y)
            parts.append(y)
        audio = mx.concatenate(parts,axis=2)
        signal = np.asarray(audio.astype(mx.float32)).copy()
        assert signal.shape==(1,1,n*codec.frame_length) and np.isfinite(signal).all()
        return (signal,dict(activeBytes=active, peakBytes=mx.get_peak_memory(),
                            elapsed=round(time.monotonic()-started,3),
                            framesPerWindow=[6,16] if live else window))

    base, original = decode()
    codec.reset_streaming_state()
    prepare_fish_decoder(codec)
    result, reduced = decode()
    assert np.array_equal(base,result)
    assert reduced["activeBytes"] < original["activeBytes"] and reduced["peakBytes"] < original["peakBytes"]
    del codec
    mx.clear_cache()
    codec = fish_codec(folder,config)
    same, _ = decode()
    assert np.array_equal(same,base)
    audio, streamed = decode(live=True)
    assert audio.shape==base.shape
    streamed["maxDiff"] = float(np.max(np.abs(audio-base)))
    streamed["rmsDiff"] = float(np.sqrt(np.mean((audio-base)**2)))
    assert streamed["maxDiff"] < 1e-4
    return dict(original=original,decodeOnly=reduced,syntheticFrames=n,identicalSamples=int(result.size),
                streaming=streamed,projectionMaxError=projection)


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
