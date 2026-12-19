"""Measure the installed desktop stack in isolated storage with deterministic prompts."""
import argparse
import json
import math
import subprocess
from pathlib import Path
import statistics
import sys
import tempfile
import time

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


# An additional, fixed-format sanity suite. Each task exercises the same
# instruction in both languages. Record the raw answer on every failure.
CHECKS = (
    ("arithmetic","6 个盒子各有 15 枚硬币，取走 17 枚后还剩多少？只输出整数。",
     "Six boxes contain 15 coins each. After 17 coins are removed, how many are left? Return only the integer.","73"),
    ("time","从 23:48 开始录音，37 分钟后结束。只输出结束时间 HH:MM。",
     "A recording starts at 23:48 and lasts 37 minutes. Return only the end time in HH:MM.","00:25"),
    ("state","进度记录为 草稿 → 已批准 → 已撤销。若最后一条是撤销，输出 X，否则输出 Y。只输出一个字母。",
     "Log: drafted, approved, revoked. If the final entry is revoked, output X, otherwise Y. Output one letter only.","X"),
    ("filter","取出 13, 6, -5, 8, -2, 12 中的正偶数，升序。只用英文逗号分隔，不要空格。",
     "Take the positive even numbers in 13, 6, -5, 8, -2, 12. Return ascending values separated by commas without spaces.","6,8,12"),
    ("order","A 在 B 之后，C 在 A 之前但在 B 之后。按时间从早到晚只输出三个连续的大写字母。",
     "A comes after B. C comes before A but after B. Output only the three uppercase letters in chronological order, no spaces.","BCA"),
    ("lookup","北区旧代码 N05，新代码 N17。南区旧代码 S98，新代码 S12。仅返回南区的旧代码。",
     "North previously used N05, now N17. South previously used S98, now S12. Return only the previous South code.","S98"),
    ("code","Python 表达式 sum(range(2, 11, 3)) 的值是多少？只输出整数。",
     "Evaluate the Python expression sum(range(2, 11, 3)). Output only the integer.","15"),
    ("units","一个文件大小为 1.5 GiB，删去 512 MiB 后还剩多少 MiB？只输出整数。",
     "A 1.5 GiB file is shortened by 512 MiB. How many MiB remain? Output only the integer.","1024"),
)


def strict_checks(b,name,bits):
    results={}
    for column,language in enumerate(("zh","en"),1):
        cases=[]
        for task in CHECKS:
            ident=f"check{bits}{language}{task[0]}"
            ask(b,ident,task[column],32,name)
            reply=b.done(ident)
            assert reply["bits"]==bits and reply["model"]==name and not reply["resumed"]
            cases.append(dict(test=task[0],expected=task[-1],text=reply["text"],
                              passed=reply["text"].strip()==task[-1],finish=reply["finish"]))
        passed=sum(c["passed"] for c in cases)
        print("exact",bits,language,passed,"/",len(cases),flush=True)
        results[language]=dict(passed=passed,total=len(cases),cases=cases)
    return results


def release(b):
    b.send("pause")
    b.wait(lambda e:e["event"]=="released")
    assert not b.state(paused=True)["workers"]
    b.send("resume")
    b.state(paused=False)


def measure(b,machine,name,bits,checks):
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
    result=dict(bits=bits,summary=summary,samples=rows)
    if checks:
        result["checks"]=strict_checks(b,name,bits)
    release(b)
    check_pid_gone(pid)
    return result


def similarity(root,folder,expected,reference,source):
    machine=Mac()
    required=min(source["estimateMiB"]*MIB,expected["bytes"]+1500*MIB)
    # Metal pages may become available after the old worker has already exited.
    # Wait for the original admission threshold. Never weaken it for a benchmark.
    deadline=time.monotonic()+90
    for step in range(361):
        pressure,available=machine.pressure(),machine.available() or 0
        if pressure=="normal" and available>=required:
            break
        if step%20==0:
            print("waiting for headroom",pressure,available,"need",required,flush=True)
        if time.monotonic()>=deadline:
            raise RuntimeError("Insufficient headroom for paired token measurements")
        time.sleep(.25)
    else:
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


def collect(b,source,folder,home,result,save,root,paired,checks):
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
    result["measurements"].append(measure(b,machine,name,native,checks))
    save()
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
        result["measurements"].append(measure(b,machine,name,bits,checks))
        save()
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
    parser.add_argument("--checks",action="store_true",help="Run 8 strict short answers per language")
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
            collect(b,source,args.folder.resolve(),home,result,save,root,args.paired,args.checks)
        finally:
            b.close()


if __name__=="__main__":
    main()
