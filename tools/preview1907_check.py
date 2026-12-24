"""Offline 1906 vs 1907 checks. Always use a disposable copy and the staged interpreter."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time


def dispatch(p, legacy, rounds):
    from kit_engine_policy import manifest
    from kv_replay_check import QWEN, MIB
    from micarun.memory_plan import input_bound
    c=p.c
    assert c._asr_budget()==0
    rows=[]
    for budget in (6144,3072):
        c.release_idle()
        with c.condition:
            c.cap=budget*MIB
        for i in range(rounds):
            for lang,tokens in (("zh",8493),("en",7485)):
                args=dict(model=QWEN,messages=[dict(role="user",content=manifest(lang))],
                          maxTokens=48,temperature=0)
                tag=f"manifest-{budget}-{lang}-{i}"
                job=c.submit(tag,"chat",args)
                result=p.terminal(tag,job)
                d=result["diagnostics"]
                row=dict(budgetMiB=budget,language=lang,round=i+1,bound=input_bound(args),
                         passed=result["text"].strip()=="7306",**{k:d.get(k) for k in (
                         "kvBits","context","countedInput","countMs","countWarm","reservedBytes","sampledPeakBytes",
                         "firstTextMs","tokensPerSecond","totalMs","cold")})
                print(json.dumps(row),flush=True)
                rows.append(row)
                if not legacy:
                    assert d["countedInput"]==result["promptTokens"]==tokens and d["kvBits"]==16
                    assert d["context"]==(9216 if lang=="zh" else 8192)
                # A wrong answer is a measured result. Do not discard the rest of the suite.
                assert result["text"].strip()
    c.release_idle()
    c.cap=p.normal
    return rows


def fresh(p):
    """Never reuse an input digest. Each request has a different token count."""
    from kv_replay_check import QWEN
    c=p.c
    c.release_idle()
    result=[]
    pid=None
    for n in range(4):
        text="今天是晴天。"*(620+n*11)+"请仅回复好。"
        tag="fresh-"+str(n)
        job=c.submit(tag,"chat",dict(model=QWEN,messages=[dict(role="user",content=text)],
                                    temperature=0,maxTokens=6))
        answer=p.terminal(tag,job)
        d=answer["diagnostics"]
        assert d["countedInput"]==answer["promptTokens"],d
        assert d["countWarm"]==(n>0),d
        assert not pid or pid==c.engines.chat.pid
        pid=c.engines.chat.pid
        result.append({k:d[k] for k in ("countedInput","countMs","countWarm","firstTextMs")})
        print("FRESH",result[-1],flush=True)
    assert len(set(r["countedInput"] for r in result))==len(result)
    c.release_idle()
    return result


def guard(p,key):
    """Check the actual controller decision after reloading the evidence."""
    from micarun.selection import regression
    c=p.c
    row=c.engines.models[key]
    saved=c.pressure_hint
    cases=[]
    try:
        c.pressure_hint="warning"
        for lang,text in (("ko","한 문장을 작성해 주세요."),("zh","请写一句话。")):
            for force in (0,8):
                args=dict(model=key,messages=[dict(role="user",content=text)],maxTokens=16,kvBits=force)
                choice=c.forecast("chat",args,client="preview-test")
                protect=not force and regression(row,row["bits"],lang,compact=True)
                assert choice.action in ("run","evict"),choice.action
                assert choice.window["kvBits"]==(16 if protect else 8),choice.window
                assert bool(choice.window.get("qualityGuard"))==protect
                cases.append(dict(language=lang,requested=force,selected=choice.window["kvBits"],held=protect))
        print("GUARD DECISIONS",cases,flush=True)
    finally:
        c.pressure_hint=saved
    return cases


def copy_check(p,data,key,bits):
    from micarun.precision import targets
    choices=targets(p.c.engines.models[key])
    assert bits in choices,choices
    job=p.c.submit("local-copy","quantize",dict(model=key,bits=bits,useAuto=False))
    p.wait(job.id,lambda items:any(item["event"]=="done" for item in items),timeout=180)
    return compare(p,data,key,bits)


def compare(p,data,key,bits=None):
    from micarun.quality import Quality
    from micarun.selection import regression
    c=p.c
    c.release_idle()
    c.quality=Quality(c,data)
    model=c.engines.models[key]
    bits=bits if bits is not None else model["bits"]
    c.quality.start(key,bits=bits,compare=True)
    c.quality.thread.join(540)
    assert not c.quality.thread.is_alive(),c.quality.current
    item=c.quality.snapshot()["items"][key]
    assert str(bits) in item["comparisons"],item["problem"]
    pair=item["comparisons"][str(bits)]
    saved=c.quality.file.read_text()
    assert not any(s in saved for s in ("K047","7294","包裹","Parcel",str(data)))
    model.pop("_comparisons",None)
    c.quality=Quality(c,data)
    if str(bits) not in model.get("_comparisons",{}):
        from micarun.quality import _clean, PAIRED_TASKS
        raw=json.loads(saved)
        entry=raw["models"][key]
        sample=raw["comparisons"][key][str(bits)]
        raise AssertionError(dict(saved=list(entry["reports"]),read=list(model.get("_probes",{})),
            same=pair==sample,recordFields=list(entry),profiles=list(sample["profiles"]),
            validRegular=_clean(entry["reports"][str(bits)]["languages"]),
            checked={mode:_clean(group,PAIRED_TASKS) for mode,group in sample["profiles"].items()},
            reference=sample["sourceKey"]==c.quality._stamp(key,sample["sourceBits"]),
            candidate=sample["key"]==c.quality._stamp(key,bits)))
    assert model["_comparisons"][str(bits)]==pair
    for mode,group in pair["profiles"].items():
        print("PAIR",mode,[(lang,r["score"],r["passed"],r["peak"]) for lang,r in group.items()],flush=True)
    for lang in pair["profiles"]["regular"]:
        print("GUARD",lang,regression(model,bits,lang),regression(model,bits,lang,compact=True))
    c.release_idle()
    return pair


def fair(p):
    """Advance one waiting timestamp. All decoding, handoff and timing are real."""
    from kv_replay_check import QWEN, request
    from micarun.fairness import Limits, identity, AGE_SECONDS
    c=p.c
    c.release_idle()
    held=[]
    for lang in ("zh","en"):
        long=request(QWEN,lang,limit=600)
        short=dict(model=QWEN,messages=[dict(role="user",content="What is 3 + 4?")],
                   maxTokens=12,temperature=0,contextWindow=8192)
        baseline=c.submit(lang+"-uninterrupted","chat",long,client="reference",sink=c.emit)
        ref=p.terminal(baseline.id,baseline)
        with c.condition:
            c.turns._next_slice=0
            c.accounts.bind("batch",Limits(1,3072*1024**2))
            c.accounts.bind("editor",Limits(2,3072*1024**2))
            background=c.submit(lang+"-batch","chat",long,background=True,client="batch",sink=c.emit)
            background.created-=AGE_SECONDS+1
            foreground=c.submit(lang+"-live","chat",short,client="editor",sink=c.emit)
        reply=p.terminal(foreground.id)
        answer=p.terminal(background.id,background)
        events=[v for v in p.events if v.get("id")==background.id and v.get("deferred")]
        assert len(events)==1 and 0<events[0]["cursor"]<background.cursor,events
        at=events[0]["cursor"]
        assert baseline.prefix[:at]==background.prefix[:at]
        assert answer["text"]==ref["text"] and background.prefix==baseline.prefix
        with c.condition:
            slow=c.accounts.totals[identity("batch")]
            live=c.accounts.totals[identity("editor")]
            assert slow["done"]==live["done"]==slow["slices"]==1
            assert slow["turns"]==2 and live["turns"]==1
            assert slow["outputTokens"]==answer["tokens"] and live["outputTokens"]==reply["tokens"]
        entry=dict(language=lang,simulatedWaitSeconds=AGE_SECONDS+1,handedOffAfter=at,
                   keptWorker=events[0].get("keptWorker",False),backgroundTokens=background.cursor,
                   firstForegroundMs=reply["diagnostics"]["firstTextMs"],matchedAllTokens=True,
                   foregroundTokens=reply["tokens"],backgroundTurns=slow["turns"])
        held.append(entry)
        print("FAIR",entry,flush=True)
    c.release_idle()
    return held


def gguf_check(p,data,path):
    import hashlib
    import threading
    from kit_engine_policy import manifest
    from kv_replay_check import EXPECTED, MIB
    from micarun.native_chat import install
    from micarun.store import Store
    with path.open("rb") as stream:
        assert hashlib.file_digest(stream,"sha256").hexdigest()==EXPECTED
    c=p.c
    c.release_idle()
    store=Store(c,data=data)
    store.current={}
    install(store,path.resolve(),threading.Event())
    key=next(name for name in c.installed if name.startswith("gguf-"))
    c.cap=3072*MIB
    rows=[]
    retained=None
    for run in range(3):
        for language in ("zh","en"):
            task=c.submit(f"gg-{language}-{run}","chat",dict(model=key,maxTokens=48,temperature=0,
                          messages=[dict(role="user",content=manifest(language))]))
            result=p.terminal(task.id)
            d=result["diagnostics"]
            assert d["engine"]=="llama.cpp" and d["countedInput"]==result["promptTokens"]
            assert d["context"]>=result["promptTokens"]+48
            assert d["countWarm"]==(retained is not None)
            assert not retained or c.engines.chat.pid==retained
            retained=c.engines.chat.pid
            entry=dict(language=language,round=run+1,budgetMiB=3072,
                       passed=result["text"].strip()=="7306",**{k:d[k] for k in
                       ("context","kvBits","countedInput","countMs","countWarm","firstTextMs","reservedBytes","sampledPeakBytes")})
            print("GGUF",entry,flush=True)
            rows.append(entry)
    c.release_idle()
    c.cap=p.normal
    return rows


def run(args):
    sys.path[:0]=[str(args.engine),str(Path(__file__).resolve().parent)]
    if args.source:
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"runtime"))
    from kv_replay_check import Probe, QWEN
    records={}
    with tempfile.TemporaryDirectory(prefix="mica-1907-") as temp:
        data=Path(temp)
        shutil.copytree(args.mlx,data/"models"/QWEN)
        p=Probe(args.engine,data)
        try:
            assert QWEN in p.c.installed
            if args.rounds:
                records["dispatch"]=dispatch(p,args.legacy,args.rounds)
            if args.fresh:
                records["fresh"]=fresh(p)
            if args.fair:
                records["fairness"]=fair(p)
            if args.compare:
                records["comparison"]=compare(p,data,QWEN)
                records["guards"]=guard(p,QWEN)
            if args.copy:
                records["copyComparison"]=copy_check(p,data,QWEN,args.copy)
            if args.gguf:
                records["gguf"]=gguf_check(p,data,args.gguf)
        finally:
            p.close()
        if args.copy:
            from micarun.quality import Quality
            reopened=Probe(args.engine,data)
            try:
                c=reopened.c
                c.quality=Quality(c,data)
                row=c.engines.models[QWEN]
                assert row["_comparisons"][str(args.copy)]==records["copyComparison"]
                c.bank.save(QWEN,str(args.copy))
                job=c.submit("relaunch","chat",dict(model=QWEN,temperature=0,maxTokens=12,
                             messages=[dict(role="user",content="请简短问好。")]))
                answer=reopened.terminal(job.id)
                # Replay the IDs independently with the actual streaming decoder.
                # Byte-level BPE can remove one leading space. Only permit that
                # exact difference from a raw, whole-sequence decode.
                from micarun.chat_format import load_chat_tokenizer
                from micarun.language import final_segment
                folder=c.bank.path(QWEN,args.copy)
                decoder=load_chat_tokenizer(folder,json.loads((folder/"config.json").read_bytes())).detokenizer
                pieces=[]
                for token in job.prefix:
                    decoder.add_token(token)
                    pieces.append(decoder.last_segment)
                decoder.finalize()
                pieces.append(final_segment(decoder.last_segment,answer["finish"]!="length"))
                assert "".join(pieces)==answer["text"]
                raw=reopened.tokenizer.decode(job.prefix,skip_special_tokens=False)
                raw=final_segment(raw,answer["finish"]!="length")
                assert raw in (answer["text"]," "+answer["text"])
                assert answer["bits"]==args.copy
                records["restart"]=dict(bits=answer["bits"],tokens=answer["tokens"],retained=True,
                                        leadingSpaceTrimmed=raw!=answer["text"])
                print("RESTART",records["restart"])
            finally:
                reopened.close()
    args.out.write_text(json.dumps(records,ensure_ascii=False,indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,required=True)
    parser.add_argument("--mlx",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--legacy",action="store_true")
    parser.add_argument("--compare",action="store_true")
    parser.add_argument("--fresh",action="store_true")
    parser.add_argument("--fair",action="store_true")
    parser.add_argument("--copy",type=int)
    parser.add_argument("--gguf",type=Path)
    parser.add_argument("--source",action="store_true")
    run(parser.parse_args())
