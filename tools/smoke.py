"""Exercise a staged or packaged app without microphone, speaker, network or developer PATH."""
from pathlib import Path
import argparse
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import wave


class Bridge:
    def __init__(self, python, root, home):
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8",
               "MICA_DIAGNOSTICS": "1", "TMPDIR": str(home)}
        self.p = subprocess.Popen([str(python), "-I", "-u", "-B", str(root / "launch.py"),
                                   "--data", str(home / "support")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=home, env=env,
                                  text=True, encoding="utf-8", bufsize=1)
        self.events = []
        self.q = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.wait(lambda e: e["event"] == "ready")

    def _read(self):
        for line in self.p.stdout:
            self.q.put(json.loads(line))
        self.q.put(None)

    def send(self, op, **payload):
        print(json.dumps(dict(op=op, **payload), ensure_ascii=False), file=self.p.stdin, flush=True)

    def submit(self, id, kind="chat", **args):
        self.send("submit", id=id, kind=kind, args=args)

    def wait(self, match, timeout=100):
        deadline = time.monotonic() + timeout
        while True:
            try:
                item = self.q.get(timeout=max(.01, deadline-time.monotonic()))
            except queue.Empty as e:
                raise AssertionError(f"Timed out: {self.events[-3:]}") from e
            if item is None:
                raise AssertionError(f"Bridge exited: {self.p.poll()}")
            self.events.append(item)
            if match(item):
                return item
            if item["event"] in ("error", "failed"):
                raise AssertionError(item)

    def done(self, task_id):
        return self.wait(lambda e: e.get("id") == task_id and e["event"] == "done")

    def state(self, **expected):
        self.send("status")
        return self.wait(lambda e: e["event"] == "state" and all(e[k] == v for k,v in expected.items()))

    def close(self):
        self.p.stdin.close()
        try:
            assert self.p.wait(timeout=15) == 0
        finally:
            if self.p.poll() is None:
                self.p.kill()
                self.p.wait()
            self.p.stdout.close()


def check_pid_gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError(f"Still alive: {pid}")


def ask(bridge, task_id, content, tokens=32, model="auto"):
    bridge.submit(task_id, messages=[{"role":"user", "content":content}],
                  maxTokens=tokens, temperature=0, model=model)


def smoke(python, root, home, rounds):
    bundled = [m for m in json.loads((root/"catalog.json").read_text()) if m["bundled"]]
    if len(bundled) == 1 and bundled[0].get("starter"):
        from starter_smoke import run
        return run(python, root, home, rounds)
    b = Bridge(python, root, home)
    try:
        state = b.state()
        assert not state["workers"] and "whisper-base" in state["installed"]
        selected = "qwen3-4b-instruct" if "qwen3-4b-instruct" in state["installed"] else "qwen3-06-4bit"
        print("launch", state["chip"], state["installed"], flush=True)
        b.send("settings", idle=120)
        audio = {}
        for lang, text, key in [
            ("zh", "你好，今天天气很好，我们一起去公园散步。", "公园"),
            ("en", "Hello there, this is a short test of local speech recognition.", "local speech"),
        ]:
            b.submit("voice"+lang, "tts", text=text)
            r = b.done("voice"+lang)
            assert r["duration"] > 1
            with wave.open(r["path"]) as f:
                assert f.getnchannels() == 1 and f.getframerate() == 24000
            audio[lang] = r["path"]
            b.submit("ears"+lang, "asr", path=r["path"], language=lang)
            transcript = b.done("ears"+lang)["text"]
            print("ASR", lang, r["duration"], transcript, flush=True)
            assert key in transcript, transcript
        for n in range(rounds):
            for lang, question, answer in [
                    ("zh", "中国的首都是哪里？只回答城市名。", "北京"),
                    ("en", "What is 8 times 9? Only answer the number.", "72")]:
                i = f"ask-{n}-{lang}"
                ask(b, i, question)
                r = b.done(i)
                assert answer in r["text"], r
                assert r["cold"] == (n == 0 and lang == "zh")
                chunks = "".join(e["text"] for e in b.events if e.get("id") == i and e["event"] == "delta")
                assert chunks == r["text"]
                print("chat", i, r["text"].strip(), "cold", r["cold"], "TTFT ms", r["visibleMs"], flush=True)
        idle = b.state(warm=selected)
        pid = idle["workers"]["chat"]
        ask(b, "long", "List all whole numbers from one through one thousand, one number per line.", 1800)
        b.wait(lambda e: e.get("id") == "long" and e["event"] == "delta")
        ask(b, "next", "Hello")
        b.submit("overlap", "asr", path=audio["en"], language="en")
        b.send("cancel", id="next")
        start = len(b.events)
        result = b.done("overlap")
        assert "local speech" in result["text"]
        samples = [e for e in b.events[start:] if e["event"]=="state" and
                   {"chat","asr"} <= e["workers"].keys() and
                   any(t["id"]=="overlap" and t["stage"]=="离线转写中" for t in e["tasks"])]
        assert samples, "No live Whisper PID observed during chat"
        overlap = max(samples,key=lambda e:e["footprints"].get("asr") or 0)
        print("overlap", overlap["workers"], overlap["footprints"], flush=True)
        assert any(e.get("id") == "next" and e["event"] == "cancelled" for e in b.events)
        b.send("pause")
        r = b.wait(lambda e: e["event"] == "released")
        print("release", r, flush=True)
        check_pid_gone(pid)
        assert not b.state(paused=True, releasing=False)["workers"]
        ask(b, "blocked", "hello")
        assert "暂停" in b.wait(lambda e: e["event"] == "failed" and e.get("id") == "blocked")["message"]
        b.send("resume")
        b.send("settings", idle=0)
        ask(b, "recover", "中国的首都是哪里？只回答城市名。")
        assert b.done("recover")["cold"]
        b.state(warm="", workers={}, tasks=[], paused=False, idle=0)
        b.send("settings", idle=120)
        print("PASS resume, immediate idle eviction", flush=True)
    finally:
        b.close()
    assert not Path(audio["en"]).exists()
    print("PASS private audio cleanup", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, default=Path("dist/MicaRun.app"))
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--python", type=Path)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    root = (args.engine or (args.app / "Contents/Resources/engine")).resolve()
    python = (args.python or (root / "python/bin/python3.13")).resolve()
    with tempfile.TemporaryDirectory(prefix="MicaRun 离线 测试 ") as home:
        smoke(python, root, Path(home), args.rounds)
