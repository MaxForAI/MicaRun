"""Verify that a transient low rate is retried on a later launch in a disposable home."""
from pathlib import Path
import json
import tempfile
import time

from smoke import Bridge, ask, check_pid_gone

ROOT = Path(__file__).resolve().parents[1]


def run():
    engine = ROOT / "dist/full/MicaRun.app/Contents/Resources/engine"
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        record = home / "support/profile.json"
        def launch():
            return Bridge(engine/"python/bin/python3.13",engine,home)

        def finish(bridge):
            bpid = bridge.state()["workers"].get("chat")
            bridge.close()
            if bpid:
                check_pid_gone(bpid)

        b = launch()
        try:
            b.send("profile")
            b.wait(lambda e:e["event"]=="profile" and e["current"])
            first = b.wait(lambda e:e["event"]=="profile" and not e["current"])
            assert first["first"] and first["sample"]["tokens"]==40
            ask(b,"first","中国的首都是哪里？只回答城市名。",model="qwen3-06-4bit")
            greeting = b.done("first")
            assert not greeting["cold"] and "北京" in greeting["text"]
            b.send("greeted")
            b.wait(lambda e:e["event"]=="profile" and not e["first"])
            print("PASS real probe", first["sample"],first["recommended"],"warm first reply",flush=True)
        finally:
            finish(b)
        # Only the temporary sample and clock are changed. The version and
        # device identity are real and the first-turn flag must stay false.
        data = json.loads(record.read_text())
        assert not data["first"] and "北京" not in record.read_text()
        data["sample"].update(tps=19.89,time=int(time.time()))
        record.write_text(json.dumps(data))
        b = launch()
        try:
            b.send("profile")
            slow = b.wait(lambda e:e["event"]=="profile")
            assert slow["provisional"] and not slow["first"] and not slow["current"]
            assert slow["recommended"]=="qwen3-06-4bit" and not b.state()["workers"]
            print("PASS recent low rate is provisional, no duplicate worker",flush=True)
        finally:
            finish(b)
        data["sample"]["time"] -= 601
        record.write_text(json.dumps(data))
        b = launch()
        try:
            b.send("profile")
            b.wait(lambda e:e["event"]=="profile" and e["current"])
            repeat = b.wait(lambda e:e["event"]=="profile" and not e["current"])
            assert not repeat["first"] and repeat["sample"]["time"]>data["sample"]["time"]
            assert repeat["sample"]["tokens"]==40
            assert set(b.state()["installed"])=={"whisper-base","qwen3-06-4bit"}
            print("PASS expired sample replaced, first-turn flag preserved, no downloads",flush=True)
            return dict(chip=first["chip"],total=first["total"],sample=first["sample"],
                        recommended=first["recommended"],greeting=greeting["model"],
                        warm=not greeting["cold"],temporaryRate=slow["sample"]["tps"],
                        expiredSample=repeat["sample"],revised=repeat["recommended"],
                        installedAfter=sorted(b.state()["installed"]))
        finally:
            finish(b)


if __name__=="__main__":
    report = run()
    (ROOT/".build/profile-recheck.json").write_text(json.dumps(report,indent=2)+"\n")
