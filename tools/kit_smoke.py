"""Exercise the exported engine on a Mac, including cancellation and a real MLX handoff."""
from pathlib import Path
import argparse
import base64
import json
import os
import queue
import socket
import subprocess
import tempfile
import threading
import time
import wave

ROOT = Path(__file__).resolve().parents[1]


class Connection:
    def __init__(self, reader, writer):
        self.writer = writer
        self.events = []
        self.inbox = queue.Queue()
        def read():
            try:
                for line in reader:
                    self.inbox.put((time.monotonic(), json.loads(line)))
            finally:
                self.inbox.put((time.monotonic(), {"event":"EOF"}))
        threading.Thread(target=read, daemon=True).start()

    def send(self, key, op, **fields):
        start = time.monotonic()
        self.writer.write(json.dumps(dict(id=key, op=op, **fields)).encode() + b"\n")
        self.writer.flush()
        return start

    def wait(self, key, kind="done", timeout=90, predicate=lambda x:True, after=0):
        until = time.monotonic() + timeout
        while True:
            for stamp, e in self.events:
                if stamp < after:
                    continue
                if e.get("id") == key and e["event"] == kind and predicate(e):
                    return stamp, e
                if e["event"] == "EOF" or (key == e.get("id") and e["event"] == "failed" and kind != "failed"):
                    raise AssertionError((key,kind,e))
            try:
                self.events.append(self.inbox.get(timeout=max(.001, until-time.monotonic())))
            except queue.Empty:
                raise AssertionError((key, kind, [(e["event"], e.get("label","")) for _,e in self.events[-6:]]))

    def call(self, key, op, **fields):
        self.send(key, op, **fields)
        return self.wait(key)[1]

    def packets(self, key, kind):
        return [e for _, e in self.events if e.get("id") == key and e["event"] == kind]


def engine_cmd(engine, data):
    return [engine/"python/bin/python3.13", "-I", "-B", "-u", engine/"embedded.py",
            "--data",data,"--name","interactive","--idle","30"]


def prompt(text, limit=48, model="auto"):
    return dict(model=model, messages=[dict(role="user", content=text)], temperature=0, maxTokens=limit)


def attach(invite):
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(5)
    sock.connect(invite["path"])
    sock.sendall(json.dumps(invite).encode()+b"\n")
    sock.settimeout(None)
    return sock, Connection(sock.makefile("rb"), sock.makefile("wb"))


def native_stream(c, original, pcm):
    """Confirm the warm native helper, contiguous samples, cancellation and recovery."""
    state = c.call("synthState", "status")["state"]
    assert state["workers"] > int(bool(state["warm"])), state
    tick = c.send("again", "tts", args=dict(text=original))
    first, _ = c.wait("again", "audio")
    c.wait("again")
    blocks = c.packets("again", "audio")
    rebuilt = bytearray()
    for b in blocks:
        assert b["offset"]*2 == len(rebuilt) and b["rate"] == 24000
        rebuilt.extend(base64.b64decode(b["pcm"], validate=True))
    assert len(blocks)>1 and rebuilt==pcm
    c.send("longSpeech", "tts", args=dict(text=(original+" ")*18))
    c.wait("longSpeech", "audio")
    cancel = c.send("cutVoice", "cancel", target="longSpeech")
    assert c.wait("cutVoice")[1]["accepted"]
    stopped, _ = c.wait("longSpeech", "cancelled")
    assert not c.packets("longSpeech", "done")
    c.send("cleanSpeech", "tts", args=dict(text="你好。"))
    _, part = c.wait("cleanSpeech", "audio")
    assert part["offset"] == 0 and part["rate"] == 24000
    c.wait("cleanSpeech")
    assert not any(t>stopped and e.get("id")=="longSpeech" for t,e in c.events)
    return dict(firstWarmMs=round((first-tick)*1000), cleanAfterCancel=True,
                cancelAckMs=round((stopped-cancel)*1000), packets=len(blocks), samePCM=True)


def handoff(owner, peer, key, request, ref, model, delay, during_decode, require_cache):
    """Same public request ID, different sessions. Capture tier changes on a mismatch."""
    submitted = peer.send(key, "chat", args=request, background=True)
    peer.wait(key, "stage", predicate=lambda e:e.get("label")=="生成中")
    if during_decode:
        peer.wait(key, "delta")
    time.sleep(delay)
    assert not owner.call("cannot-"+key, "cancel", target=key)["accepted"]
    sent = owner.send(key, "chat", args=prompt("用两个字打招呼。",16,model))
    first, _ = owner.wait(key, "delta")
    _, reply = owner.wait(key)
    resumed_at, bg = peer.wait(key)
    stages = peer.packets(key, "stage")
    events = [e for e in stages if e.get("deferred")]
    assert events and events[0]["keptWorker"] and not reply["cold"], (key, events, reply["cold"])
    row = dict(foregroundMs=round((first-sent)*1000), cursor=events[0]["cursor"],
               promptTokens=bg["promptTokens"], saved=events[0]["cachedTokens"],
               totalMs=round(1000*(resumed_at-submitted)), reused=bg["reusedTokens"],
               sameText=bg["text"] == ref["text"], resumed=bg["resumed"],
               delayMs=round(delay*1000),
               levels=[e["precisionLevel"] for e in stages if "precisionLevel" in e])
    assert bg["text"] == "".join(e["text"] for e in peer.packets(key,"delta")), ("stream",row)
    assert reply["text"] == "".join(e["text"] for e in owner.packets(key,"delta"))
    assert row["sameText"], ("reference",row)
    if during_decode:
        assert row["cursor"] > 0
    if require_cache and not row["reused"]:
        state = owner.call("check-"+key, "status")["state"]
        raise AssertionError((key, row, state["pressure"], state["available"]))
    return row


def smoke(engine, tmp, options):
    data = tmp/"data"
    data.mkdir()
    (data/".micarunkit").write_text("MicaRunKit-1\n")
    if options.pack:
        dst = data/"models"
        dst.mkdir()
        for src in options.pack:
            assert src.is_dir() and not src.is_symlink()
            subprocess.run(["/bin/cp", "-cR", str(src), str(dst / src.name)], check=True)
    init = time.monotonic()
    command = engine_cmd(engine, data)
    if options.cap_mib is not None:
        command += ["--cap-mib", str(options.cap_mib)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        c = Connection(process.stdout, process.stdin)
        try:
            stamp, ready = c.wait(None,"ready")
            assert ready["protocol"] == 1 and ready["state"]["workers"] == 0
            report = dict(version=ready["version"], startupMs=round(1000*(stamp-init)), samples=[])
            report["budgetBytes"] = ready["state"]["cap"]
            if options.cap_mib:
                assert 0 < report["budgetBytes"] <= options.cap_mib*1024**2
            print("PASS cold controller",report["startupMs"],[m["id"] for m in ready["models"]],flush=True)
            second = subprocess.run(engine_cmd(engine,data), capture_output=True, timeout=12, input=b"")
            assert second.returncode and json.loads(second.stdout)["event"] == "failed"
            for op in ("download", "pause", "settings", "api", "install"):
                c.send(op, op)
                c.wait(op, "failed")
            args = prompt("你好！用一句中文介绍自己。", model=options.model)
            plan = c.call("p", "plan", kind="chat", args=args)["plan"]
            assert plan["action"] == "run" and plan["bytes"] and plan["model"]
            report["plannedBytes"] = plan["bytes"]
            assert c.call("empty","status")["state"]["workers"] == 0
            c.send("wrong","chat",args=dict(args,model=plan["model"],precision=31))
            c.wait("wrong", "failed")
            assert c.call("empty2","status")["state"]["workers"] == 0
            print("PASS exclusive ownership, no admin operations and read-only forecast",plan, flush=True)
            for lang, text in [("zh","用中文说一句早上好。"), ("en","Say good morning in English.")]:
                for n in range(3):
                    key = lang + str(n)
                    start = c.send(key, "chat", args=prompt(text, model=options.model))
                    tick, _ = c.wait(key,"delta")
                    _, row = c.wait(key)
                    assert row["text"] == "".join(e["text"] for e in c.packets(key,"delta"))
                    report["samples"].append(dict(lang=lang,round=n+1,model=row["model"],bits=row["bits"],
                        firstMs=round((tick-start)*1000), cold=row["cold"], tokens=row["tokens"], tps=row["tps"]))
                    print("PASS",report["samples"][-1],repr(row["text"][:70]), flush=True)
            state = c.call("used","status")["state"]
            assert state["warm"] == plan["model"] and state["workers"] == 1
            report["footprint"] = state["footprint"]
            # The peer cannot read file paths, use a personal voice or cancel owner jobs.
            ticket = c.call("invite","invite",name="batch", scopes=["chat","tts"],ttl=300)["invitation"]
            sock, peer = attach(ticket)
            assert peer.wait(None,"ready")[1]["capabilities"] == ["chat","tts"]
            replay, rejected = attach(ticket)
            rejected.wait(None,"EOF",5)
            replay.close()
            for op in ("release","invite","asr","api","revoke"):
                peer.send(op,op)
                peer.wait(op,"failed")
            peer.send("voice","tts",args=dict(text="test",voice="apple:private"))
            peer.wait("voice","failed")
            # Greedy uninterrupted reference and resumed text must match exactly.
            request = prompt(("春天来了，树上长出了新叶子。" * options.repeat)
                             + "\n请用中文写一首关于春天的长诗，多写一些。",144,plan["model"])
            ref = peer.call("reference","chat",args=request)
            report["handoff"] = handoff(c, peer, "same", request, ref, plan["model"],
                                        options.delay, options.during_decode, options.require_cache)
            print("PASS isolated IDs and resumed output",report["handoff"],flush=True)
            if options.sweep:
                # Respect different device speeds. Vary intervention from the
                # first visible output to two thirds of the reference decode.
                stamps = [t for t,e in peer.events
                          if e.get("id")=="reference" and e["event"]=="delta"]
                assert len(stamps) > 8
                span = stamps[-1] - stamps[0]
                rows = []
                for i in range(24):
                    result = handoff(c, peer, f"trial{i}", request, ref, plan["model"],
                                     span*i/36, True, options.require_cache)
                    print("PASS handoff", i, result, flush=True)
                    rows.append(result)
                report["sweep"] = rows
                print("PASS repeated interruptions", len(rows), "cursors",
                      [r["cursor"] for r in rows], flush=True)
            peer.send("old","chat",args=request)
            peer.wait("old","started")
            assert c.call("revoke","revoke",name="batch")["accepted"]
            peer.wait(None,"EOF",5)
            sock.close()
            assert not Path(ticket["path"]).exists()
            c.send("old","chat",args=request)
            c.wait("old","delta")
            asked_stop = c.send("stop", "cancel", target="old")
            assert c.wait("stop")[1]["accepted"]
            ack, _ = c.wait("old","cancelled")
            assert not c.packets("old","done")
            fresh = c.send("new", "chat", args=prompt("你好。", 16, plan["model"]))
            visible, _ = c.wait("new", "delta")
            _, next_turn = c.wait("new")
            assert not any(t>ack and p.get("id")=="old" for t,p in c.events)
            assert next_turn["text"] == "".join(p["text"] for p in c.packets("new","delta"))
            report["interrupted"] = dict(ackMs=round((ack-asked_stop)*1000),
                                         nextMs=round((visible-fresh)*1000), cold=next_turn["cold"])
            print("PASS cancelled turn and next turn", report["interrupted"], flush=True)
            if options.require_warm_stop:
                assert not next_turn["cold"]
            original = "Good morning. Today is a wonderful day."
            start = c.send("speak","tts",args=dict(text=original))
            first, _ = c.wait("speak","audio")
            _, voice = c.wait("speak")
            assert "path" not in voice
            raw = bytearray()
            for event in c.packets("speak","audio"):
                assert event["offset"]*2 == len(raw) and event["rate"] == 24000
                raw.extend(base64.b64decode(event["pcm"],validate=True))
            assert len(raw)>4800
            report["speech"]=dict(firstMs=round((first-start)*1000),sampleRate=24000,seconds=len(raw)/48000)
            for stamp, event in c.events:
                if event.get("id")=="speak" and event["event"] in ("queued","started","stage","done"):
                    report["speech"].setdefault(event["event"]+"Ms", round((stamp-start)*1000))
            print("PASS cancellation, revocation, PCM", report["speech"], flush=True)
            if options.native:
                report["native"] = native_stream(c, original, raw)
                print("PASS native speech, interruption and reuse", report["native"], flush=True)
            if any(m["kind"]=="asr" for m in ready["models"]):
                file = tmp/"test.wav"
                with wave.open(str(file),"wb") as w:
                    w.setparams((1,2,24000,0,"NONE",""))
                    w.writeframes(raw)
                asr = c.call("asr","asr",args=dict(path=str(file),language="en"))
                report["asr"] = asr["text"]
                assert "morning" in asr["text"].lower() and "path" not in asr, asr
                print("PASS local ASR",asr["text"],flush=True)
            assert c.call("free","release")["state"]["workers"]==0
            warm=c.call("warm","warm",args={"model":plan["model"]})
            assert warm["cold"] and not c.packets("warm","delta")
            hot=c.call("hot","chat",args=args)
            assert not hot["cold"] and hot["model"]==plan["model"]
            print("PASS prewarm and immediate reuse",warm["elapsedMs"],hot["visibleMs"],flush=True)
            if options.idle:
                after=time.monotonic()
                tick, _ = c.wait(None,"state",45,lambda e:not e["state"]["workers"] and
                                 e["state"]["active"]==0,after=after)
                report["idleSeconds"]=round(tick-after,2)
                assert 29 <= tick-after < 38, report
                assert c.call("reload","chat",args=args)["cold"]
                print("PASS idle and reload",report["idleSeconds"],flush=True)
            assert c.call("free2","release")["state"]["workers"]==0
            assert not (data/"settings.json").exists()
            assert not any("春天" in f.read_text() for f in data.rglob("*.json") if "models" not in f.parts)
            return report
        finally:
            process.stdin.close()
            assert process.wait(timeout=15)==0


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,default=ROOT/"dist/MicaRunKit/engine")
    p.add_argument("--pack",action="append",type=Path)
    p.add_argument("--model",default="auto")
    p.add_argument("--idle", action="store_true")
    p.add_argument("--native", action="store_true", help="Require the native macOS PCM stream")
    p.add_argument("--require-cache", action="store_true")
    p.add_argument("--sweep", action="store_true", help="Check 24 more interruptions across a long response")
    p.add_argument("--require-warm-stop", action="store_true")
    p.add_argument("--cap-mib", type=int, help="Apply a smaller per-host scheduling budget")
    p.add_argument("--during-decode", action="store_true", help="Intervene after a visible token")
    p.add_argument("--repeat",type=int,default=140)
    p.add_argument("--delay",type=float,default=.09)
    p.add_argument("--output",type=Path)
    opts=p.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRunKit check ") as home:
        result = smoke(opts.engine.resolve(),Path(home),opts)
        if opts.output:
            opts.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
