"""Force all five real lanes to give up their workers together, then resume offline."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline_test import PROFILE, verify_denial
from smoke import Bridge, ask, check_pid_gone
from video_smoke import generate

BASE = Path(__file__).resolve().parents[1]
LANES = {"asr","tts","video","chat","generate"}


def run(engine, home, at_start):
    verify_denial()
    b = Bridge(engine/"python/bin/python3.13", engine, home)
    try:
        state = b.state()
        assert state["pressure"] == "normal" and not state["workers"]
        assert "fastmetal-1-3b-qad" in state["installed"]
        ask(b, "prime", "中国的首都是哪里？只答城市。", model="qwen3-4b-instruct")
        assert "北京" in b.done("prime")["text"]
        b.submit("generate", "generate", prompt="Gentle waves roll into a rocky bay in morning sunlight.",
                 profile="standard", seed=85)
        b.wait(lambda e:e.get("id")=="generate" and e.get("saved") and e.get("cursor")==2,timeout=180)
        ask(b, "chat", "请从第一条开始，列出一百条城市旅行建议，每条不少于二十个字。",
            tokens=300,model="qwen3-4b-instruct")
        b.wait(lambda e:e["event"]=="delta" and e.get("id")=="chat")
        b.submit("video","video",path=str(home/"演示 01.mov"),step=1,audio=False)
        if not at_start:
            b.wait(lambda e:e["event"]=="frame" and e["index"]==0)
        b.submit("asr","asr",path=str(home/"voice.m4a"),language="zh")
        b.submit("tts","tts",text="This is a simultaneous local speech synthesis request. "*28)
        joint = b.wait(lambda e:e["event"]=="state" and set(e["workers"])==LANES,timeout=10)
        if not at_start:
            # afconvert is a short-lived precursor to Whisper. Require actual
            # transcription and a partly analysed movie before the interruption.
            deadline = time.monotonic()+5
            while True:
                tasks={t["kind"]:t for t in joint["tasks"]}
                counts={k:(v or 0)//1048576 for k,v in joint["footprints"].items()}
                if (set(joint["workers"])==LANES and tasks["asr"]["stage"]=="离线转写中"
                        and counts["asr"]>=32 and counts["tts"]>=3
                        and tasks["video"]["cursor"]>=1 and tasks["chat"]["cursor"]>=2):
                    print("Active footprints in MiB",counts,flush=True)
                    break
                if time.monotonic()>deadline or len(tasks)!=5:
                    raise AssertionError(("No full workload overlap",counts,tasks))
                time.sleep(.008)
                joint=b.state()
        began = time.monotonic()
        b.send("pressure",level="critical")
        idle = b.wait(lambda e:e["event"]=="state" and e["pressure"]=="critical"
                      and not e["workers"] and len(e["tasks"])==5
                      and all(t["resumed"]==1 and not t["running"] for t in e["tasks"]),timeout=20)
        for pid in joint["workers"].values():
            check_pid_gone(pid)
        ms = round((time.monotonic()-began)*1000)
        marks = {t["kind"]:t["cursor"] for t in idle["tasks"]}
        assert idle["activeBytes"]==0 and 0 < marks["chat"] < 300 and marks["generate"] in (2,3)
        if not at_start:
            assert 0 < marks["video"] < 6 and marks["chat"] > 1
        print("PASS five old workers exited",ms,"ms",marks,flush=True)
        b.send("pressure",level="normal")
        done = {}
        while len(done)<5:
            item = b.wait(lambda e:e["event"]=="done",timeout=150)
            done[item["kind"]] = item
        assert set(done)==LANES
        relevant = [e for e in b.events if e.get("id") in LANES]
        for test in (lambda e:e["event"]=="started",lambda e:e.get("deferred"),
                     lambda e:e["event"]=="stage" and e.get("resumed")==1,
                     lambda e:e["event"]=="done"):
            assert Counter(e["id"] for e in relevant if test(e))==Counter(LANES)
        assert "公园" in done["asr"]["text"] and done["tts"]["duration"]>1
        assert Path(done["tts"]["path"]).stat().st_size>1024
        assert [e["index"] for e in relevant if e["event"]=="frame"]==list(range(6))
        text="".join(e["text"] for e in relevant if e["event"]=="delta")
        assert text==done["chat"]["text"] and "\ufffd" not in text and text.strip()
        assert done["generate"]["frames"]==33 and Path(done["generate"]["path"]).stat().st_size>8192
        assert [e["cursor"] for e in relevant if e.get("saved")]==[1,2,3,4,5]
        after = b.state(tasks=[])
        assert set(after["workers"])=={"chat"} and after["workers"]["chat"]!=joint["workers"]["chat"]
        b.send("pause")
        b.wait(lambda e:e["event"]=="released")
        b.state(workers={},tasks=[],paused=True)
        for event in b.events:
            for pid in event.get("workers",{}).values():
                check_pid_gone(pid)
        assert not list(home.rglob("motion-*"))
        print("PASS five resumed once, complete streams, no duplicate frames or surviving worker",flush=True)
        return dict(chip=state["chip"],ipDenied=True,pressureInjected="critical",lanes=sorted(LANES),
                    initialFootprints=joint["footprints"],allExitedMs=ms,
                    cursors=marks,retainedActiveBytes=idle["activeBytes"],resumedOnce=sorted(done),
                    completedTokens=done["chat"]["tokens"],ttsSeconds=done["tts"]["duration"],
                    asrPhraseVerified=True,sampledFrames=6,generatedFrames=33,
                    remainingWorkers=0,remainingCheckpoints=0)
    finally:
        b.close()


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=BASE/"dist/offline/MicaRun.app/Contents/Resources/engine")
    parser.add_argument("--output",type=Path,default=BASE/".build/reclaim-all.json")
    parser.add_argument("--isolated",type=Path)
    parser.add_argument("--at-start",action="store_true",help="Interrupt as soon as five PIDs appear")
    args=parser.parse_args()
    root=args.engine.resolve()
    if args.isolated:
        report=run(root,args.isolated,args.at_start)
        args.output.write_text(json.dumps(report,indent=2)+"\n")
    else:
        with tempfile.TemporaryDirectory(prefix="MicaRun five ") as tmp:
            home=Path(tmp).resolve()
            generate(home)
            subprocess.run(["/usr/bin/sandbox-exec","-p",PROFILE,root/"python/bin/python3.13",
                            "-I","-u","-B",Path(__file__).resolve(),"--isolated",home,
                            "--engine",root,"--output",args.output.resolve(),*(["--at-start"] if args.at_start else [])],
                           env={"PATH":"/usr/bin:/bin","HOME":str(home),
                                "TMPDIR":str(home),"LANG":"en_US.UTF-8"},check=True)
