"""Real MLX worker. Exercise exact limits, error isolation and a lost child.

This starts a controller in a disposable library. Only a subprocess owned by
this test is stopped, without looking up a PID by name.
"""
import argparse
import json
from pathlib import Path
import queue
import sys
import tempfile
import time

from kit_smoke import ROOT, prompt
from kit_bench import LONG


def check(root, temp):
    sys.path.insert(0, str(root))
    from micarun.catalog import read_catalog
    from micarun.controller import Controller
    from micarun.engines import Engines
    from micarun.machine import Mac
    from micarun.session import Session
    models = read_catalog(root / "catalog.json")
    paths = {k:(root if m["bundled"] else temp)/"models"/k for k,m in models.items()}
    engine = Engines(root,temp,models,paths,python=root/"python/bin/python3.13")
    control = Controller(Mac(),engine,lambda _:None,settings={"idle":120})
    inbox = queue.Queue()
    owner = Session(control,"test",inbox.put)
    def wait(key, event="done"):
        end = time.monotonic()+60
        while True:
            obj = inbox.get(timeout=max(.01,end-time.monotonic()))
            if obj.get("id") != key:
                continue
            if obj["event"] == event:
                return obj
            if obj["event"] in ("failed","cancelled","done"):
                raise AssertionError((key,event,obj["event"],obj.get("message")))

    def chat(key, args, event="done"):
        owner.handle(dict(id=key,op="chat",args=args))
        return wait(key,event)

    result = {}
    try:
        for lang,phrase in [("zh","今天下雨。"*640+"只回复一个字，好。"),
                            ("en","The sky is blue. "*512+"Reply only with OK.")]:
            args = prompt(phrase,16)
            owner.handle(dict(id=lang+"count", op="plan",kind="chat",args=args))
            plan = wait(lang+"count")["plan"]
            exact = plan["maxOutputTokens"]
            assert plan["contextChecked"] and 16 < exact < 2048
            at = chat(lang+"at",dict(args,maxTokens=exact))
            pid = engine.chat.pid
            assert pid and at["promptTokens"]+exact == plan["context"]
            over = chat(lang+"over",dict(args,maxTokens=exact+1),"failed")
            assert over["code"] == "contextLength" and over["maxOutputTokens"] == exact
            ok = chat(lang+"after",prompt("Hello!",24))
            assert engine.chat.pid == pid and not ok["cold"]
            result[lang] = dict(exactAccepted=exact,overRejected=exact+1,
                                promptTokens=plan["promptTokens"],limit=plan["context"],
                                retainedWorker=True,afterMs=ok["diagnostics"]["firstTextMs"])
            print("PASS",lang,result[lang],flush=True)

        chat("cancelme",prompt(LONG["en"],1024),"delta")
        owner.handle(dict(id="stop",op="cancel",target="cancelme"))
        wait("cancelme","cancelled")
        cancel = chat("aftercancel",prompt("Hi!",48))
        result["cancel"] = dict(cancelled=True,afterCold=cancel["cold"])

        chat("lost",prompt(LONG["zh"],1024),"delta")
        worker = engine.chat.p
        assert worker is not None and worker.poll() is None
        worker.terminate()
        failed = wait("lost","failed")
        assert worker.poll() is not None and engine.chat.pid is None
        fresh = chat("afterlost",prompt("Hello!",24))
        assert fresh["cold"] and engine.chat.p is not worker and fresh["text"].strip()
        result["fault"] = dict(outcome=failed["event"], restarted=fresh["cold"],
                               returnedText=True, failureMetrics=failed["diagnostics"])
        print("PASS cancellation and an actual MLX worker exit",flush=True)
    finally:
        owner.close()
        control.close()
    assert not engine.pids()
    return dict(result,released=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit-Text/engine")
    p.add_argument("--output",type=Path,required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRunBoundary-") as td:
        report = check(args.engine.resolve(),Path(td))
    args.output.write_text(json.dumps(report,indent=2)+"\n")
