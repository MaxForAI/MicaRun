"""Verify non-blocking first reply, interrupted idle calibration and committed cache."""
import argparse
import json
from pathlib import Path
import tempfile
import time

from kit_bench import ROOT, launch, prompt


def measure(engine, data, pack):
    model = pack.name
    samples = {}
    texts = []
    def turn(c, key):
        start = c.send(key,"chat",args=prompt("用中文说一句早上好。",32,model))
        t,_ = c.wait(key,"delta")
        _,answer = c.wait(key)
        assert answer["text"] and answer["model"] == model
        texts.append(answer["text"])
        samples[key] = {k:answer[k] for k in ("bits","verifyMs","loadMs","cold","tokens")}
        samples[key]["firstMs"] = round(1000*(t-start))
        print(key,samples[key],flush=True)

    def state(c, after, expected):
        stamp, p = c.wait(None, "state", after=after, timeout=50, predicate=lambda item:
                          item.get("state",{}).get("calibration") in expected)
        print("state",p["state"]["calibration"],"after", round(stamp-after,3),"s",flush=True)
        return stamp

    with launch(engine, data) as (c,_,_):
        c.call("install","install",approved=True,method="local",model=model,directory=str(pack))
        turn(c,"first")
        initial = time.monotonic()
        assert c.call("before","status")["state"]["calibration"] == "pending"
        start = state(c,initial,["checking"])
        time.sleep(.4)
        estimate = c.call("quote","plan",kind="chat",args=prompt("你好",16,model))["plan"]
        assert estimate["action"] == "run" and estimate["model"] == model
        turn(c,"interrupt")
        assert not samples["interrupt"]["cold"] and not list((data/"calibration").glob("*.json"))
        assert c.call("parked","status")["state"]["calibration"] == "pending"
        second = state(c,time.monotonic(),["checking"])
        finish = state(c,second,["calibrated","protected"])
        files = list((data/"calibration").glob("*.json"))
        assert len(files)==1
        row = json.loads(files[0].read_bytes())
        samples["probe"] = dict(interrupted=True, elapsedMs=row["elapsedMs"], levels=row["counts"],
                               checked=len(row["order"]), wallMs=round((finish-second)*1000))
        turn(c,"afterProbe")
        assert not samples["afterProbe"]["cold"]
        assert c.call("release","release")["state"]["workers"]==0

    with launch(engine,data) as (c,_,_):
        turn(c,"restart")
        assert c.call("cached","status")["state"]["calibration"] in ("calibrated","protected")
        assert c.call("release","release")["state"]["workers"]==0
    assert len(set(texts))==1
    print("PASS original text, preemptible probe, single cache file and reuse on restart",flush=True)
    return dict(model=model,samples=samples,match=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit/engine")
    p.add_argument("--pack",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun probe ") as temp:
        result=measure(args.engine.resolve(),Path(temp)/"data",args.pack.resolve())
    args.output.write_text(json.dumps(result,indent=2)+"\n")
