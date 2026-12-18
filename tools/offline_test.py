"""Exercise all desktop inference lanes with IP egress denied to the test process tree."""
import argparse
import errno
import json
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

PROFILE = '(version 1) (allow default) (deny network-outbound (remote ip "*:*"))'


def verify_denial():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        code = probe.connect_ex(("127.0.0.1",9))
        if code not in (errno.EPERM, errno.EACCES):
            raise RuntimeError(f"IP restriction was not applied, errno={code}")
    print("PASS child process cannot open an outbound IP socket",flush=True)


def run(engine, home, fixture):
    verify_denial()
    b = Bridge(engine/"python/bin/python3.13",engine,home)
    try:
        state = b.state()
        assert not state["workers"]
        b.send("settings",idle=30)
        b.state(idle=30)
        ask(b,"first","中国的首都是哪里？只回答城市名。")
        initial = b.done("first")
        assert "北京" in initial["text"]
        print("First local response",initial["model"],initial["visibleMs"],"ms",flush=True)
        pid = b.state()["workers"]["chat"]
        ask(b,"answer","Give a numbered list of forty short tips for writing effective emails.",tokens=160)
        b.submit("movie","video",path=str(fixture/"演示 01.mov"),step=1,audio=False)
        b.submit("ears","asr",path=str(fixture/"voice.m4a"),language="zh")
        b.submit("voice","tts",text="This is a simultaneous speech synthesis request. "*8)
        done, observed = {}, {}
        seen = set()
        maximum = 0
        sample = {}
        deadline = time.monotonic()+120
        while len(done) < 4:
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
        assert "公园" in done["ears"]["text"]
        assert done["voice"]["duration"]>1 and done["movie"]["total"]==6
        assert maximum>=2
        print("PASS overlapping lanes",maximum,json.dumps(sample),"bytes",flush=True)
        b.state(tasks=[])
        b.wait(lambda e:e["event"]=="state" and e["workers"]=={} and not e["warm"],timeout=48)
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
    parser.add_argument("--under-profile",action="store_true")
    args=parser.parse_args()
    app = args.app.resolve()
    engine=app/"Contents/Resources/engine"
    with tempfile.TemporaryDirectory(prefix="MicaRun offline ") as tmp:
        folder=Path(tmp)
        if args.under_profile:
            run(engine,folder,args.fixture)
        else:
            if args.fixture is None:
                generate(folder)
            subprocess.run(["/usr/bin/sandbox-exec","-p",PROFILE,engine/"python/bin/python3.13",
                            "-I","-u","-B",Path(__file__).resolve(),"--under-profile","--app",app,
                            "--fixture",(args.fixture or folder).resolve()],check=True,
                           env={"PATH":"/usr/bin:/bin","HOME":str(folder),
                                "TMPDIR":str(folder),"LANG":"en_US.UTF-8"})


if __name__ == "__main__":
    main()
