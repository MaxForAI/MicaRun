"""Reuse real model files and preferences across two application bundles in a disposable home."""
import argparse
from pathlib import Path
import tempfile

from smoke import Bridge, ask
from update_feed import sha256


def snapshot(directory):
    return {p.relative_to(directory): sha256(p) for p in directory.rglob("*") if p.is_file()}


def bridge(app, home):
    engine = app.resolve() / "Contents/Resources/engine"
    return Bridge(engine / "python/bin/python3.13", engine, home)


def run(old, new, model):
    name = "qwen3-06-8bit"
    routes = {"chat": name, "api:chat": name, "asr": "whisper-base"}
    with tempfile.TemporaryDirectory(prefix="MicaRun-data-check-") as folder:
        home = Path(folder)
        support = home / "support"
        before = bridge(old, home)
        try:
            previous = next(e["version"] for e in before.events if e["event"] == "ready")
            before.send("importModel", model=name, folder=str(model.resolve()))
            result = before.wait(lambda e: e["event"] == "store" and "result" in e)
            assert result["result"] == "installed", result.get("message")
            before.send("settings", idle=300, routes=routes, adaptive=False)
            before.send("setPrecision", model=name, mode="8")
            before.wait(lambda e: e["event"] == "precisionSaved" and e["model"] == name)
            before.send("greeted")
            original = before.state(idle=300, routes=routes, adaptive=False)
            assert name in original["installed"] and original["precisionLibrary"][name]["mode"] == "8"
        finally:
            before.close()
        files = snapshot(support)
        assert any(str(f).startswith("models/" + name + "/") for f in files)
        after = bridge(new, home)
        try:
            ready = next(e for e in after.events if e["event"] == "ready")
            latest = ready["version"]
            assert not ready["first"]
            state = after.state()
            for prop in ("idle", "routes", "adaptive", "preference", "deep", "adjustPinned"):
                assert original[prop] == state[prop], prop
            assert name in state["installed"] and state["precisionLibrary"][name]["mode"] == "8"
            after.send("reserveRestart", ticket="idle")
            assert after.wait(lambda e: e["event"] == "restartChecked" and e["ticket"] == "idle")["allowed"]
            after.send("releaseRestart", ticket="idle")
            ask(after, "reuse", "中国的首都是哪里？只回答城市名。", model=name)
            after.send("reserveRestart", ticket="busy")
            assert not after.wait(lambda e: e["event"] == "restartChecked" and e["ticket"] == "busy")["allowed"]
            answer = after.done("reuse")
            assert "北京" in answer["text"] and answer["bits"] == 8
        finally:
            after.close()
        assert files == snapshot(support), "The new runtime changed persistent files"
        print(f"{previous} -> {latest}: {len(files)} unchanged files, preserved defaults and precision,"
              " busy relaunch deferred, 8-bit inference passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True, help="Local qwen3-06-8bit directory")
    args = parser.parse_args()
    run(args.old, args.new, args.model)
