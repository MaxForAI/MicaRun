"""Real Apple Silicon checks of the packaged chat backends. Isolated, no network downloads."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile
import time

from kit_bench import launch
from kit_smoke import ROOT, prompt

QWEN = "qwen3-06-4bit"
OS_MODEL = "apple-foundation"
EXPECTED = "ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a"
TRIALS = {
    "zh": "请用两句话解释月亮为什么会有不同的形状。不要加标题。",
    "en": "Explain in two sentences why the Moon appears to change shape. No heading.",
}


def release(c, name):
    state=c.call("free-"+name, "release")["state"]
    assert state["workers"]==0 and not state["warm"], state
    assert type(state.get("lastReleaseMs")) is int, state
    return state["lastReleaseMs"]


def turn(c, name, args, *, timeout=100):
    c.send(name,"chat",args=dict(args,cache="off"))
    _,r=c.wait(name,timeout=timeout)
    text="".join(d["text"] for d in c.packets(name,"delta"))
    assert text.strip() and text==r["text"],name
    d=r["diagnostics"]
    assert d["engine"]==r["engine"] and d["totalMs"]>=d["firstTextMs"]>=d["queueMs"]
    assert d["kvBits"]==r["kvBits"] and d["context"]==r["context"]
    assert d["sampledPeakBytes"]>0 and d["reservedBytes"]>0
    assert "messages" not in d and "text" not in d
    if args.get("kvBits"):
        assert r["kvBits"]==args["kvBits"]
    return r


def test_modes(c, name, engine, bits):
    label=engine.replace(".","-")+"-"+str(bits)
    args=dict(prompt(TRIALS["zh"],96,name),kvBits=bits)
    p=c.call("plan-"+label,"plan",args=args,kind="chat")["plan"]
    assert p["action"]=="run" and p["contextChecked"] and p["engine"]==engine,p
    cold=turn(c,"cold-"+label,args)
    assert cold["cold"] and cold["engine"]==engine and cold["promptTokens"]==p["promptTokens"]
    rows=[]
    for trial in range(3):
        for lang,text in TRIALS.items():
            args["messages"][0]["content"]=text
            r=turn(c,f"sample-{label}-{lang}-{trial}",args)
            assert not r["cold"] and r["engine"]==engine and r["tokens"]>1
            assert not r.get("prefixTokens")
            rows.append(dict(language=lang,trial=trial+1,tokens=r["tokens"],**r["diagnostics"]))
    print("PASS",label,"cold",cold["diagnostics"]["firstTextMs"],"ms; warm medians",
          {lang: {k:round(statistics.median(r[k] for r in rows if r["language"]==lang),2)
                 for k in ("firstTextMs","tokensPerSecond","sampledPeakBytes")} for lang in TRIALS},flush=True)
    return dict(model=name,cold=cold["diagnostics"],samples=rows,releaseMs=release(c,label))


def long_window(c,name,engine,bits,n):
    label=f"long-{engine}-{bits}-{n}".replace(".","-")
    target=n-208
    query="Reply with the number 73 only."
    # A fixed, synthetic input gives a predictable tokenizer workload. No
    # personal texts are included in these tests or their records.
    filler=(" x"*target) if target<23000 else ("请"*target)
    args=dict(prompt(filler+"\n\n"+query,20,name),kvBits=bits,contextWindow=n)
    plan=c.call("p-"+label,"plan",args=args,kind="chat")["plan"]
    if plan["action"]!="run" or plan.get("promptTokens",0)<.9*n:
        # Tokenizer merge patterns may change. Recalibrate with the same filler.
        count=plan.get("promptTokens",0)
        assert count and plan["contextChecked"], plan
        factor=min(target/count,47000/len(filler))
        args["messages"][0]["content"]=filler[:1]*int(len(filler)*factor)+"\n\n"+query
        plan=c.call("p2-"+label,"plan",args=args,kind="chat")["plan"]
    assert plan["action"]=="run" and plan["context"]==n and plan["promptTokens"]>=n*.9,plan
    response=turn(c,label,args,timeout=240)
    assert response["promptTokens"]==plan["promptTokens"] and response["context"]==n
    diag=response["diagnostics"]
    row=dict(model=name,promptTokens=response["promptTokens"],outputTokens=response["tokens"],
             followedInstruction=response["text"].strip().strip("。.")=="73",
             releaseMs=release(c,label),**diag)
    print("PASS long",engine,bits,n,row["promptTokens"],row["sampledPeakBytes"],
          "bytes",row["prefillMs"],"ms","answer match",row["followedInstruction"],flush=True)
    return row


def overflow(c,name,engine):
    args=dict(prompt("What is one plus one? Answer with the digit only.",32,name),contextWindow=512)
    args["messages"][:0]=[{"role":"user","content":"One old sentence. "*280},
                          {"role":"assistant","content":"Understood."}]
    engine=engine.replace(".","-")
    label="overflow-"+engine
    c.send(label,"chat",args=args)
    failure=c.wait(label,"failed")[1]
    assert failure.get("reason")=="context_length",failure
    planned=c.call("estimate-"+engine,"plan",kind="chat",args=dict(args,overflow="compact"))["plan"]
    assert planned["action"]=="run" and planned.get("compactedTurns")==1,planned
    r=turn(c,"short-"+engine,dict(args,overflow="compact"))
    assert all(r[k]==planned[k] for k in ("promptTokens","compactedTurns","originalPromptTokens"))
    assert r["compactedTurns"]==1 and r["originalPromptTokens"]>512 and r["promptTokens"]+32<=512
    greeting=dict(args,messages=[dict(role="user",content="Hi"),dict(role="assistant",content="Hello"),
                                 *args["messages"]],overflow="compact")
    estimate=c.call("greeting-plan-"+engine,"plan",kind="chat",args=greeting)["plan"]
    follow=turn(c,"greeting-"+engine,greeting)
    assert follow["compactedTurns"]==estimate["compactedTurns"]==2
    assert follow["promptTokens"]==estimate["promptTokens"]
    print("PASS compact",engine,r["originalPromptTokens"],"->",r["promptTokens"],flush=True)
    return dict(model=name,before=r["originalPromptTokens"],after=r["promptTokens"],
                followedInstruction="2" in r["text"],afterGreeting=follow["promptTokens"],
                beforeGreeting=follow["originalPromptTokens"],releaseMs=release(c,label))


def api(ep, path, request=None, status=200):
    h=HTTPConnection("127.0.0.1",ep["port"],timeout=60)
    try:
        headers={"Authorization":"Bearer "+ep["key"],"Content-Type":"application/json"}
        body=json.dumps(request).encode() if request is not None else None
        h.request("POST" if body else "GET","/v1/"+path,body,headers)
        reply=h.getresponse()
        data=reply.read()
        assert reply.status==status,(path,reply.status,data[:140])
        if reply.getheader("content-type","").startswith("text/event-stream"):
            events=[line[6:] for line in data.splitlines() if line.startswith(b"data: ")]
            assert events[-1]==b"[DONE]" and "usage" in json.loads(events[-2])
            parsed=[json.loads(e) for e in events[:-1]]
            assert any(chunk["choices"] and chunk["choices"][0]["delta"].get("content") for chunk in parsed)
            return parsed[-1],reply
        return json.loads(data),reply
    finally:
        h.close()


def check_api(c,gg):
    ep=c.call("begin","startAPI",port=0)["endpoint"]
    try:
        models=api(ep,"models")[0]["data"]
        assert any(m["id"]==gg and m["engine"]=="llama.cpp" and m["kv8"] for m in models)
        p=api(ep,"runtime/estimate",{"kind":"chat","model":gg,"kvBits":8,"contextWindow":4096})[0]
        assert p["kvBits"]==8 and p["engine"]=="llama.cpp" and p["context"]==4096,p
        p=api(ep,"runtime/estimate",{"kind":"chat","model":"qwen3-14b-4bit"})[0]
        assert not p["modelReady"] and p["downloadBytes"]>8_000_000_000 and "fit" in p,p
        body=dict(model=gg,messages=prompt("Reply with the word hello.")["messages"],
                  max_tokens=40,temperature=0,kv_bits=8,context_window=4096)
        api(ep,"chat/completions",dict(body,kv_bits=6),400)
        for stream in (False,True):
            opts=dict(stream=True,stream_options=dict(include_usage=True)) if stream else {}
            answer,response=api(ep,"chat/completions",dict(body,**opts))
            for header,expect in (("engine","llama.cpp"),("context","4096"),("kv-bits","8")):
                assert response.getheader("x-micarun-"+header)==expect
            assert answer["model"]==gg and answer["micarun"]["kvBits"]==8 and answer["usage"]["completion_tokens"]
            assert answer["micarun"]["diagnostics"]["sampledPeakBytes"]>0
            if not stream:
                assert json.loads(response.getheader("x-micarun-timing"))==answer["micarun"]["diagnostics"]
        release(c,"http")
        state=api(ep,"runtime")[0]
        assert state["workers"]==0 and state["lastReleaseMs"] is not None
        print("PASS owner HTTP, SSE, model and pre-download estimates, release",flush=True)
        return dict(plain=True,stream=True,badBitsRejected=True,uninstalledPlan=p,workers=0)
    finally:
        c.call("end","stopAPI")


def check(args):
    with args.gguf.open("rb") as stream:
        h=hashlib.sha256()
        for block in iter(lambda:stream.read(4*1024*1024),b""):
            h.update(block)
        assert h.hexdigest()==EXPECTED, "Use the pinned Qwen3-0.6B Q4_K_M comparison fixture"
    kit=args.kit.resolve()
    engine=kit/"engine"
    data=args.data
    # Only a fresh temporary host is used. Sources are read-only.
    report=dict(platform=platform.mac_ver()[0],ggufSHA256=EXPECTED,measurements=[],long=[],compact=[])
    def save():
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    gg=subprocess.check_output([kit/"micactl","--data",data,"import",args.gguf.resolve(),"--approve"],
                               text=True,timeout=100).strip()
    assert gg.startswith("gguf-") and len(gg)==25,gg
    with launch(engine,data) as (c,_,info):
        assert any(m["id"]==gg for m in info["models"])
        report["version"]=info["version"]
        report["cap"]=info["state"]["cap"]
        status=info["state"].get("foundationStatus")
        report["foundationStatus"]=status
        c.call("copy","install",model=QWEN,method="local",directory=str(args.mlx.resolve()),approved=True)
        cases=[(QWEN,"mlx"),(gg,"llama.cpp")]
        if status=="ready":
            cases.append((OS_MODEL,"foundation"))
        for name,engineName in cases:
            for bits in ([0] if name==OS_MODEL else [16,8]):
                report["measurements"].append(test_modes(c,name,engineName,bits))
                save()
            report["compact"].append(overflow(c,name,engineName))
            save()
        report["api"]=check_api(c,gg)
        save()
        for window in args.windows:
            for name,engineName in cases[:2]:
                for bits in (16,8):
                    report["long"].append(long_window(c,name,engineName,bits,window))
                    save()
        assert c.call("last","status")["state"]["workers"]==0
    report["closed"]=True
    save()
    print("PASS packaged backends closed",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--kit",type=Path,default=ROOT/"dist/MicaRunKit")
    parser.add_argument("--mlx",required=True,type=Path,help="catalog qwen3-06-4bit directory")
    parser.add_argument("--gguf",required=True,type=Path,help="pinned Qwen3 0.6B Q4_K_M file")
    parser.add_argument("--windows",type=int,nargs="*",default=[8192,32768])
    parser.add_argument("--output",required=True,type=Path)
    arguments=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="mica-engines-") as tmp:
        arguments.data=Path(tmp)/"host"
        check(arguments)
