"""Packaged multi-engine policy, sharing and interrupted-job acceptance on macOS."""
import argparse
import json
from pathlib import Path
import re
import secrets
import tempfile

from kit_bench import LONG, launch
from kit_delivery import Client
from kit_engines import QWEN, OS_MODEL, release, turn
from kit_shared import close
from kit_smoke import ROOT, attach, prompt


def imported(c, path, key="load"):
    r=c.call(key,"importLocal",approved=True,directory=str(path.resolve()))
    assert r["model"].startswith("gguf-") and r["result"]=="installed"
    return r["model"]


def pressure(engine,home,source):
    with launch(engine,home,cap=1536) as (c,_,info):
        gg=imported(c,source)
        a=dict(prompt("What is seven times six? Output a number.",28,gg),contextWindow=8192)
        p=c.call("auto","plan",kind="chat",args=a)["plan"]
        forced=c.call("forced","plan",kind="chat",args=dict(a,kvBits=16))["plan"]
        assert p["kvBits"]==8 and p["context"]==8192 and forced["action"]=="reject",(p,forced)
        c.send("manual","chat",args=dict(a,kvBits=16))
        c.wait("manual","failed",timeout=15)
        r=turn(c,"ask",a)
        assert r["engine"]=="llama.cpp" and r["kvBits"]==8 and r["bits"]==4
        release(c,"narrow")
        info=dict(capBytes=info["state"]["cap"],weightBits=r["bits"],reservedBytes=p["bytes"],
                  autoKV=r["kvBits"],manual16=forced["action"],context=r["context"])
    with launch(engine,home) as (c,_,_):
        restored=turn(c,"widened",a)
        assert restored["kvBits"]==16 and restored["model"]==gg
        info.update(normalKV=restored["kvBits"],releaseMs=release(c,"relaxed"))
    return info


def auto(c,model,tag):
    c.send("test-"+tag,"evaluate",model=model,approved=True,enroll=True)
    result=c.wait("test-"+tag,timeout=240)[1]["assessment"]
    langs=result["languages"]
    assert result["autoCandidate"] and any(v["eligible"] for v in langs.values()),langs
    eligible=next(k for k in ("en","zh","ja","ko") if langs[k]["eligible"])
    text={"en":"How does a compass work?", "zh":"指南针为什么指向北方？",
          "ja":"こんにちは、お元気ですか。","ko":"안녕하세요."}[eligible]
    args=prompt(text,40)
    if model!=OS_MODEL:
        args["kvBits"]=8  # Apple handles its own KV. Gemma has sliding attention.
    answer=turn(c,"selected-"+tag,args)
    assert answer["model"]==model,(model,answer["model"])
    release(c,"after-"+tag)
    return dict(scores={k:v["score"] for k,v in langs.items()},language=eligible,
                selected=answer["engine"],kv=answer["kvBits"])


def handoff(c,peer,gg,*,language="en",trial=1):
    # Compare the actual streamed content with an uninterrupted greedy run.
    args=dict(prompt(LONG[language],224,gg),kvBits=8,contextWindow=4096,cache="off")
    tag=f"{language}-{trial}"
    background="background-"+tag
    foreground="foreground-"+tag
    reference=turn(c,"reference-"+tag,args)
    peer.send(background,"chat",args=args,background=True)
    peer.wait(background,"delta")
    text="What is 3 + 4?" if language=="en" else "三加四等于几？"
    front=turn(c,foreground,dict(prompt(text,16,gg),kvBits=8,contextWindow=4096))
    foreground_end,_=c.wait(foreground)
    finish,r=peer.wait(background)
    pauses=[p for p in peer.packets(background,"stage") if p.get("deferred")]
    assert foreground_end<finish and len(pauses)==r["resumed"]==1,pauses
    at=pauses[0]["cursor"]
    assert 0<at<r["tokens"] and r["kvBits"]==8
    assert reference["text"]==r["text"]=="".join(p["text"] for p in peer.packets(background,"delta"))
    assert pauses[0]["keptWorker"] and not front["cold"]
    return dict(language=language,trial=trial,yieldedAt=at,completedAt=r["tokens"],resumes=r["resumed"],sameText=True,
                frontFirstMs=front["diagnostics"]["firstTextMs"],keptWorker=pauses[0]["keptWorker"],
                frontCold=front["cold"],frontVerifyMs=front.get("verifyMs"),frontLoadMs=front.get("loadMs"))


def fairness(c,gg):
    peers=[]
    try:
        for name in "ABC":
            invitation=c.call("invite-"+name,"invite",name="app"+name,scopes=["chat"],ttl=300)["invitation"]
            sock,peer=attach(invitation)
            peers.append((sock,peer))
            assert peer.wait(None,"ready")[1]["capabilities"]==["chat"]
        a,b,_=[p for _,p in peers]
        a.send("forbidden","importLocal",approved=True,directory="/")
        assert a.wait("forbidden","failed")[1]["code"]=="forbidden"
        rows=[]
        for name,(_,p) in zip("ABC",peers):
            for i in range(3):
                key=f"task-{name}-{i}"
                p.send(key,"chat",args=prompt(LONG["en"],140 if i else 180,gg),background=True)
                if name=="A" and not i:
                    p.wait(key,"started")
                    assert not b.call("other-cancel","cancel",target=key)["accepted"]
                p.wait(key,"queued")
                rows.append((name,p,key))
        starts=[]
        for name,p,key in rows:
            time,r=p.wait(key,"started")
            _,reply=p.wait(key)
            assert reply["model"]==gg and reply["text"]
            starts.append((time,name,r["waitMs"]))
        starts.sort()
        order="".join(name for _,name,_ in starts)
        assert order=="ABCABCABC",order
        result=handoff(c,b,gg)
        return dict(order=order,handoff=result,releaseMs=release(c,"turns"),waitMs={n:[x for _,b,x in starts if b==n] for n in "ABC"},
                    crossCancel=False,guestImport=False)
    finally:
        for sock,_ in peers:
            close(sock)


def restart(engine,home,gg):
    key=secrets.token_hex(32)
    with launch(engine,home) as (c,_,_):
        ep=c.call("api","startAPI",port=0)["endpoint"]
        client=Client(ep,key)
        args=dict(prompt(LONG["en"],224,gg),kvBits=8,contextWindow=1024,overflow="compact")
        args["messages"][:0]=[dict(role="user",content="This is a previous message. "*290),
                               dict(role="assistant",content="Understood.")]
        reference=turn(c,"greedy",args)
        assert reference.get("compacted")
        body=dict(kind="chat",request=dict(model=gg,messages=args["messages"],temperature=0,
                  max_tokens=args["maxTokens"],context_window=1024,kv_bits=8,overflow="compact"))
        path=client.submit(body)
        client.wait(path,lambda r:r["status"]=="running" and r["cursor"]>=5,timeout=30)
        client.request(path+"/pause","POST")
        saved=client.wait(path,lambda r:r["status"]=="paused",timeout=30)
        assert 0<saved["cursor"]<224,saved
        Client(ep,secrets.token_hex(32)).request(path,code=404)
    with launch(engine,home) as (c,_,_):
        ep=c.call("reopen","startAPI",port=0)["endpoint"]
        client=Client(ep,key)
        assert client.request(path)["cursor"]==saved["cursor"]
        client.request(path+"/resume","POST")
        row=client.wait(path,timeout=90)
        r=client.request(path+"/result")
        meta=r["micarun"]
        assert (r["model"],meta["kvBits"],meta["context"],meta["compactedTurns"])==(gg,8,1024,1),meta
        answer=r["choices"][0]["message"]["content"]
        assert answer==reference["text"],(len(answer),len(reference["text"]))
        client.request(path,"DELETE")
        return dict(pausedAt=saved["cursor"],final=row["cursor"],weightBits=row["bits"],kvBits=meta["kvBits"],
                    sameText=True,context=meta["context"],compacted=meta["compactedTurns"],releaseMs=release(c,"final"))


def share(engine,home,source,save):
    with launch(engine,home,shared=True) as (c,_,info):
        gg=imported(c,source)
        before=turn(c,"first",prompt("How does a compass work?",32))
        assert before["engine"]=="mlx"
        release(c,"first")
        save("initial","mlx")
        if info["state"].get("foundationStatus")=="ready":
            save("apple",auto(c,OS_MODEL,"apple"))
        profile=auto(c,gg,"llama")
        save("gguf",profile)
        save("rotation",fairness(c,gg))
        # Evaluate an unconstrained request with all enrolled backends still present.
        question={"zh":"指南针为什么指向北方？","en":"How does a compass work?",
                  "ja":"こんにちは、お元気ですか。","ko":"안녕하세요."}[profile["language"]]
        args=prompt(question,48)
        p=c.call("any-plan","plan",kind="chat",args=args)["plan"]
        live=turn(c,"any-live",args)
        assert p["model"]==live["model"] and p["engine"]==live["engine"]
        save("openChoice",dict(engine=live["engine"],context=live["context"],kvBits=live["kvBits"],
             agreed=True,releaseMs=release(c,"any")))
    # The smaller budget and 8K request still use Auto. Enrollment must survive relaunch.
    with launch(engine,home,cap=1536) as (c,_,_):
        limited=dict(args,contextWindow=8192)
        p=c.call("fit-plan","plan",kind="chat",args=limited)["plan"]
        answer=turn(c,"fit-auto",limited)
        assert p["model"]==answer["model"]==gg and p["kvBits"]==answer["kvBits"]==8,p
        save("constrainedChoice",dict(engine=answer["engine"],context=answer["context"],kvBits=8,
             agreed=True,capMiB=1536,releaseMs=release(c,"auto-limited")))
    return gg


def manifest(language):
    # Realistic but synthetic shipment notes. The lookup is well away from either edge.
    rows=[]
    for i in range(420):
        number=1000+(317*i+93)%8901
        if language=="zh":
            rows.append(f"第{i+1}件：{['茶具','面料','果汁','皮包','咖啡'][i%5]}，寄往{['南昌','上海','珠海','济南'][i%4]}，货号 {number}。")
        else:
            rows.append(f"Shipment {i+1}: {['tea','cloth','juice','bags','coffee'][i%5]} to {['Bath','Dover','York','London'][i%4]}. Label {number}.")
    if language=="zh":
        rows[207]="第208件：唯一的橙色手提箱，寄往苏州，货号 7306。"
        question="橙色手提箱的货号是多少？只用四位数字回答。"
    else:
        rows[207]="Shipment 208: the only orange suitcase, bound for Leeds. Label 7306."
        question="What is the label on the orange suitcase? Answer with just the four digits."
    return "\n".join(rows)+"\n\n"+question


def lookup(engine,home,args,save):
    with launch(engine,home) as (c,_,_):
        gg=imported(c,args.gguf)
        c.call("copy","install",model=QWEN,method="local",directory=str(args.mlx.resolve()),approved=True)
        for model in (QWEN,gg):
            for lang in ("zh","en"):
                for bits in (16,8):
                    a=dict(prompt(manifest(lang),48,model),kvBits=bits)
                    tag=model+"-"+lang+"-"+str(bits)
                    p=c.call("plan-"+tag,"plan",kind="chat",args=a)["plan"]
                    assert p["action"]=="run" and p["context"]>=p["promptTokens"]+48 and p["context"]>8192,p
                    r=turn(c,"ask-"+tag,a,timeout=180)
                    assert p["promptTokens"]==r["promptTokens"] and p["context"]==r["context"]
                    save(tag,dict(engine=r["engine"],language=lang,kvBits=r["kvBits"],promptTokens=r["promptTokens"],
                                  autoWindow=r["context"],matched=re.findall(r"\d+",r["text"])==["7306"],
                                  firstTextMs=r["diagnostics"]["firstTextMs"],releaseMs=release(c,tag)))


def run(args,home):
    engine=args.kit.resolve()/"engine"
    report={}
    def save(key,value):
        print("PASS",key,value,flush=True)
        report[key]=value
        args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    if "memory" in args.checks:
        save("memory",pressure(engine,home/"memory",args.gguf))
        if args.split:
            save("shards",pressure(engine,home/"split",args.split))
    if "restart" in args.checks:
        data=home/"restart"
        with launch(engine,data) as (c,_,_):
            gg=imported(c,args.gguf)
        save("restart",restart(engine,data,gg))
    if "handoff" in args.checks:
        with launch(engine,home/"switch",shared=True) as (c,_,_):
            gg=imported(c,args.gguf)
            invite=c.call("invite","invite",name="peer",scopes=["chat"],ttl=300)["invitation"]
            sock,peer=attach(invite)
            try:
                peer.wait(None,"ready")
                for trial in range(1,4):
                    for language in ("zh","en"):
                        result=handoff(c,peer,gg,language=language,trial=trial)
                        result["releaseMs"]=release(c,f"{language}-{trial}")
                        save(f"handoff-{language}-{trial}",result)
            finally:
                close(sock)
    if "share" in args.checks:
        share(engine,home/"share",args.gguf,save)
    if "lookup" in args.checks:
        lookup(engine,home/"long",args,save)
    save("closed",True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--kit",type=Path,default=ROOT/"dist/MicaRunKit")
    p.add_argument("--mlx",type=Path,required=True)
    p.add_argument("--gguf",type=Path,required=True)
    p.add_argument("--split",type=Path,help="Optional non-initial shard of the same model")
    p.add_argument("--output",type=Path,required=True)
    modes=("memory","restart","share","lookup","handoff")
    p.add_argument("--checks",nargs="+",choices=modes,default=modes)
    with tempfile.TemporaryDirectory(prefix="mica-policy-") as tmp:
        run(p.parse_args(),Path(tmp))
