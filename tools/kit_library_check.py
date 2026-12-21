"""Real, temporary SDK library. No writes to the selected source or console data."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import tempfile

from kit_smoke import ROOT, Connection, attach, engine_cmd, prompt


@contextmanager
def runtime(engine, folder):
    child = subprocess.Popen(engine_cmd(engine, folder), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        client = Connection(child.stdout, child.stdin)
        _, hello = client.wait(None, "ready")
        assert "catalog" in hello["features"]
        yield client, hello
    finally:
        child.stdin.close()
        code = child.wait(timeout=20)
        child.stdout.close()
        assert code == 0


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def rows(client, key, **fields):
    return {row["id"]:row for row in client.call(key, "catalog", **fields)["catalog"]}


def offline(engine, folder, origin, report):
    with runtime(engine, folder) as (client, info):
        assert info["state"]["workers"] == 0
        available = rows(client, "list", directory=str(origin))
        assert available["whisper-base"]["reusable"] and available["qwen3-06-4bit"]["reusable"]
        assert not available["qwen3-4b-instruct"]["installed"]
        report["catalog"] = len(available)
        for kind in ("chat", "asr", "tts"):
            advice = client.call("before-"+kind, "recommend", kind=kind, language="zh")["recommendation"]
            assert not advice["measuredTps"]
            report[kind] = {k:advice[k] for k in ("ready", "suggested")}
        assert client.call("passive", "status")["state"]["workers"] == 0
        client.send("no", "install", model="whisper-base", method="download")
        assert client.wait("no", "failed")[1]["code"] == "forbidden"
        assert not (folder/"models/whisper-base").exists()
        sample = client.call("probe", "benchmark")["sample"]
        assert sample["tokens"] >= 12 and sample["tps"] > 0
        after = client.call("after", "recommend", language="en", purpose="writing")["recommendation"]
        assert after["measuredTps"] == sample["tps"]
        report.update(sample=sample)
        print("PASS catalog, no implicit HTTP/inference and explicit benchmark", report, flush=True)
        ticket = client.call("invite", "invite", name="guest", scopes=["chat"])["invitation"]
        sock, guest = attach(ticket)
        try:
            guest.wait(None, "ready")
            for op in ("catalog", "benchmark", "evaluate", "recommend", "install", "remove", "discard"):
                guest.send(op, op, approved=True, method="download", model="whisper-base")
                assert guest.wait(op, "failed")[1]["code"] == "forbidden"
            for model in ("whisper-base", "qwen3-06-4bit"):
                params = dict(approved=True, method="local", model=model, directory=str(origin/model))
                before = {f.name:digest(f) for f in (origin/model).iterdir() if f.is_file()}
                done = client.call(model, "install", **params)
                assert done["result"] == "installed" and client.packets(model, "stage")
                assert model in (m["id"] for m in done["models"])
                installed = folder/"models"/model
                for file in installed.iterdir():
                    if file.name == ".micarun":
                        continue
                    assert file.stat().st_ino != (origin/model/file.name).stat().st_ino
                    assert digest(file) == before[file.name]
                assert client.call("again-"+model, "install", **params)["result"] == "available"
                report[model] = len(before)
            inventory = guest.wait(None, "state", predicate=lambda p:any(
                m["id"] == "qwen3-06-4bit" for m in p.get("models", [])))[1]["models"]
            assert all(row["kind"] == "chat" for row in inventory)
            assert guest.call("reuse", "chat", args=prompt("Say good morning.", 32, "qwen3-06-4bit"))["text"]
            print("PASS guest inventory, APFS independent copies and real Qwen inference", flush=True)
        finally:
            sock.shutdown(socket.SHUT_RDWR)
            sock.close()
        assert client.call("asr-now", "recommend", kind="asr")["recommendation"]["ready"] == "whisper-base"
        name = "qwen3-06-4bit"
        assert client.call("chat-now", "recommend")["recommendation"]["ready"] == name
        client.send("rating", "evaluate", model=name, approved=True)
        assessment = client.wait("rating", timeout=120)[1]["assessment"]
        stages = [p["assessmentProgress"] for p in client.packets("rating", "stage")]
        assert stages[0]["phase"] == "verify" and stages[-1]["completed"] == 19
        assert set(assessment["languages"]) == {"zh", "en", "ja", "ko"}
        assert all(len(m["tested"]) == 5 for m in assessment["languages"].values())
        assert assessment["bits"] == 4
        report["assessment"] = assessment
        client.send("retry", "evaluate", model=name, approved=True)
        client.wait("retry", "stage")
        assert client.call("interrupt", "cancel", target="retry")["accepted"]
        client.wait("retry", "cancelled")
        print("PASS 20 language probes and cancelled retest", {k:v["score"] for k,v in
              assessment["languages"].items()}, flush=True)
    with runtime(engine, folder) as (client, ready):
        assert all(any(m["id"] == name for m in ready["models"]) for name in ("qwen3-06-4bit", "whisper-base"))
        assert client.call("probe-cache", "recommend")["recommendation"]["measuredTps"] == sample["tps"]
        for lang, evidence in assessment["languages"].items():
            advice = client.call("advice-"+lang, "recommend", language=lang)["recommendation"]
            if evidence["eligible"]:
                assert advice["ready"] == name and advice["readyBits"] == 4
                assert advice["evidence"] == evidence
            else:
                assert advice["ready"] != name and not advice["evidence"]
        assert client.call("passive-again", "status")["state"]["workers"] == 0
        print("PASS language evidence on restart without loading weights", flush=True)
        name = "whisper-base"
        assert client.call("drop", "remove", model=name, approved=True)["result"] == "removed"
        damaged = folder.parent/"damaged"
        subprocess.run(["/bin/cp", "-cR", origin/name, damaged], check=True)
        weight = max(damaged.iterdir(), key=lambda p:p.stat().st_size)
        with weight.open("r+b") as fp:
            data = fp.read(1)
            fp.seek(0)
            fp.write(bytes([data[0]^1]))
        client.send("tamper", "install", approved=True, method="local", model=name, directory=str(damaged))
        assert client.wait("tamper", "failed")[1]["code"] == "integrity"
        assert not (folder/"models"/name).exists() and (origin/name/weight.name).is_file()
        client.send("builtin", "remove", approved=True, model="gemma3-270m-dwq")
        client.wait("builtin", "failed")
        assert (folder/"models/qwen3-06-4bit").is_dir()
        report.update(restart=True, tamperedRejected=True)
        print("PASS restart, managed removal, damaged input rejected, starter intact", flush=True)


def network(engine, folder, report):
    name = "whisper-tiny"
    with runtime(engine, folder) as (c, _):
        c.send("net", "install", approved=True, method="download", model=name)
        frame = c.wait("net", "stage", timeout=240)[1]
        assert frame["progress"]["received"] > 0
        assert c.call("pause", "cancel", target="net")["accepted"]
        c.wait("net", "cancelled", timeout=30)
        assert not (folder/"models"/name).exists()
        saved = rows(c, "paused")[name]["partialBytes"]
        assert saved >= frame["progress"]["received"]
        print("PASS paused after", saved, "bytes, incomplete model unavailable", flush=True)
    with runtime(engine, folder) as (c, _):
        assert rows(c, "before")[name]["partialBytes"] == saved
        c.send("resume", "install", approved=True, method="download", model=name)
        assert c.wait("resume", "queued")[1]["progress"]["received"] == saved
        done = c.wait("resume", timeout=300)[1]
        assert done["result"] == "installed"
        row = rows(c, "done")[name]
        assert row["installed"] and row["managed"] and row["partialBytes"] == 0
        report["network"] = dict(model=name, received=saved, total=row["bytes"], restarted=True)
        print("PASS resumed across launch, verified real weight", report["network"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit/engine")
    p.add_argument("--existing-models", type=Path)
    p.add_argument("--network-test", action="store_true")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if not args.existing_models and not args.network_test:
        p.error("choose --existing-models PARENT or --network-test")
    report = {}
    with tempfile.TemporaryDirectory(prefix="Model kit ") as tmp:
        if args.existing_models:
            offline(args.engine.resolve(), Path(tmp)/"kit", args.existing_models.resolve(), report)
        if args.network_test:
            network(args.engine.resolve(), Path(tmp)/"network", report)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2)+"\n")
