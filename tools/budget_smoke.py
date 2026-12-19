"""Force contention by lowering only the private controller's budget. No OS pressure injection."""
import argparse
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import time
from smoke import check_pid_gone

BASE=Path(__file__).resolve().parents[1]


def measure(root, home, pack):
    sys.path.insert(0,str(root))
    from micarun.catalog import read_catalog
    from micarun.controller import Controller
    from micarun.engines import Engines
    from micarun.machine import Mac, MIB
    from micarun.motion_spec import MODEL
    from micarun.planner import DEFAULT_MODEL
    models=read_catalog(root/"catalog.json")
    paths={k:(root if m["bundled"] else home)/"models"/k for k,m in models.items()}
    paths[MODEL].mkdir(parents=True)
    for f in pack.iterdir():
        if f.is_file() and not f.is_symlink():
            os.link(f,paths[MODEL]/f.name)
    host=Mac()
    engine=Engines(root,home,models,paths,python=root/"python/bin/python3.13")
    events=queue.Queue()
    controller=Controller(host,engine,events.put,settings={"idle":0})
    def wait(match,timeout=150):
        end=time.monotonic()+timeout
        while True:
            event=events.get(timeout=max(.01,end-time.monotonic()))
            if event["event"] in ("error","failed"):
                raise AssertionError(event)
            if match(event):
                return event
    try:
        with controller.condition:
            assert host.pressure()=="normal" and (host.available() or 0)>6000*MIB
            controller.cap=4300*MIB
        args=dict(prompt="The snowy summit of a mountain reflected in a quiet blue lake at sunrise. "
                         "Soft mist drifts between the pine trees, a slow push in.",seed=134,profile="standard")
        task=controller.submit("movie","generate",args)
        wait(lambda e:e.get("saved") and e.get("cursor")==2)
        initial=controller.snapshot()
        old=initial["workers"]["generate"]
        sample=host.footprint(old)
        assert initial["pressure"]=="normal"
        trigger=time.monotonic()
        controller.submit("front","chat",dict(model=DEFAULT_MODEL,maxTokens=40,temperature=0,
                          messages=[dict(role="user",content="中国的首都是哪里？只回答城市名。")]))
        held=wait(lambda e:e.get("id")=="movie" and e.get("deferred"))
        elapsed=round((time.monotonic()-trigger)*1000)
        check_pid_gone(old)
        assert held["cursor"] in (2,3)
        print("PASS budget preemption",held,sample,elapsed,"ms",flush=True)
        answer=wait(lambda e:e.get("id")=="front" and e["event"]=="done")
        assert "北京" in answer["text"]
        wait(lambda e:e.get("id")=="movie" and e.get("resumed") and e["event"]=="stage")
        transition=wait(lambda e:e.get("id")=="movie" and e.get("precision"))["precision"]
        assert transition["bits"]==6 and transition["at"]==3
        saved=transition["before"]-transition["after"]
        assert saved==110100480, transition
        current=controller.snapshot()
        new=current["workers"]["generate"]
        assert new!=old and current["pressure"]=="normal"
        print("PASS resumed after chat",answer["text"],transition,flush=True)
        result=wait(lambda e:e.get("id")=="movie" and e["event"]=="done")
        assert result["frames"]==33 and result["finalBits"]==6 and result["resumed"]==1
        assert Path(result["path"]).stat().st_size>8192
        check_pid_gone(new)
        assert not engine.pids() and not list(home.glob("motion-*"))
        print("PASS completed, no render process or checkpoint left",flush=True)
        return dict(chip=host.chip,controllerCapMiB=4300,pressure=initial["pressure"],
                    footprintBefore=sample,oldExited=True,releaseMs=elapsed,checkpoint=held["cursor"],
                    foreground=answer["model"],firstMs=answer["visibleMs"],workerChanged=True,
                    transition=transition,frames=result["frames"],peaks=result["peaks"],
                    endWorkers=engine.pids())
    finally:
        controller.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=BASE/"dist/full/MicaRun.app/Contents/Resources/engine")
    parser.add_argument("--pack",type=Path,default=BASE/".build/video-pack/fastmetal-1-3b-qad")
    parser.add_argument("--output",type=Path,default=BASE/".build/budget-result.json")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        report=measure(args.engine.resolve(),Path(tmp),args.pack.resolve())
        args.output.write_text(json.dumps(report,indent=2)+"\n")
