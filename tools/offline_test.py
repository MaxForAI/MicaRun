"""Exercise all desktop inference lanes with IP egress denied to the test process tree."""
import argparse
import errno
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from smoke import Bridge, ask, check_pid_gone
from video_smoke import generate
sys.path.insert(0, str(HERE.parent/"runtime"))
from micarun.routing import FASTMETAL, FASTWAN, SYSTEM, VISION, VISION_V2, WHISPER

PROFILE = '(version 1) (allow default) (deny network-outbound (remote ip "*:*"))'


def verify_denial():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        code = probe.connect_ex(("127.0.0.1",9))
        if code not in (errno.EPERM, errno.EACCES):
            raise RuntimeError(f"IP restriction was not applied, errno={code}")
    print("PASS child process cannot open an outbound IP socket",flush=True)


def run(engine, home, fixture, pack=None, speech=None, asr=None, vision=VISION):
    verify_denial()
    generator = FASTWAN if pack and pack.name == FASTWAN else FASTMETAL
    voice = speech.name if speech else SYSTEM
    shipped = {m["id"] for m in json.loads((engine/"catalog.json").read_text()) if m["bundled"]}
    ears = asr.name if asr else WHISPER if WHISPER in shipped else None
    for source, name in ((pack, generator), (speech, voice), (asr, ears)):
        if not source:
            continue
        dest = home / "support/models" / name
        dest.mkdir(parents=True)
        for file in source.iterdir():
            if file.is_file() and not file.is_symlink():
                os.link(file,dest/file.name)
    b = Bridge(engine/"python/bin/python3.13",engine,home)
    try:
        state = b.state()
        assert not state["workers"]
        b.send("settings",idle=30)
        b.state(idle=30)
        ask(b,"first","你好！请用中文打个招呼。")
        initial = b.done("first")
        assert initial["text"].strip() and initial["model"] in shipped
        print("First local response",initial["model"],initial["visibleMs"],"ms",flush=True)
        pid = b.state()["workers"]["chat"]
        if pack:
            b.submit("render","generate",model=generator,prompt="A small sailboat drifting across a blue lake at sunrise.",
                     profile="quick",seed=61)
            b.wait(lambda e:e.get("id")=="render" and e.get("current") and e.get("cursor")==1)
        ask(b,"answer","Give a numbered list of forty short tips for writing effective emails.",tokens=160)
        b.submit("movie","video",model=vision,path=str(fixture/"演示 01.mov"),step=1,audio=False)
        if ears:
            b.submit("ears","asr",model=ears,path=str(fixture/"voice.m4a"),language="zh")
        phrase = "你好，今天天气很好，我们一起去公园散步。" if speech else "This is a simultaneous speech synthesis request. "*8
        b.submit("voice","tts",model=voice,text=phrase)
        done, observed = {}, {}
        seen = set()
        maximum = 0
        sample = {}
        deadline = time.monotonic()+120
        while len(done) < 3 + bool(pack) + bool(ears):
            assert time.monotonic()<deadline
            item = b.wait(lambda e:e["event"] in ("state","done"),timeout=120)
            if item["event"]=="done":
                done[item["id"]] = item
                observed[item["id"]] = time.monotonic()
            else:
                current = item["workers"]
                seen.update(current.values())
                maximum=max(maximum,len(current))
                if len(current)>len(sample):
                    sample=item["footprints"]
        assert done["answer"]["text"] and not done["answer"]["cold"]
        if ears:
            assert ("散步" if ears=="whisper-tiny" else "公园") in done["ears"]["text"]
            assert done["ears"]["model"] == ears
        else:
            assert b.state()["asrReserve"] == 0
        assert done["voice"]["duration"]>1 and done["movie"]["total"]==6
        assert [done[k]["model"] for k in ("voice","movie")] == [voice,vision]
        print("PASS requested models", {k:result["model"] for k,result in done.items()}, flush=True)
        if pack:
            assert done["render"]["model"]==generator
            assert done["render"]["frames"]==17 and Path(done["render"]["path"]).stat().st_size>8192
            assert "generate" in sample and "chat" in sample
            print("PASS generated offline MP4",done["render"]["peaks"],flush=True)
        assert maximum>=2
        print("PASS overlapping lanes",maximum,json.dumps(sample),"bytes",flush=True)
        b.state(tasks=[])
        idle=b.wait(lambda e:e["event"]=="state" and e["workers"]=={} and not e["warm"],timeout=48)
        assert idle["receipt"]["cause"]=="idle" and idle["receipt"]["before"]["chat"]>0
        elapsed=time.monotonic()-observed["answer"]
        assert 28 <= elapsed < 46, elapsed
        for child in seen|{pid}:
            check_pid_gone(child)
        print("PASS actual 30 s idle timer, worker exited after",round(elapsed,2),"s",flush=True)
    finally:
        b.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--app",type=Path,default=HERE.parent/"dist/full/MicaRun.app")
    parser.add_argument("--fixture",type=Path)
    parser.add_argument("--pack",type=Path,help="Also exercise a local FastMetal or FastWan pack")
    parser.add_argument("--speech",type=Path,help="Optional local TTS pack named after its catalog ID")
    parser.add_argument("--asr",type=Path,help="Optional local transcription pack named after its catalog ID")
    parser.add_argument("--vision",choices=(VISION,VISION_V2),default=VISION)
    parser.add_argument("--under-profile",action="store_true")
    args=parser.parse_args()
    app = args.app.resolve()
    engine=app/"Contents/Resources/engine"
    with tempfile.TemporaryDirectory(prefix="MicaRun offline ") as tmp:
        folder=Path(tmp)
        if args.under_profile:
            run(engine,folder,args.fixture,args.pack,args.speech,args.asr,args.vision)
        else:
            if args.fixture is None:
                generate(folder)
            subprocess.run(["/usr/bin/sandbox-exec","-p",PROFILE,engine/"python/bin/python3.13",
                            "-I","-u","-B",Path(__file__).resolve(),"--under-profile","--app",app,
                            "--fixture",(args.fixture or folder).resolve(),"--vision",args.vision,
                            *(["--speech",args.speech.resolve()] if args.speech else []),
                            *(["--asr",args.asr.resolve()] if args.asr else []),
                            *(["--pack",args.pack.resolve()] if args.pack else [])],check=True,
                           env={"PATH":"/usr/bin:/bin","HOME":str(folder),
                                "TMPDIR":str(folder),"LANG":"en_US.UTF-8"})


if __name__ == "__main__":
    main()
