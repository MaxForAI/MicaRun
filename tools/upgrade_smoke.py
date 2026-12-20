"""Rehearse sealed app imports with a temporary home and real MLX / Whisper.

Only this test harness can constrain reported RAM. The app ships no override.
Run with --engine PATH --source /path/to/MicaRun.app [--source ...].
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile
from smoke import ask, Bridge, check_pid_gone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"runtime"))
from micarun.catalog import read_catalog
from micarun.downloads import Download
from micarun.machine import Mac, GIB
from micarun.planner import budget

CHAT, WHISPER = "qwen3-06-4bit", "whisper-base"
OPTIONS = dict(idle=300, preference="speed", adaptive=False, deep=False, keepTasks=False,
               routes={"asr": WHISPER, "chat": CHAT, "api:chat": CHAT, "tts": "macos-speech"})


def new_bridge(engine, home, size):
    if not size:
        entry = engine
    else:
        entry = home/"test-limit"
        entry.mkdir(exist_ok=True)
        source = """import runpy,sys
from pathlib import Path
engine=Path(%r)
sys.path.insert(0,str(engine))
from micarun.machine import Mac,GIB
class Limited(Mac):
    def __init__(self):
        super().__init__()
        self.total = min(%d*GIB,self.total)
    def available(self):
        value=super().available()
        return min(value,self.total-3*GIB) if value is not None else None
import micarun.machine
micarun.machine.Mac=Limited
runpy.run_path(str(engine/'launch.py'),run_name='__main__')
""" % (str(engine),size)
        (entry/"launch.py").write_text(source)
    return Bridge(engine/"python/bin/python3.13", entry, home)


def seed(engine, data):
    catalog = read_catalog(engine/"catalog.json")
    (data/"models").mkdir(parents=True)
    partial = "qwen3-8b-4bit"
    dl = Download(catalog[partial], data/"models"/partial)
    dl.begin("auto")
    piece = dl.root/"sample.part"
    piece.write_bytes(b"preserve me")
    dl.save(piece.stat().st_size)
    preset = dict(id="preset_"+"0"*16, name="My Voice", model="macos-speech",
                  voice="Samantha", rate=190, shared=False)
    mac = Mac()
    for file, content in {
        "settings": OPTIONS,
        "voices": dict(voices=[preset], selected=preset["id"]),
        "profile": dict(first=False, identity=dict(chip=mac.chip,total=mac.total,
                                                    schema=1,revision=catalog[CHAT]["revision"])),
        "precision": {CHAT:"4"}
    }.items():
        (data/(file+".json")).write_text(json.dumps(content))
    return partial, {p:p.read_bytes() for p in (piece, dl.marker, *data.glob("*.json"))}


def check(engine, app, home, limits):
    subprocess.run(["/usr/bin/codesign","--verify","--deep","--strict",str(app)],check=True)
    version = plistlib.loads((app/"Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]
    data = home/"support"
    partial, saved = seed(engine, data)
    with closing(new_bridge(engine, home, None)) as b:
        event = next(e for e in b.events if e["event"]=="ready")
        assert event["event"] == "ready" and event["first"] is False
        voices = b.wait(lambda e:e["event"] == "voices")
        assert voices["presets"][0]["name"] == "My Voice" and not voices["presets"][0]["shared"]
        before = b.state(**OPTIONS)
        assert not {CHAT,WHISPER}.intersection(before["installed"])
        for key in ["added", "retained"]:
            b.send("importLegacy", folder=str(app))
            row = b.wait(lambda e:e.get("name")=="legacy-app" and "result" in e)
            assert row["result"] == "installed" and set(row[key]) == {CHAT, WHISPER}, row
            assert all(row["items"][n]=="managed" for n in row[key])
            assert row["partial"][partial] == len(b"preserve me")
    results = []
    for limit in [None, *limits]:
        with closing(new_bridge(engine, home, limit)) as b:
            state = b.state(**OPTIONS)
            assert {CHAT,WHISPER} <= set(state["installed"])
            assert state["precisionLibrary"][CHAT]["mode"] == "4"
            if limit:
                assert state["total"] == limit*GIB and state["cap"] == budget(limit*GIB)
            ask(b, "hello", "请用中文向我打招呼。", tokens=36, model=state["routes"]["chat"])
            reply = b.done("hello")
            assert reply["text"].strip() and reply["model"]==CHAT and reply["bits"]==4
            workers = b.state()["workers"]
            b.submit("sample", "tts", voice="Samantha", model="macos-speech",
                     text="This is a simple test of local speech recognition. We will meet at the library tomorrow.")
            fixture = b.done("sample")["path"]
            b.submit("speech", "asr", path=fixture, model=state["routes"]["asr"], language="en")
            speech = b.done("speech")
            assert "library" in speech["text"].lower() and "tomorrow" in speech["text"].lower(), speech["text"]
            b.send("pause")
            b.wait(lambda e:e["event"]=="released")
            assert not b.state(paused=True,releasing=False)["workers"]
            for pid in workers.values():
                check_pid_gone(pid)
            assert all(p.read_bytes()==content for p,content in saved.items())
            results.append(dict(simulatedGiB=limit,cap=state["cap"],chat=reply["model"],bits=reply["bits"],
                                nonempty=True,asr=WHISPER,transcript=speech["text"].strip(),released=True))
    return dict(source=version,verified=True,settingsAndPartialUnchanged=True,
                duplicateImportRetained=True,runs=results)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",required=True,type=Path)
    parser.add_argument("--source",action="append",required=True,type=Path)
    parser.add_argument("--limits",action="store_true")
    parser.add_argument("--offline",action="store_true",help="Deny IP egress in the test tree")
    parser.add_argument("--verify-denied",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--out",type=Path)
    a=parser.parse_args()
    if a.offline:
        from offline_test import PROFILE
        child=[arg for arg in sys.argv[1:] if arg!="--offline"]
        subprocess.run(["/usr/bin/sandbox-exec","-p",PROFILE,sys.executable,"-B","-u",__file__,
                        "--verify-denied",*child],check=True)
        return
    if a.verify_denied:
        from offline_test import verify_denial
        verify_denial()
    runs=[]
    for path in a.source:
        with tempfile.TemporaryDirectory(prefix="MicaRun-Migration-") as tmp:
            run = check(a.engine.resolve(),path.resolve(),Path(tmp),[8,16] if a.limits else [])
            runs.append(run)
            print(json.dumps(run,ensure_ascii=False),flush=True)
    if a.out:
        a.out.write_text(json.dumps(dict(device=Mac().chip,total=Mac().total,
                                        macOS=platform.mac_ver()[0],outboundDenied=a.verify_denied,
                                        upgrades=runs),indent=2)+"\n")


if __name__=="__main__":
    main()
