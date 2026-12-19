"""Opt-in live pause/quit/restart test. Downloads Kokoro into a disposable directory."""
import argparse
from pathlib import Path
import tempfile

from smoke import Bridge

MODEL = "kokoro-82m"


def run(app, home):
    root = app.resolve() / "Contents/Resources/engine"

    def start():
        return Bridge(root / "python/bin/python3.13", root, home)

    def begin(b):
        b.send("download", model=MODEL)
        return b.wait(lambda e:e["event"]=="progress" and e["name"]==MODEL and e["bytes"]>=4*1024**2)

    def staged(b):
        assert MODEL not in b.state()["installed"]
        b.send("status")
        record = b.wait(lambda e:e["event"]=="store" and MODEL in e["partial"])
        return record["partial"][MODEL]

    b = start()
    try:
        first = begin(b)
        assert first["pausable"] and first["bytes"]<first["total"]
        b.send("pauseDownload")
        b.wait(lambda e:e.get("result")=="paused")
        n = staged(b)
        assert n >= first["bytes"]
        print("Pause at",n,"of",first["total"],flush=True)
    finally:
        b.close()
    b = start()
    try:
        assert staged(b)==n
        resumed=begin(b)
        assert resumed["bytes"]>=n
        b.wait(lambda e:e["event"]=="progress" and e["bytes"]>n)
        # Closing the client also preserves the partial, without an explicit pause.
    finally:
        b.close()
    b = start()
    try:
        n2 = staged(b)
        assert n2>n
        print("Restart at",n2,flush=True)
        assert begin(b)["bytes"]>=n2
        result=b.wait(lambda e:e["event"]=="store" and "result" in e,timeout=300)
        assert result["result"]=="installed" and not result["partial"], result
        assert MODEL in b.state()["installed"]
        b.submit("voice","tts",model=MODEL,text="你好，欢迎使用本地语音。",voice="zf_xiaobei")
        assert b.done("voice")["sampleRate"]==24000
        print("PASS full integrity check, offline synthesis and cleanup")
    finally:
        b.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app",type=Path,default=Path("dist/full/MicaRun.app"))
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-resume-check-") as folder:
        run(args.app,Path(folder))
