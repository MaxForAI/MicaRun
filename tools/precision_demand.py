"""Constrain only an isolated MicaRun's scheduler, never the machine's memory."""
import argparse
import json
from pathlib import Path
import queue
import sys
import tempfile
import time

from precision_smoke import BASE, DEFAULT, clone, select, remove
from smoke import Bridge, ask, check_pid_gone


def measure(engine,home,source):
    sys.path.insert(0,str(engine))
    from micarun.catalog import read_catalog, valid
    from micarun.controller import Controller
    from micarun.engines import Engines
    from micarun.machine import MIB,Mac
    from micarun.precision import ON_DEMAND, PrecisionBank, WHISPER, reservations

    models=read_catalog(engine/"catalog.json")
    key=source.name
    row=models[key]
    assert row["bits"]==8 and not row["bundled"] and valid(row,source)
    clone(source,home)
    support=home/"support"
    paths={k:(engine if m["bundled"] else support)/"models"/k for k,m in models.items()}
    engines=Engines(engine,home,models,paths,python=engine/"python/bin/python3.13")
    bank=engines.bank=PrecisionBank(support,models)
    machine=Mac()
    events=queue.Queue()
    c=Controller(machine,engines,events.put)
    recorded=[]
    def wait(test):
        end=time.monotonic()+720
        while True:
            e=events.get(timeout=max(.05,end-time.monotonic()))
            if e["event"] in ("failed","error","cancelled"):
                raise AssertionError(e)
            if e.get("kind") and e["event"] in ("started","queued","done"):
                recorded.append({k:e[k] for k in ("id","event","kind","bits","model") if k in e})
            if test(e):
                return e
    try:
        costs=reservations(row)
        reserve=models[WHISPER]["estimateMiB"]*MIB
        limit=costs["4"]+reserve+64*MIB
        assert limit<costs["8"]+reserve and machine.pressure()=="normal"
        assert (machine.available() or 0)>limit+512*MIB
        with c.condition:
            c.cap=limit
            c.change_precision(key,ON_DEMAND)
            assert bank.selected[key]==ON_DEMAND and not bank.available()
            args=dict(model=key,maxTokens=24,temperature=0,
                      messages=[dict(role="user",content="中国的首都是哪里？只回答城市名。")])
            c.submit("request","chat",args)
            c.submit("also","chat",args)
        start=time.monotonic()
        pack=wait(lambda e:e["event"]=="done" and e["kind"]=="quantize")
        assert pack["model"]==key and pack["bits"]==4 and pack["useAuto"]
        assert bank.selected[key]=="auto" and len(bank.available())==1
        assert pack["bytes"]==row["precisionBytes"]["4"]
        print("prepared",pack,flush=True)
        replies=[]
        for name in ("request","also"):
            result=wait(lambda e:e["event"]=="done" and e["id"]==name)
            assert result["bits"]==4 and result["model"]==key and result["text"].strip()
            replies.append({k:result[k] for k in ("text","bits","cold","tokens")})
        assert replies[0]["cold"] and not replies[1]["cold"]
        assert sum(r["event"]=="queued" and r["kind"]=="quantize" for r in recorded)==1
        elapsed=round((time.monotonic()-start)*1000)
        worker=c.snapshot()["workers"]["chat"]
        c.remove_precision(key,4)
        check_pid_gone(worker)
        assert not bank.available() and bank.selected[key]=="auto"
        assert valid(row,source) and valid(row,paths[key])
        return dict(model=key,privateCap=limit,admission=costs,voiceReserve=reserve,
                    elapsedMs=elapsed,conversion=pack,events=recorded,answers=replies,exited=True)
    finally:
        c.close()


def after_warning(engine,home,source):
    """While the user is decoding, wait for the pressure to pass before packing."""
    key=source.name
    b=Bridge(engine/"python/bin/python3.13",engine,home)
    try:
        assert key in b.state()["installed"]
        select(b,key,"auto4")
        b.send("settings",idle=120)
        b.state(idle=120,pressure="normal")
        prompt="请从第一项开始，用中文依次介绍一百个不同的中国城市。每行写一个带序号的城市名、与其他城市的差异和三条详细的旅游建议。"
        ask(b,"long",prompt,210 if key=="qwen35-9b-8bit" else 1800,key)
        b.wait(lambda e:e["event"]=="delta" and e.get("id")=="long",180)
        pid=b.state(warmBits=8)["workers"]["chat"]
        mark=time.monotonic()
        b.send("pressure",level="warning")
        low=b.wait(lambda e:e["event"]=="stage" and e.get("precision") or e["event"]=="done",60)
        assert low["event"]=="stage",low.get("text","")[-120:]
        print("in process",low["precision"],flush=True)
        queued=b.wait(lambda e:e["event"]=="queued" and e["kind"]=="quantize" or e["event"]=="done",45)
        assert queued["event"]=="queued",(queued["tokens"],queued.get("text","")[-120:])
        delay=time.monotonic()-mark
        waiting=b.state(pressure="warning")
        assert delay>=3 and "quantize" not in waiting["workers"]
        assert waiting["workers"]["chat"]==pid and not waiting["precisionLibrary"][key]["versions"]
        assert sum(t["kind"]=="quantize" and not t["running"] for t in waiting["tasks"])==1
        print("waiting under pressure",round(delay,2),flush=True)
        b.send("pressure",level="normal")
        pending={"long",queued["id"]}
        results={}
        while pending:
            result=b.wait(lambda e:e.get("id") in pending and e["event"]=="done",600)
            pending.remove(result["id"])
            results[result["kind"]]=result
        assert results["chat"]["bits"]==8 and results["chat"]["text"].strip()
        assert results["quantize"]["bits"]==4 and results["quantize"]["useAuto"]
        state=b.state()
        assert state["precisionLibrary"][key]["mode"]=="auto"
        assert len(state["precisionLibrary"][key]["versions"])==1
        b.send("pressure",level="warning")
        b.state(pressure="warning",warm="")
        ask(b,"later","中国的首都是哪里？只回答城市名。",24,key)
        later=b.done("later")
        assert later["bits"]==4 and later["text"].strip()
        assert sum(e["event"]=="queued" and e.get("kind")=="quantize" for e in b.events)==1
        b.send("pressure",level="normal")
        b.state(pressure="normal")
        remove(b,key,4)
        return dict(signal="private warning",delayMs=round(delay*1000),
                    heldDuringWarning=True,sameProcessFirst=True,tokens=results["chat"]["tokens"],
                    conversion=results["quantize"],nextBits=later["bits"],text=later["text"])
    finally:
        b.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--engine",type=Path,default=DEFAULT)
    parser.add_argument("--warning",action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="demand-test-",dir=BASE/".build") as tmp:
        report=measure(args.engine.resolve(),Path(tmp),args.source.resolve())
        if args.warning:
            report["stream"]=after_warning(args.engine.resolve(),Path(tmp),args.source.resolve())
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print("PASS",report["model"],report["answers"],flush=True)
