"""Compare bounded and original decoder output for the same real speech features."""
import argparse
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
sys.path.insert(0,str(ROOT/"tools"))
from micarun.catalog import read_catalog, valid
from micarun.routing import VOX
from micarun.voice_decode import VoxDecoder
from micarun.voice_load import VoxTokenizer
from speech_smoke import TEXT, split_text


def compare_tokenizers(pack, model):
    """The lightweight tokenizer must produce exactly the same model IDs."""
    cases = ["你好，我是 MicaRun。", "自然，语速稍慢。 ~！☺️",
             "(自然、清晰的普通话)你好，今天天气很好，我们一起去公园散步。",
             "(A calm, clear English voice.)Today is a beautiful day. Let's take a walk in the park.",
             "  Hello 🌎", "☺️", "小明带了三张地铁票，他在下一站下车。",
             "2026年12月18日周五 :)", "🗼Ｂ ％韩语한글 네이티브。", " [sigh]  今日は 東京 に行きます。 "]
    rng = random.Random(42)
    for _ in range(1200):
        cases.append("".join(chr(rng.randint(0x4e00,0x9fff)) if rng.random()<.5
                             else rng.choice("! 00\nABC%~😊☑⭐😝/\\Ｙ !?") for _ in range(rng.randint(3,100))))
    candidate = SimpleNamespace(tokenizer=VoxTokenizer(pack),
                                _split_multichar_chinese_tokens=model._split_multichar_chinese_tokens)
    for text in cases:
        assert model._tokenize(text)==type(model)._tokenize(candidate,text)
    assert candidate.tokenizer.extended is None
    special = "\n\n<|im_start|>\t123"
    assert model._tokenize(special)==type(model)._tokenize(candidate,special)
    assert candidate.tokenizer.extended is not None
    return len(cases)+1


def compare(pack):
    import mlx.core as mx
    import numpy as np
    from mlx_audio.tts.utils import load_model

    model = read_catalog(ROOT/"resources/catalog.json")[VOX]
    if not valid(model, pack):
        raise ValueError("Expected a verified VoxCPM2 folder")
    mx.set_cache_limit(128*1024**2)
    net = load_model(pack, strict=True)
    measures = dict(identicalTokenSequences=compare_tokenizers(pack,net))

    class Compare(VoxDecoder):
        def decode(self, z, sr_cond=None):
            mx.eval(z)
            measures.update(latents=z.shape[1], history=self.history, window=self.window)
            outputs = {}
            def live(latents, _):
                assert latents.shape[1] % net.patch_size == 0
                patches = ((latents[:,i:i+net.patch_size,:], i+net.patch_size==latents.shape[1])
                           for i in range(0,latents.shape[1],net.patch_size))
                chunks = list(self.incremental(patches))
                assert len(chunks)>2
                measures["blocks"]=len(chunks)
                return mx.concatenate(chunks)[None,:]

            for name, fn in (("original", self.vae.decode), ("windowed", super().decode),
                             ("incremental",live)):
                if name!="original":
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
            a,b,c = outputs.values()
            assert c.shape==a.shape
            live_diff = a-c
            measures["incremental"].update(maxDiff=float(np.max(np.abs(live_diff))),
                                            rmsDiff=float(np.sqrt(np.mean(live_diff**2))),
                                            equalPCM=bool(np.array_equal(np.rint(a*32767),np.rint(c*32767))))
            assert a.shape==b.shape and a.shape[0]==1
            assert z.shape[1]*self.decode_chunk_size <= a.shape[1] < (z.shape[1]+1)*self.decode_chunk_size
            diff = a-b
            measures.update(samples=a.size, maxDiff=float(np.max(np.abs(diff))),
                            rmsDiff=float(np.sqrt(np.mean(diff**2))),
                            referenceRMS=float(np.sqrt(np.mean(a**2))),
                            equalPCM=bool(np.array_equal(np.rint(a*32767),np.rint(b*32767))))
            print(json.dumps(measures,indent=2))
            assert measures["incremental"]["rmsDiff"]<measures["referenceRMS"]*.0001
            assert measures["incremental"]["maxDiff"]<1/32767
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
