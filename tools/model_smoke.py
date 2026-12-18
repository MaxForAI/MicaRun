"""Opt-in download and routing checks. Never touch the user's model library."""
import argparse
from pathlib import Path

from smoke import Bridge, ask, check_pid_gone

BASE = Path(__file__).resolve().parents[1]
SMALL = "qwen3-06-4bit"
OPTIONAL = ["qwen3-06-8bit", "qwen3-4b-instruct"]


def install(bridge, name):
    if name in bridge.state()["installed"]:
        print("Already verified", name, flush=True)
        return
    bridge.send("download", model=name)
    last = -1
    while True:
        event = bridge.wait(lambda e: e["event"] == "progress" or (
            e["event"] == "store" and "result" in e), timeout=360)
        if event["event"] == "store":
            assert event["result"] == "installed", event
            assert event["items"][name] == "managed"
            print("Installed", name, flush=True)
            break
        mark = int(event["bytes"] * 10 / event["total"])
        if mark != last:
            print("Fetched", event["bytes"], "/", event["total"], flush=True)
            last = mark


def check(root, name):
    python = root / "python/bin/python3.13"
    home = BASE / ".build" / ("optional-" + name)
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    b = Bridge(python, root, home)
    try:
        install(b, name)
        b.send("settings", preference="quality", idle=120)
    finally:
        b.close()
    b = Bridge(python, root, home)
    try:
        state = b.state(preference="quality")
        assert name in state["installed"] and not state["workers"]

        def query(label, expected, model="auto", english=False):
            ask(b, label, "What is 8 times 9?" if english else "中国的首都是哪里？只回答城市名。",
                tokens=64, model=model)
            event = b.done(label)
            pid = b.state(warm=expected)["workers"]["chat"]
            print(label, event["model"], event["cold"], event["text"][:92].strip(),
                  event["visibleMs"], "ms", event["peakBytes"], "B", flush=True)
            assert event["model"] == expected
            assert ("72" if english else "北京") in event["text"]
            return pid

        old = query("quality", name)
        assert query("repeat", name, english=True) == old
        b.send("settings", preference="compact")
        compact = query("compact", SMALL)
        check_pid_gone(old)
        b.send("settings", preference="balanced")
        assert query("balanced", SMALL) == compact
        chosen = query("manual", name, name)
        check_pid_gone(compact)
        b.send("pressure", level="warning")
        b.state(pressure="warning", workers={})
        check_pid_gone(chosen)
        ask(b, "warning", "What is 8 times 9?", tokens=64)
        assert b.done("warning")["model"] == SMALL
        b.state(workers={})
        b.send("pressure", level="normal")
        print("PASS verified discovery after restart, model switch and pressure fallback", flush=True)
    finally:
        b.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=BASE / "dist/MicaRun.app")
    parser.add_argument("name", choices=OPTIONAL)
    args = parser.parse_args()
    check(args.app.resolve() / "Contents/Resources/engine", args.name)
