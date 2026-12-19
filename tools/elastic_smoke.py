"""Exercise real MLX generation with isolated pressure events. No synthetic memory load."""
from pathlib import Path
import argparse
import json
import os
import sys
import tempfile
import time
from smoke import Bridge, check_pid_gone, ask

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "runtime"))
from micarun.machine import Mac
from micarun.elastic import ELASTIC_ID


def verify_stream(b, result):
    events = [e for e in b.events if e.get("id") == result["id"]]
    assert sum(e["event"] == "started" for e in events) == 1
    assert sum(e["event"] == "done" for e in events) == 1
    # A stage can span a slow reload. After the first visible fragment
    # arrives, the user should no longer see a stale loading status.
    stage = None
    for event in events:
        if event["event"] == "stage":
            stage = event["label"]
        elif event["event"] == "delta" and event["text"]:
            assert stage == "生成中", (result["id"], stage)
    chunks = "".join(e["text"] for e in events if e["event"]=="delta")
    assert result["text"] == chunks and "\ufffd" not in chunks and chunks.strip()
    return len(chunks)


def run(python, root, home, model="auto", output=None):
    b = Bridge(python, root, home)
    machine = Mac()
    try:
        state = b.state()
        if model == ELASTIC_ID:
            print("waiting for admitted P14 profile",state["pressure"],state["available"],flush=True)
            state = b.wait(lambda e: e.get("event")=="state" and e.get("pressure")=="normal"
                           and (e.get("available") or 0) >= (15100+750+384-1300)*1024**2,timeout=300)
        print("initial", state["available"], state["installed"], flush=True)
        b.send("settings", idle=120, adaptive=True, deep=True)
        prompt="请从第一项开始，用中文逐项介绍一百个不同的中国城市。每行写一个带序号的城市名和三条详细的旅游建议。"
        ask(b, "elastic", prompt, 1100, model)
        b.wait(lambda e:e["event"]=="delta")
        s=b.state()
        pid=s["workers"]["chat"]
        saved = dict(chip=machine.chip, model=s["warm"], pressureInjected="warning", physicalBefore=machine.footprint(pid))
        print("start", pid, s["warm"], saved["physicalBefore"], s.get("precision"), s["available"], flush=True)
        if (s.get("precision") or {}).get("level")==2:
            first_restore=b.wait(lambda e:e.get("precision") and e["event"]=="stage" and not e["precision"]["level"])
            print("initial restore",first_restore["precision"],flush=True)
            b.wait(lambda e:e["event"]=="delta")
        mark = time.monotonic()
        b.send("pressure",level="warning")
        low=b.wait(lambda e:e.get("precision") and e["event"]=="stage" and e["precision"]["level"]>0)
        b.wait(lambda e:e["event"]=="delta")
        saved["dropSignalToNextTextMs"]=round((time.monotonic()-mark)*1000)
        s=b.state(pressure="warning")
        saved.update(drop=low["precision"],physicalReduced=machine.footprint(pid))
        print("low", s["workers"], saved["physicalReduced"], low["precision"],flush=True)
        assert s["workers"]["chat"]==pid and low["precision"]["after"]<low["precision"]["before"]
        mark=time.monotonic()
        b.send("pressure",level="normal")
        high=b.wait(lambda e:e.get("precision") and e["event"]=="stage" and not e["precision"]["level"])
        ack=time.monotonic()
        b.wait(lambda e:e["event"]=="delta")
        saved.update(restoreSignalToNextTextMs=round((time.monotonic()-mark)*1000),
                     restoreAckToNextTextMs=round((time.monotonic()-ack)*1000),
                     restore=high["precision"],physicalRestored=machine.footprint(pid))
        s=b.state(pressure="normal")
        print("restore", s["workers"], saved["physicalRestored"], high["precision"],flush=True)
        assert s["workers"]["chat"]==pid and high["precision"]["after"]>high["precision"]["before"]
        saved["sameProcess"]=True
        if model == ELASTIC_ID:
            b.send("cancel",id="elastic")
            b.wait(lambda e:e["event"]=="cancelled")
            check_pid_gone(pid)
            saved["workerExited"]=True
            if output:
                output.write_text(json.dumps(saved,indent=2)+"\n")
            print("PASS P14 restore", flush=True)
            return
        b.send("pressure",level="critical")
        held=b.wait(lambda e:e.get("deferred") and e.get("id")=="elastic")
        check_pid_gone(pid)
        empty=b.state(workers={},pressure="critical")
        print("yield",held["label"],empty["activeBytes"],flush=True)
        saved.update(savedTokens=held["cursor"],releasedActiveBytes=empty["activeBytes"])
        b.send("pressure",level="normal")
        b.wait(lambda e:e["event"]=="delta")
        new=b.state()["workers"]["chat"]
        assert pid!=new
        result=b.done("elastic")
        count=verify_stream(b,result)
        assert result["resumed"]==1 and result["tokens"]<=1100
        print("resumed",new,count,result["tokens"],result["tps"],flush=True)
        b.send("pause")
        b.wait(lambda e:e["event"]=="released")
        check_pid_gone(new)
        b.send("resume")
        b.state(paused=False)
        # Deterministic continuation on an unchanged model checks stream boundaries.
        short="用中文连续写出从一到一百的数字，每个数字占一行。第一行写一，第二行写二。"
        for name in ("baseline","paused"):
            ask(b, name, short, 96, model)
            if name=="paused":
                b.wait(lambda e:e["event"]=="delta")
                b.send("pressure",level="critical")
                b.wait(lambda e:e.get("deferred") and e.get("id")==name)
                b.send("pressure",level="normal")
            r=b.done(name)
            verify_stream(b,r)
            if name=="baseline":
                expected=r["text"]
            else:
                assert expected==r["text"],(expected,r["text"])
        saved.update(workerExited=True,newWorkerResumed=True,completedTokens=result["tokens"],greedyMatch=True)
        if output:
            output.write_text(json.dumps(saved,indent=2)+"\n")
        print("PASS same PID changes, new PID resume, unchanged greedy output",flush=True)
    finally:
        b.close()


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=BASE/"dist/offline/MicaRun.app/Contents/Resources/engine")
    p.add_argument("--python",type=Path)
    p.add_argument("--model",default="auto")
    p.add_argument("--data",type=Path)
    p.add_argument("--source",type=Path,help="Use this catalog model in the disposable library")
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    root=a.engine.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        home=Path(tmp)
        if a.source:
            from precision_smoke import clone
            assert a.model==a.source.name and not a.data
            clone(a.source.resolve(),home)
        if a.data:
            # Test weights in a separate tree. Never change a real settings file.
            from micarun.p14 import descriptor
            target=home/"support/models"/ELASTIC_ID
            target.mkdir(parents=True)
            for spec in descriptor()["files"]:
                src=a.data.resolve()/"models"/ELASTIC_ID/spec["name"]
                os.link(src,target/src.name)
        run((a.python or root/"python/bin/python3.13").resolve(),root,home,a.model,a.output)
