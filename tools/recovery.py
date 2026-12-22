"""Destructive inputs are applied to disposable copies only. No user model is modified."""
from pathlib import Path
import argparse
import json
import shutil
import tempfile
import time

from smoke import Bridge, ask, check_pid_gone


def run(engine, home):
    python = engine / "python/bin/python3.13"
    local = home / "临时引擎"
    local.mkdir()
    for item in ("catalog.json", "launch.py", "worker.py"):
        shutil.copyfile(engine/item, local/item)
    for item in ("micarun", "models", "bin"):
        shutil.copytree(engine/item, local/item)
    original = (local/"worker.py").read_bytes()
    (local/"worker.py").write_text("raise SystemExit(2)\n")
    (home/"support").mkdir()
    (home/"support/settings.json").write_text(json.dumps({"preference":[]}))
    invalid = home/"无效输入.wav"
    invalid.write_bytes(b"not a sound")
    b = Bridge(python, local, home)
    try:
        b.state(preference="balanced", idle=120, workers={})
        ask(b, "crash", "hi")
        failure = b.wait(lambda e:e.get("id")=="crash" and e["event"]=="failed")
        assert "提前退出" in failure["message"]
        b.state(tasks=[],workers={})
        (local/"worker.py").write_bytes(original)
        b.submit("brokenAudio","asr",path=str(invalid))
        b.wait(lambda e:e.get("id")=="brokenAudio" and e["event"]=="failed")
        assert invalid.read_bytes() == b"not a sound"
        print("PASS bad preferences, exited worker and invalid audio preserved", flush=True)
        ask(b,"cold","你好")
        b.wait(lambda e:e["event"]=="stage" and e.get("id")=="cold")
        deadline = time.monotonic()+8
        while True:
            state = b.state()
            if "chat" in state["workers"]:
                break
            assert time.monotonic() < deadline and state["tasks"]
            time.sleep(.03)
        assert not state["warm"]
        b.send("pause")
        b.wait(lambda e:e["event"]=="released")
        check_pid_gone(state["workers"]["chat"])
        assert any(e["event"]=="cancelled" and e.get("id")=="cold" for e in b.events)
        b.send("resume")
        b.state(paused=False, workers={})
        ask(b,"retry","你好！请用中文打个招呼。")
        reply = b.done("retry")
        assert reply["text"].strip()
        model = reply["model"]
        warm = b.state(warm=model)["workers"]["chat"]
        print("PASS pause during cold load, worker reaped, clean retry", flush=True)
        ask(b,"veryLong","哈x"*21000)
        failure = b.wait(lambda e:e.get("id")=="veryLong" and e["event"]=="failed")
        context = next(m["context"] for m in json.loads((local/"catalog.json").read_text()) if m["id"]==model)
        assert str(context) in failure["message"], failure
        assert b.state(tasks=[],warm=model)["workers"]["chat"] == warm
        b.send("releaseIdle")
        b.state(tasks=[],workers={})
        check_pid_gone(warm)
        cfg = local/"models"/model/"config.json"
        before = cfg.read_bytes()
        cfg.write_bytes(b"!" + before[1:])
        ask(b,"sameLength","你好",model=model)
        failure = b.wait(lambda e:e.get("id")=="sameLength" and e["event"]=="failed")
        assert "校验" in failure["message"] and model not in b.state()["installed"]
        cfg.write_bytes(before)
        print("PASS overlong prompt, same-length corruption blocked and excluded", flush=True)
    finally:
        b.close()
    b = Bridge(python,local,home)
    try:
        ask(b, "long", "List every number from 1 to 1000 on separate lines.", tokens=1900)
        b.wait(lambda e:e.get("id")=="long" and e["event"]=="delta")
        pid = b.state()["workers"]["chat"]
        ask(b,"queued","hi")
        b.wait(lambda e:e.get("id")=="queued" and e["event"]=="queued")
    finally:
        b.close()
    check_pid_gone(pid)
    print("PASS bridge EOF interrupted active and queued tasks without orphaning MLX", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--app",type=Path,default=Path("dist/MicaRun.app"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun errors ") as tmp:
        run(args.app.resolve() / "Contents/Resources/engine", Path(tmp))
