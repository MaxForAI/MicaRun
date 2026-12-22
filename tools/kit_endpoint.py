"""Exercise one scheduler over the SDK, CLI, local HTTP and optional desktop owner."""
import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from kit_bench import launch
from kit_shared import command, close, reclaimed
from kit_smoke import ROOT, attach, prompt
from api_smoke import check_closed
from smoke import Bridge

RUNTIME = "/v1/runtime"
INVITE = RUNTIME+"/invitations"
CHAT = "/v1/chat/completions"


def http(endpoint, route, body=None, *, expected=200, timing=False):
    client = HTTPConnection("127.0.0.1", endpoint["port"], timeout=40)
    try:
        content = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization":"Bearer "+endpoint["key"], "Content-Type":"application/json"}
        client.request("GET" if content is None else "POST", route, content, headers)
        r = client.getresponse()
        data = r.read()
        assert r.status == expected and r.getheader("Cache-Control") == "no-store", (route, r.status)
        if timing:
            info = json.loads(r.getheader("X-MicaRun-Timing"))
            assert info["outcome"] == "done" and info["totalMs"] >= info["firstTextMs"]
            assert "queueMs" in info and "model" not in info and "text" not in info
        if r.getheader("Content-Type","").startswith("text/event-stream"):
            rows = [p[6:] for p in data.splitlines() if p.startswith(b"data: ")]
            assert rows[-1] == b"[DONE]"
            return "".join(json.loads(p)["choices"][0]["delta"].get("content","") for p in rows[:-1])
        return json.loads(data)
    finally:
        client.close()


def cli(exe, ep, args, *, file=None):
    flags = ["--connect",file] if file else ["--api-port",str(ep["port"])]
    env = os.environ.copy()
    if not file:
        env["MICARUN_API_KEY"] = ep["key"]
    out = subprocess.run([exe,*flags,*args], env=env, capture_output=True, text=True, timeout=40)
    assert ep["key"] not in out.stdout + out.stderr
    assert out.returncode == 0 and out.stdout.strip(), (args[0], out.stderr[:160])
    return out.stdout


def cross(ep, exe, *, file=None, text=False):
    initial = http(ep, RUNTIME)
    http(dict(ep,key="invalid"), RUNTIME, expected=401)
    models = http(ep, "/v1/models")
    doc = http(ep, "/v1/openapi.json")
    assert ep["key"] not in str(doc) and INVITE in doc["paths"] and RUNTIME in doc["paths"]
    if text:
        assert initial["scopes"] == ["chat"] and all(x["kind"] == "chat" for x in models["data"])
        assert not any(any(s in p for s in ("/audio/", "/videos/")) for p in doc["paths"])
        assert doc["paths"]["/v1/jobs"]["get"]["parameters"][0]["required"]
        http(ep, "/v1/jobs", expected=403)
        http(ep, "/v1/audio/voices", expected=404)
    body = {"messages":[{"role":"user","content":"你好。"}],"stream":True,"max_tokens":32,"temperature":0}
    assert http(ep, CHAT, body)
    assert http(ep, CHAT, dict(body,stream=False),timing=True)["choices"]
    running = http(ep, RUNTIME)
    assert running["workers"] == 1 and running["warm"] and running["cap"] == initial["cap"]
    assert running["warm"] in [m["id"] for m in models["data"]]
    output = cli(exe, ep, ["status"], file=file)
    assert f'{running["cap"]} bytes' in output and f'warm {running["warm"]}' in output and "1 workers" in output
    cli(exe, ep, ["ask","Say hello."], file=file)
    assert http(ep, RUNTIME)["workers"] == 1
    for scope in ["manage", "jobs", "observe"]:
        http(ep, INVITE, dict(name="denied",scopes=[scope]), expected=403)
    return dict({k:running[k] for k in ("profile", "warm", "bits", "cap", "workers")}, timingHeader=True)


def sdk(engine, exe, path, text):
    with launch(engine, path, cap=2400) as (owner, _, info):
        assert "localAPI" in info["features"]
        owner.call("warm","warm")
        ep = owner.call("start", "startAPI", port=0)["endpoint"]
        state = cross(ep, exe, text=text)
        assert state["cap"] == info["state"]["cap"]
        grant = http(ep, INVITE, dict(name="httpPeer", scopes=["chat"]))
        s, peer = attach(grant)
        try:
            hello = peer.wait(None, "ready")[1]
            assert hello["capabilities"] == ["chat"] and "clients" not in hello["state"]
            for op in ("release","stopAPI","clearCache","catalog","openJobs"):
                peer.send(op, op)
                peer.wait(op,"failed")
            peer.send("mine", "chat", args=prompt("Count from 1 to 500, one number per line.", 450))
            peer.wait("mine", "delta")
            assert not owner.call("otherCancel", "cancel", target="mine")["accepted"]
            assert peer.call("cancel","cancel",target="mine")["accepted"]
            peer.wait("mine","cancelled")
            reply = owner.call("own", "chat", args=prompt("你好。"))
            assert reply["text"]
            fresh = owner.call("rotate", "rotateAPI")["endpoint"]
            peer.wait(None, "EOF")
            http(ep, RUNTIME, expected=401)
            assert http(fresh, RUNTIME)["workers"] == 1
            assert not owner.call("release", "release")["state"]["workers"]
            assert http(fresh, RUNTIME)["workers"] == 0
            s2, p2 = attach(http(fresh, INVITE, dict(name="stopPeer", scopes=["chat"])))
            try:
                p2.wait(None, "ready")
                owner.call("stop", "stopAPI")
                p2.wait(None, "EOF")
            finally:
                close(s2)
            check_closed(ep["port"])
            state.update(isolated=True, keyRotated=True, released=True, closed=True, warmAfterCancel=not reply["cold"])
        finally:
            close(s)
    assert reclaimed(path)
    return state


def standalone(engine, exe, path, text):
    lease = path.parent/"lease.json"
    child = subprocess.Popen([exe,"--data",path,"--engine",engine,"serve","--connection",lease],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        hello = command(child)
        ep = json.loads(lease.read_bytes())
        assert ep["key"] not in hello and lease.stat().st_mode & 0o777 == 0o600
        state = cross(ep, exe, file=lease, text=text)
        assert "1 workers" in command(child,"status")
        assert "0 workers" in command(child,"release")
        assert not http(ep,RUNTIME)["workers"]
        child.stdin.write(b"stop\n")
        child.stdin.flush()
        assert child.wait(timeout=15) == 0
        check_closed(ep["port"])
        assert not lease.exists() and reclaimed(path)
        return dict(state, privateLease=True, released=True, closed=True)
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=12)
        child.stdin.close()
        child.stdout.close()


def desktop(engine, exe, home):
    home.mkdir()
    b = Bridge(engine/"python/bin/python3.13", engine, home)
    def usage(clear=False):
        b.send("clearCache" if clear else "cacheStatus")
        return b.wait(lambda e:e["event"]=="cacheUsage" and e["cleared"] == clear)
    text = "今天下雨。"*256+"请用一句话描述天气。"
    try:
        assert b.state()["ssdCache"] is False and not usage()["bytes"]
        b.send("api", enabled=True, port=0)
        ep = b.wait(lambda e:e["event"]=="api" and "key" in e)
        state = cross(ep, exe)
        snap = b.state(warm=state["warm"])
        assert len(snap["workers"]) == 1 and snap["cap"] == state["cap"]
        b.submit("turn", **prompt("Hello",16))
        assert not b.done("turn")["cold"]
        b.send("settings", ssdCache=True)
        b.state(ssdCache=True)
        b.submit("first", **prompt(text,16))
        saved = b.done("first")
        assert saved["diskSaved"] and saved["cacheSource"]=="none"
        assert usage()["count"]==1
        # An API guest cannot take the desktop's RAM/SSD snapshot.
        sock, guest = attach(http(ep, INVITE, dict(name="cachePeer",scopes=["chat"])))
        try:
            guest.wait(None,"ready")
            match = guest.call("different","chat",args=prompt(text,16))
            assert match["cacheSource"]=="none" and not match["diskSaved"]
        finally:
            close(sock)
        b.send("api", enabled=False)
        b.wait(lambda e:e["event"]=="api" and not e["enabled"])
        check_closed(ep["port"])
    finally:
        b.close()
    b = Bridge(engine/"python/bin/python3.13", engine, home)
    try:
        assert b.state()["ssdCache"] is True and usage()["count"]==1
        b.submit("restored", **prompt(text,16))
        restored = b.done("restored")
        assert restored["cold"] and restored["cacheSource"]=="ssd"
        assert saved["text"]==restored["text"]
        b.send("settings", ssdCache=False)
        b.state(ssdCache=False)
        assert usage(clear=True)["bytes"]==0
        b.submit("cleared", **prompt(text,16))
        assert b.done("cleared")["cacheSource"]=="none"
        assert usage()["bytes"]==0
        return dict(state, warmDesktop=True, closed=True, cacheIsolated=True, cacheCleared=True,
                    retainedSetting=True, prefixAfterRestart=restored["prefixTokens"])
    finally:
        b.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--engine",type=Path, default=ROOT/"dist/MicaRunKit/engine")
    p.add_argument("--cli", type=Path, default=ROOT/"SDK/.build/release/micactl")
    p.add_argument("--desktop",type=Path)
    p.add_argument("--output",type=Path)
    opts = p.parse_args()
    engine, exe = opts.engine.resolve(), opts.cli.resolve()
    text = json.loads((engine/"kit.json").read_text())["profile"] == "text"
    with tempfile.TemporaryDirectory(prefix="MicaRun-Endpoint-") as td:
        root = Path(td)
        result = dict(sdk=sdk(engine, exe, root/"sdk", text), cli=standalone(engine, exe, root/"cli", text))
        if opts.desktop:
            result["desktop"] = desktop(opts.desktop.resolve(), exe, root/"desktop")
    print("PASS",result)
    if opts.output:
        opts.output.write_text(json.dumps(result, indent=2)+"\n")
