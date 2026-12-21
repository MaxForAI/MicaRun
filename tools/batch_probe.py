"""Compare greedy MLX batch generation with one-at-a-time decoding.

Use the packaged interpreter, verified local weights and synthetic messages.
No prompt or generated text is written to the report. Excludes loading.
"""
from pathlib import Path
import argparse
import json
import statistics
import sys
import time

import mlx.core as mx
from mlx_lm.generate import BatchGenerator, generate_step, generation_stream
from mlx_lm.utils import load_model

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
from micarun.catalog import read_catalog,valid
from micarun.chat_format import ChatFormat,load_chat_tokenizer


def jobs(tokenizer, lang, count):
    cities = ("杭州","大阪","广州","旧金山") if lang=="zh" else ("Paris","Lima","San Francisco","Melbourne")
    def task(city):
        return (f"写一个在{city}旅行的长故事。至少写五百字，开头用下雨的夜晚。"
                if lang=="zh" else f"Write a detailed 500 word story about travelling to {city}. Start on a rainy night.")
    return [ChatFormat(tokenizer,[dict(role="user",content=task(c))]) for c in cities[:count]]


def measure(model, turns, limit, batched):
    output = [[] for _ in turns]
    firsts = [None]*len(turns)
    mx.synchronize(generation_stream)
    mx.clear_cache()
    mx.reset_peak_memory()
    start = time.monotonic()
    def elapsed():
        return round((time.monotonic()-start)*1000,2)
    if batched:
        gen = BatchGenerator(model, max_tokens=limit, stop_tokens=[[t] for t in turns[0].stop],
                             prefill_step_size=256, prefill_batch_size=len(turns), completion_batch_size=len(turns))
        try:
            ids = gen.insert([turn.prompt for turn in turns])
            while replies := gen.next_generated():
                for r in replies:
                    i = ids.index(r.uid)
                    if r.finish_reason != "stop":
                        firsts[i] = firsts[i] or elapsed()
                        output[i].append(r.token)
        finally:
            gen.close()
    else:
        for i,turn in enumerate(turns):
            iterator = generate_step(mx.array(turn.prompt),model,max_tokens=limit,prefill_step_size=256)
            try:
                for token,_ in iterator:
                    if token in turn.stop:
                        break
                    firsts[i] = firsts[i] or elapsed()
                    output[i].append(token)
            finally:
                iterator.close()
                mx.synchronize(generation_stream)
    mx.synchronize(generation_stream)
    ms = elapsed()
    count = sum(map(len,output))
    assert all(firsts) and count
    return dict(ms=ms, tokens=count, tps=round(count*1000/ms,2),peakBytes=mx.get_peak_memory(),
                firstTokenMs=firsts),output


def run(folder, row):
    if not valid(row,folder):
        raise ValueError("Select the unmodified local model directory.")
    mx.set_cache_limit(64*1024**2)
    model,cfg = load_model(folder,trust_remote_code=False)
    tokenizer = load_chat_tokenizer(folder,cfg)
    trials = []
    for n in (2,4):
        for b in (False,True):
            measure(model,jobs(tokenizer,"en",n),4,b)
        for lang in ("zh","en"):
            for i in range(3):
                sample = dict(language=lang,width=n,trial=i+1)
                ids = {}
                for b in ([False,True] if i%2 == int(lang=="en") else [True,False]):
                    sample["batch" if b else "single"],ids[b] = measure(model,jobs(tokenizer,lang,n),64,b)
                sample["identical"] = [left == right for left,right in zip(ids[False],ids[True])]
                sample["speedup"] = round(sample["batch"]["tps"]/sample["single"]["tps"],3)
                trials.append(sample)
            print("PASS", row["id"],lang,n,"median ratio",statistics.median(t["speedup"] for t in trials[-3:]),
                  "exact",sum(sum(t["identical"]) for t in trials[-3:]),"/",3*n,flush=True)
    return dict(model=row["id"], device=mx.device_info()["device_name"],limit=64, trials=trials)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--weights",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    folder=args.weights.resolve()
    report=run(folder,read_catalog(ROOT/"resources/catalog.json")[folder.name])
    args.output.write_text(json.dumps(report,indent=2)+"\n")
