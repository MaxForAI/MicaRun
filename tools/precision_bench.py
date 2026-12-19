"""Measure the installed desktop stack in isolated storage with deterministic prompts."""
import argparse
import json
import math
import subprocess
from pathlib import Path
import statistics
import sys
import tempfile

from precision_smoke import BASE, DEFAULT, select, remove
from smoke import Bridge, ask, check_pid_gone

sys.path.insert(0,str(BASE/"runtime"))
from micarun.catalog import read_catalog, valid
from micarun.machine import Mac, MIB
from micarun.precision import targets, PrecisionBank

# Three paired production tasks in each language. The matched string is a
# sanity check only. It doesn't score reasoning, fluency or a complete answer.
CASES = {
    "zh":[
        ("每天有两台机器，每台转写20段录音，连续工作3天。请先写出总段数的阿拉伯数字，再用三点解释如何计算和检查。","120"),
        ("列车06:35从甲站出发，途中行驶95分钟，再停车10分钟到达终点。请先用HH:MM写到达时间，再逐步解释。","08:20"),
        ("请用中文写一份北京两日游计划。先用一句话说明故宫的位置，再分天介绍路线、交通和注意事项。","故宫")],
    "en":[
        ("Two computers each process 20 recordings a day for three days. Write the total as a number first, then explain how to compute and check it in three points.","120"),
        ("A train leaves at 06:35 and spends 95 minutes moving and another 10 minutes stopped before arrival. Start with its arrival time in HH:MM, then explain each step.","08:20"),
        ("Write a two-day itinerary for Beijing. Begin with a sentence locating the Forbidden City, then suggest a route, local transport, and practical tips for each day.","forbidden city")],
}


def release(b):
    b.send("pause")
    b.wait(lambda e:e["event"]=="released")
    assert not b.state(paused=True)["workers"]
    b.send("resume")
    b.state(paused=False)


def measure(b,machine,name,bits):
    state=b.state()
    assert not state["workers"]
    rows=[]
    for lang,items in CASES.items():
        for n,(prompt,key) in enumerate(items):
            task=f"bench{bits}{lang}{n}"
            ask(b,task,prompt,96,name)
            reply=b.wait(lambda e:e.get("id")==task and e["event"]=="done",240)
            assert reply["model"]==name and reply["bits"]==bits and not reply["transitions"]
            assert reply["text"] and "\ufffd" not in reply["text"] and not reply["resumed"], reply
            assert reply["cold"]==(not rows)
            state=b.state(warm=name,warmBits=bits)
            pid=state["workers"]["chat"]
            row={k:reply[k] for k in ("text","cold","visibleMs","tokens","tps","activeBytes","peakBytes")}
            row.update(lang=lang,n=n+1,physical=machine.footprint(pid),matched=key in reply["text"].lower().replace("：",":"))
            rows.append(row)
            print(bits,lang,n+1,row["tokens"],row["tps"],row["physical"],row["matched"],
                  row["text"][:40].replace("\n"," "),flush=True)
    summary={}
    for lang in CASES:
        group=[r for r in rows if r["lang"]==lang]
        summary[lang]=dict(median=statistics.median(r["tps"] for r in group),
                           matched=sum(r["matched"] for r in group))
    summary["physical"]=round(statistics.median(r["physical"] for r in rows))
    summary["peakMLX"]=max(r["peakBytes"] for r in rows)
    summary["coldMs"]=rows[0]["visibleMs"]
    print("summary",name,bits,summary,flush=True)
    release(b)
    check_pid_gone(pid)
    return dict(bits=bits,summary=summary,samples=rows)


def similarity(root,folder,expected,reference,source):
    machine=Mac()
    if (machine.pressure()!="normal" or
            (machine.available() or 0) < min(source["estimateMiB"]*MIB,expected["bytes"]+1500*MIB)):
        raise RuntimeError("Insufficient headroom for paired token measurements")
    if not valid(expected,folder):
        raise RuntimeError("Checkpoint changed")
    output=subprocess.check_output([root/"python/bin/python3.13","-I","-B",
                                   BASE/"tools/precision_similarity.py",folder],timeout=360)
    records=json.loads(output)
    metrics={}
    for lang,row in records.items():
        baseline=reference.setdefault(lang,row)
        assert baseline["tokens"]==row["tokens"]
        count=len(row["tokens"])
        matched=sum(int(x==y) for x,y in zip(row["predictions"],baseline["predictions"],strict=True))
        metrics[lang]=dict(tokens=count,ppl=round(math.exp(-statistics.mean(row["logp"])),4),
                           agreement=round(matched/count,5))
    print("paired tokens",expected["bits"],metrics,flush=True)
    return metrics


def collect(b,source,folder,home,result,save,root,paired):
    machine=Mac()
    name,native=source["id"],source["bits"]
    state=b.state()
    result.update(model=name,chip=state["chip"],version=next(e["version"] for e in b.events if e["event"]=="ready"),
                  total=state["total"],sourceBytes=source["bytes"],measurements=[],conversions=[])
    print("testing",name,state["available"],state["pressure"],flush=True)
    if not source["bundled"]:
        b.send("importModel",model=name,folder=str(folder),precision={"mode":str(native)})
        event=b.wait(lambda e:e["event"]=="store" and e.get("result"),300)
        assert event["result"]=="installed",event
        state=b.state()
        assert state["precisionLibrary"][name]["mode"]==str(native)
    else:
        select(b,name,native)
    assert name in state["installed"]
    result["measurements"].append(measure(b,machine,name,native))
    reference={}
    if paired:
        path=(root if source["bundled"] else home/"support")/"models"/name
        result["measurements"][-1]["paired"]=similarity(root,path,source,reference,source)
    save()
    for bits in targets(source):
        task="pack"+str(bits)
        b.submit(task,"quantize",model=name,bits=bits,useAuto=True)
        samples=[]
        def done(e):
            if e["event"]=="state" and e.get("footprints",{}).get("quantize"):
                samples.append(e["footprints"]["quantize"])
            return e.get("id")==task and e["event"]=="done"
        packed=b.wait(done,600)
        packed["sampledPhysical"]=max(samples,default=None)
        assert packed["bytes"]==source["precisionBytes"][str(bits)],packed
        print("local copy",packed,flush=True)
        result["conversions"].append(packed)
        save()
        assert b.state()["precisionLibrary"][name]["mode"]=="auto"
        select(b,name,bits)
        result["measurements"].append(measure(b,machine,name,bits))
        if paired:
            bank=PrecisionBank(home/"support",{name:source})
            result["measurements"][-1]["paired"]=similarity(
                root,bank.path(name,bits),bank.read(name,bits),reference,source)
        save()
        if bits==4 or native==4:
            # Pressure is sent to this private scheduler only.
            select(b,name,"auto")
            b.send("settings",deep=bits==3)
            b.send("pressure",level="warning")
            b.state(pressure="warning")
            ask(b,"warning","请写出两个中国城市的名称。",32,name)
            reply=b.done("warning")
            assert reply["bits"]==bits,reply
            b.send("pressure",level="normal")
            b.state(pressure="normal")
            release(b)
            result["autoWarningBits"]=reply["bits"]
            result["warningPriority"]="memory" if bits==3 else "balanced"
            b.send("settings",deep=False)
        remove(b,name,bits)
        assert not (home/"support/precisions"/(name+f"-q{bits}")).exists()
    if not source["bundled"]:
        b.send("removeModel",model=name)
        event=b.wait(lambda e:e["event"]=="store" and e.get("result")=="removed")
        assert event["name"]==name and valid(source,folder)
    save()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--engine",type=Path,default=DEFAULT)
    parser.add_argument("--paired",action="store_true")
    args=parser.parse_args()
    root=args.engine.resolve()
    source=read_catalog(root/"catalog.json")[args.folder.name]
    if not valid(source,args.folder,full=False) or not targets(source) or source["kind"]!="chat":
        raise SystemExit("Use a supported text checkpoint with all catalog files")
    result={}
    def save():
        args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    with tempfile.TemporaryDirectory(prefix="precision-eval-",dir=BASE/".build") as directory:
        home=Path(directory)
        b=Bridge(root/"python/bin/python3.13",root,home)
        try:
            collect(b,source,args.folder.resolve(),home,result,save,root,args.paired)
        finally:
            b.close()


if __name__=="__main__":
    main()
