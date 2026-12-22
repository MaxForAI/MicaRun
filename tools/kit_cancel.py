"""Interrupt an SDK, local HTTP or desktop turn and time another client's first text."""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

from kit_endpoint import CHAT, INVITE, http
from kit_shared import close
from kit_smoke import ROOT, attach, prompt
from smoke import Bridge, check_pid_gone

LONG = {"zh": "从1写到500，每行写一个数字并解释它的含义，逐行写，不要省略。",
        "en": "Count from 1 to 500, one number and its meaning per line. Include every number."}
SHORT = {"zh":"用中文说一句早上好。","en":"Say good morning in English."}


def disconnect(ep, args):
    c = HTTPConnection("127.0.0.1", ep["port"], timeout=45)
    try:
        body = dict(model=args["model"], messages=args["messages"], temperature=0,
                    stream=True, max_tokens=args["maxTokens"])
        c.request("POST", CHAT, json.dumps(body).encode(), {
            "Authorization":"Bearer "+ep["key"], "Content-Type":"application/json"})
        with c.getresponse() as response:
            assert response.status == 200, response.status
            for line in response:
                if line.startswith(b"data: ") and line.strip() != b"data: [DONE]":
                    if json.loads(line[6:])["choices"][0]["delta"].get("content"):
                        return
        raise AssertionError("no visible text")
    finally:
        c.close()


def lifecycle(bridge, client, sockets, worker, model, reference):
    """Release a live connection and suspend the isolated runtime, never put the Mac to sleep."""
    pid = worker()
    peer = client("detaching")
    peer.send("abandon", "chat", args=prompt(LONG["en"], 512, model))
    peer.wait("abandon", "delta")
    close(sockets.pop())
    peer.wait(None,"EOF")
    fresh = client("returning")
    following = fresh.call("follow", "chat", args=prompt(SHORT["zh"],24,model))
    assert not following["cold"] and pid == worker() and following["text"] == reference
    # Exercise the same suspend and resume operations as a desktop caller.
    request = prompt(LONG["en"], 160, model)
    bridge.submit("controlHold", **request)
    full = bridge.done("controlHold")
    bridge.submit("hold", **request)
    bridge.wait(lambda e:e.get("id")=="hold" and e["event"]=="delta")
    bridge.send("suspend")
    saved = bridge.wait(lambda e:e.get("id")=="hold" and e.get("deferred"))
    assert saved["cursor"] > 0 and bridge.state(workers={}, suspended=True)["paused"]
    check_pid_gone(pid)
    bridge.send("resume")
    restored = bridge.done("hold")
    output = "".join(e["text"] for e in bridge.events if e.get("id")=="hold" and e["event"]=="delta")
    assert restored["resumed"] == 1 and output == restored["text"] == full["text"]
    return dict(disconnectWarm=True, reconnectMatched=True, suspendCursor=saved["cursor"],
                suspendedWorkers=0, resumedExact=True)


def measure(engine, folder, turns, verify):
    with tempfile.TemporaryDirectory(prefix="MicaCancel-") as tmp:
        home = Path(tmp)
        model = folder.name if folder else "gemma3-270m-dwq"
        if folder:
            root = home/"support/models"
            root.mkdir(parents=True,mode=0o700)
            subprocess.run(["cp","-cR",folder,root], check=True)
        bridge = Bridge(engine/"python/bin/python3.13",engine,home)
        sockets, rows = [], []
        try:
            bridge.send("settings",adaptive=False,idle=120)
            bridge.state(adaptive=False)
            bridge.send("api",enabled=True,port=0)
            ep = bridge.wait(lambda e:e["event"]=="api" and "key" in e)
            def client(name):
                sock, peer = attach(http(ep,INVITE,dict(name=name,scopes=["chat"])))
                sockets.append(sock)
                peer.wait(None,"ready")
                return peer
            a,b = client("first"),client("next")
            def worker():
                # A pushed snapshot can precede the SDK event in a separate pipe.
                bridge.send("cacheStatus")
                bridge.wait(lambda e:e["event"]=="cacheUsage")
                return bridge.state(warm=model)["workers"]["chat"]
            reference = {lang:b.call("ref"+lang,"chat",args=prompt(msg,24,model))["text"]
                         for lang,msg in SHORT.items()}
            for i in range(turns):
                for lang in SHORT:
                    for route in ("control","sdk","http","desktop"):
                        key = route+lang+str(i)
                        pid = worker()
                        args = prompt(LONG[lang],768,model)
                        if route == "desktop":
                            bridge.submit(key,**args)
                            bridge.wait(lambda e:e.get("id")==key and e["event"]=="delta")
                            bridge.send("cancel",id=key)
                        elif route == "http":
                            disconnect(ep,args)
                        elif route == "sdk":
                            a.send(key,"chat",args=args)
                            a.wait(key,"delta")
                            a.send("stop"+key,"cancel",target=key)
                        else:
                            a.call(key,"chat",args=prompt(SHORT[lang],24,model))
                        start = b.send("after"+key,"chat",args=prompt(SHORT[lang],24,model))
                        first,_ = b.wait("after"+key,"delta")
                        answer = b.wait("after"+key)[1]
                        if route == "desktop":
                            bridge.wait(lambda e:e.get("id")==key and e["event"]=="cancelled")
                        if route == "sdk":
                            a.wait(key,"cancelled")
                            if verify:
                                stamp, ack = a.wait("stop"+key)
                                assert ack["accepted"]
                                a.call("barrier"+key,"tasks")
                                assert not any(t >= stamp and e.get("id")==key and e["event"] in ("delta","done")
                                               for t,e in a.events), "Output after acknowledged stop"
                        row = dict(route=route, language=lang, iteration=i+1,
                                   sameProcess=pid==worker(),
                                   cold=answer["cold"], match=answer["text"]==reference[lang],
                                   firstMs=round(1000*(first-start),2))
                        print(model,row,flush=True)
                        rows.append(row)
                        assert row["match"] and answer["model"]==model
                        if verify:
                            assert not row["cold"] and row["sameProcess"], row
            extra = lifecycle(bridge,client,sockets,worker,model,reference["zh"]) if verify else None
            bridge.send("api",enabled=False)
            bridge.wait(lambda e:e["event"]=="api" and not e["enabled"])
            bridge.send("pause")
            bridge.state(workers={},paused=True)
            return dict(model=model, samples=rows, released=True, lifecycle=extra,
                        medianMs={route:{lang:statistics.median(r["firstMs"] for r in rows
                                   if r["route"]==route and r["language"]==lang)
                                   for lang in SHORT} for route in ("control","sdk","http","desktop")})
        finally:
            for sock in sockets:
                close(sock)
            bridge.close()


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine", type=Path, default=ROOT/"dist/preview/MicaRun Preview.app/Contents/Resources/engine")
    p.add_argument("--model-dir", type=Path)
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--baseline", action="store_true")
    args=p.parse_args()
    results = measure(args.engine.resolve(),args.model_dir,args.rounds,not args.baseline)
    args.output.write_text(json.dumps(results,indent=2)+"\n")
    print(results["medianMs"])
