"""Reopen the exact same shared library while a Swift or Python peer is computing."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

from kit_shared import close, command, reclaimed
from kit_smoke import ROOT, Connection, attach, engine_cmd, prompt


def start(engine, data, key=None, *, name="first", cap=2150):
    args = engine_cmd(engine, data)
    args[args.index("--name")+1] = name
    args += ["--shared", "--cap-mib", str(cap)]
    if key:
        args.append("--owner-key")
    child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    if key:
        child.stdin.write(key.encode() + b"\n")
        child.stdin.flush()
    return child, Connection(child.stdout, child.stdin)


def finish(child):
    child.stdin.close()
    code = child.wait(timeout=12)
    child.stdout.close()
    return code


def check(engine, data, protected):
    key = secrets.token_hex(32) if protected else None
    if protected:
        child, original = start(engine, data, key)
        original.wait(None, "ready")
        invitation = original.call("grant", "invite", name="second", scopes=["chat", "observe"], ttl=90)["invitation"]
    else:
        child = subprocess.Popen([ROOT/".build/kit-lease-check", engine, data, "shared"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        assert command(child) == "ready"
        invitation = json.loads(command(child, "grant second chat,observe 90"))
    marker = data / ".micarun-rejoin"
    sock, other = attach(invitation)
    try:
        other.wait(None, "ready")
        assert not marker.exists()
        other.call("first", "chat", args=prompt("你好。"))
        if protected:
            child.stdin.close()  # shared engine remains alive while clients are using it
        else:
            child.stdin.write(b"close\n")
            assert finish(child) == 0
        for i in range(3):
            deadline = time.monotonic()+4
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            assert marker.stat().st_mode & 0o777 == 0o600 and not Path(invitation["path"]).exists()
            if key:
                assert key not in marker.read_text()
            if i == 0:
                for options in [dict(name="second"), dict(cap=3072), dict(key=secrets.token_hex(32))]:
                    invalid, c = start(engine, data, **options)
                    assert c.wait(None, "failed")[1]["code"] == "forbidden"
                    assert finish(invalid) != 0
            other.send(f"work{i}", "chat", args=prompt("List the prime numbers less than 200.", 160))
            other.wait(f"work{i}", "delta")
            launched, caller = start(engine, data, key)
            try:
                hello = caller.wait(None, "ready")[1]
                assert hello["rejoined"] and not marker.exists()
                assert ("manage" in hello["capabilities"]) == protected
                assert hello["state"]["workers"] == 1
                assert not caller.call("wrong", "cancel", target=f"work{i}")["accepted"]
                assert other.wait(f"work{i}")[1]["cold"] is False
                response = caller.call("chat", "chat", args=prompt("你好。"))
                assert response["text"] and not response["cold"]
                caller.send("grant", "invite", name="third", scopes=["chat"], ttl=10)
                caller.wait("grant", "done" if protected else "failed")
                if i == 2:
                    close(sock)
                    assert not reclaimed(data, .1)
                    assert caller.call("more", "status")["state"]["workers"] == 1
            finally:
                assert finish(launched) == 0
        assert reclaimed(data) and not marker.exists()
        if protected:
            assert finish(child) == 0
        return dict(protected=protected, cycles=3, warmReplies=6, workers=1, reclaimed=True,
                    incompatibleRejected=3, managementRestored=protected)
    finally:
        close(sock)
        if child.poll() is None:
            finish(child)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, default=ROOT/"dist/MicaRunKit/engine")
    parser.add_argument("--output", type=Path)
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Rejoin-") as td:
        results = [check(opts.engine.resolve(), Path(td)/str(p), p) for p in (False, True)]
    print("PASS", results)
    if opts.output:
        opts.output.write_text(json.dumps(results, indent=2) + "\n")
