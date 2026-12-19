"""Exercise per-model expert and last-step video controls in a disposable home."""
from pathlib import Path
import argparse
import json
import tempfile

from precision_bench import release
from precision_smoke import BASE, DEFAULT, clone, select
from generation_smoke import sample, COAST
from smoke import Bridge, ask, check_pid_gone
from micarun.elastic import ELASTIC_ID
from micarun.machine import MIB, Mac
from micarun.motion_spec import MODEL as VIDEO


def check_experts(b):
    machine=Mac()
    results={}
    b.send("settings",idle=120)
    ready=b.state(idle=120)
    assert ready["pressure"]=="normal" and (ready["available"] or 0)>16500*MIB
    assert ELASTIC_ID in ready["installed"]
    pid=None
    for mode,level in (("compact",2),("light",1),("source",0)):
        select(b,ELASTIC_ID,mode)
        ask(b,mode,"中国的首都是哪里？只答地名。",24,ELASTIC_ID)
        result=b.wait(lambda e:e.get("id")==mode and e["event"]=="done",240)
        assert result["precisionLevel"]==level and result["text"].strip()
        active=b.state(warm=ELASTIC_ID)
        if pid is None:
            pid=active["workers"]["chat"]
        else:
            assert active["workers"]["chat"]==pid and not result["cold"]
        row={k:result[k] for k in ("model","precisionLevel","text","cold","activeBytes")}
        row["footprint"]=machine.footprint(pid)
        results[mode]=row
        print(mode,row,flush=True)
    assert results["compact"]["activeBytes"]<results["light"]["activeBytes"]<results["source"]["activeBytes"]
    release(b)
    check_pid_gone(pid)
    return results


def check_video(b):
    results={}
    assert VIDEO in b.state()["installed"]
    for bits in (6,8):
        select(b,VIDEO,bits)
        _,details=sample(b,"clip"+str(bits),"quick",COAST,42)
        assert details["finalBits"]==bits and len(details["transitions"])==int(bits==6)
        results[str(bits)]=details
        b.state(workers={})
    assert results["6"]["mp4SHA256"]!=results["8"]["mp4SHA256"]
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("source",type=Path,help="Installed P14 or FastMetal folder")
    parser.add_argument("output",type=Path)
    parser.add_argument("--engine",type=Path,default=DEFAULT)
    args=parser.parse_args()
    assert args.source.name in (ELASTIC_ID,VIDEO)
    engine=args.engine.resolve()
    with tempfile.TemporaryDirectory(prefix="precision-profiles-",dir=BASE/".build") as tmp:
        home=Path(tmp)
        clone(args.source.resolve(),home)
        bridge=Bridge(engine/"python/bin/python3.13",engine,home)
        try:
            print("available",bridge.state()["available"],flush=True)
            report=(check_video if args.source.name==VIDEO else check_experts)(bridge)
        finally:
            bridge.close()
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print("PASS",args.source.name,flush=True)
