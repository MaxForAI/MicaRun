"""Opt-in loopback test on an automatically assigned port, with a disposable key."""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import tempfile

from smoke import Bridge, ask, check_pid_gone

HOST = "127.0.0.1"
CHAT = "/v1/chat/completions"


def multipart(wav):
    args = {"model":b"whisper-base", "language":b"zh", "file":wav}
    body = bytearray()
    for name, value in args.items():
        body.extend(f'--local-check\r\nContent-Disposition: form-data; name="{name}"'.encode())
        if name == "file":
            body.extend(b'; filename="../../not-a-path.wav"\r\nContent-Type: audio/wav')
        body.extend(b"\r\n\r\n"+value+b"\r\n")
    return bytes(body)+b"--local-check--\r\n"


def check_closed(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        assert sock.connect_ex((HOST, port)) != 0, "API still listening"


def test(root, home, fixture=None):
    b = Bridge(root/"python/bin/python3.13", root, home)
    try:
        b.send("status")
        assert not b.wait(lambda e:e["event"]=="api")["enabled"]
        with socket.socket() as occupied:
            occupied.bind((HOST, 0))
            occupied.listen(1)
            b.send("api", enabled=True, port=occupied.getsockname()[1])
            assert "端口" in b.wait(lambda e:e["event"]=="error")["message"]
        b.send("api", enabled=True, port=0)
        evt = b.wait(lambda e:e["event"]=="api" and e["enabled"])
        port, key = evt["port"], evt.pop("key")

        def req(target="/v1/models", data=None, *, status=200, auth=True, headers=None, raw=False):
            client = HTTPConnection(HOST, port, timeout=80)
            h = {"Authorization":"Bearer "+key} if auth else {}
            if data is not None and not isinstance(data,bytes):
                h["Content-Type"]="application/json"
                data = json.dumps(data).encode()
            h.update(headers or {})
            client.request("POST" if data is not None else "GET", target, data, headers=h)
            res = client.getresponse()
            if raw:
                return res
            try:
                text = res.read()
                assert res.status == status, (target, res.status, text[:200])
                assert res.getheader("Cache-Control") == "no-store"
                return text if res.getheader("Content-Type") == "audio/wav" else json.loads(text)
            finally:
                client.close()

        req(auth=False, status=401)
        req(headers={"Origin":"http://localhost"}, status=403)
        req(headers={"Host":"external.invalid"}, status=403)
        req("/admin", status=404)
        req(CHAT, {"model":"missing","messages":[{"role":"user","content":"hello"}]}, status=404)
        req(CHAT, {"messages":[]}, status=400)
        req(CHAT, {"messages":[{"role":"user","content":"a"*60000}]},status=400)
        req("/v1/audio/transcriptions", {"path":"file:///nonexistent"}, status=415)
        req("/v1/audio/transcriptions", multipart(b"https://example.invalid"), status=415,
            headers={"Content-Type":"multipart/form-data; boundary=local-check"})
        req("/v1/audio/speech", {"input":"test", "response_format":"mp3"}, status=400)
        req("/v1/audio/speech", {"input":"test", "voice":"unknown"}, status=400)
        req("/v1/audio/speech", {"input":"test", "stream":True, "response_format":"wav"}, status=400)
        present = b.state()["installed"]
        # Apple Foundation Models, when ready, is provided by macOS in either edition.
        lightweight = [m for m in present if m != "apple-foundation"] == ["gemma3-270m-dwq"]
        selected = "gemma3-270m-dwq" if lightweight else (
            "qwen3-4b-instruct" if "qwen3-4b-instruct" in present else "qwen3-06-4bit")
        assert {r["id"] for r in req()["data"]} == {"auto",*present,"macos-speech","apple-vision","apple-vision-v2"}
        spec = req("/v1/openapi.json")
        assert "/v1/audio/speech" in spec["paths"] and "/v1/videos/generations" in spec["paths"]
        speech = spec["paths"]["/v1/audio/speech"]["post"]["responses"]["200"]
        assert set(speech["content"]) == {"audio/wav","audio/pcm"}
        assert "X-MicaRun-Sample-Rate" in speech["headers"]
        assert b.state()["workers"] == {}
        print("PASS off by default, loopback, auth, bad format, no file paths or admin routes", flush=True)
        b.send("rotateKey")
        evt = b.wait(lambda e:e["event"]=="api" and "key" in e)
        req(status=401)
        key = evt.pop("key")
        chat = {"model":"auto","temperature":0,"max_tokens":64,
                "messages":[{"role":"user","content":"你好！请用中文打个招呼。" if lightweight else "中国的首都是哪里？只回答城市名。"}]}
        out = req(CHAT,chat)
        assert ("你好" if lightweight else "北京") in out["choices"][0]["message"]["content"]
        assert out["usage"]["total_tokens"] > 0 and out["model"]==selected
        pid = b.state(warm=out["model"])["workers"]["chat"]
        ask(b,"desktop","Say hello in English." if lightweight else "What is 8 times 9?")
        desktop = b.done("desktop")
        assert ("hello" if lightweight else "72") in desktop["text"].lower() and not desktop["cold"]
        assert b.state()["workers"]["chat"] == pid
        res = req(CHAT,dict(chat,stream=True,stream_options={"include_usage":True}),raw=True)
        assert res.status==200 and "text/event-stream" in res.getheader("Content-Type")
        packets = [x[6:] for x in res.read().decode().splitlines() if x.startswith("data: ")]
        assert packets.pop()=="[DONE]"
        chunks = [json.loads(s) for s in packets]
        text = "".join(x["choices"][0]["delta"].get("content","") for x in chunks if x["choices"])
        assert text == out["choices"][0]["message"]["content"]
        assert chunks[-1]["usage"]==out["usage"] and chunks[-2]["choices"][0]["finish_reason"]=="stop"
        print("PASS key rotation, JSON, SSE, usage, UI and API shared the same worker", flush=True)
        wav = req("/v1/audio/speech", {"input":"你好，今天天气很好，我们一起去公园散步。","voice":"Tingting"})
        assert wav[:4] == b"RIFF" and wav[8:12]==b"WAVE"
        has_asr = "whisper-base" in present
        transcript = req("/v1/audio/transcriptions", multipart(wav), status=200 if has_asr else 404,
                         headers={"Content-Type":'multipart/form-data; boundary="local-check"'})
        if has_asr:
            assert "公园" in transcript["text"]
            print("PASS WAV synthesis, multipart upload and ASR", len(wav), transcript["text"], flush=True)
        else:
            assert "error" in transcript and b.state()["installed"] == present
            assert "asr" not in b.state()["workers"]
            print("PASS missing ASR returns 404 without downloads or new workers", flush=True)
        res = req("/v1/audio/speech", {"input":"你好，今天天气很好，我们一起去公园散步。",
                                      "response_format":"pcm"}, raw=True)
        assert res.status == 200 and res.chunked and res.getheader("Content-Type")=="audio/pcm"
        assert res.getheader("X-MicaRun-Model") == "macos-speech"
        assert res.getheader("X-MicaRun-Sample-Rate") == "24000"
        first = res.read1()
        rest = res.read()
        assert first and first[:4] != b"RIFF" and len(rest)>24000
        assert len(first+rest)%2 == 0 and any(first+rest)
        print("PASS native-rate PCM transfer", len(first), len(rest), flush=True)
        if fixture:
            b.send("importMLX",folder=str(fixture.resolve()))
            entry=b.wait(lambda e:e["event"]=="store" and "result" in e)
            assert entry["result"]=="installed"
            name=entry["name"]
            assert name in {m["id"] for m in req()["data"]}
            assert name in json.dumps(req("/v1/openapi.json"))
            b.submit("prepare","quantize",model=name,bits=8)
            b.done("prepare")
            for mode,bits in (("desktop",8),("source",16)):
                probe=dict(chat,model=name,precision=mode,max_tokens=32,
                           messages=[{"role":"user","content":"Say hello."}])
                response=req(CHAT,probe,raw=True)
                assert response.status==200 and response.getheader("X-MicaRun-Initial-Bits")==str(bits)
                body=json.loads(response.read())
                assert body["model"]==name and body["choices"][0]["message"]["content"]
                assert not list((home/"support/unfinished").glob("*/task.json"))
            b.send("removePrecision",model=name,bits=8)
            b.wait(lambda e:e["event"]=="precisionRemoved")
            b.send("removeModel",model=name)
            b.wait(lambda e:e["event"]=="store" and e.get("result")=="removed")
            assert name not in {m["id"] for m in req()["data"]}
            print("PASS imported MLX pack, OpenAPI discovery, desktop 8 bit and source 16 bit",flush=True)
        long = dict(chat, stream=True, max_tokens=1800,
                    messages=[{"role":"user","content":"Count from 1 to 1000 one number per line."}])
        res = req(CHAT,long,raw=True)
        assert res.status==200 and b"assistant" in res.readline()
        assert res.readline().strip()==b""
        assert res.readline().startswith(b"data:")
        streaming_pid = b.state(warm=selected)["workers"]["chat"]
        res.close()
        assert b.state(tasks=[],warm=selected)["workers"]["chat"] == streaming_pid
        ask(b, "after-close", "Hello", tokens=12, model=selected)
        assert not b.done("after-close")["cold"]
        print("PASS disconnected request cancelled and healthy worker reused", flush=True)
        b.send("pause")
        b.wait(lambda e:e["event"]=="released")
        check_pid_gone(streaming_pid)
        req(CHAT,chat,status=503)
        b.send("resume")
        b.state(paused=False)
        ask(b, "keep-desktop", "Count from 1 to 1000 on separate lines.", tokens=1900)
        b.wait(lambda e:e.get("id")=="keep-desktop" and e["event"]=="delta")
        pid = b.state()["workers"]["chat"]
        pending = HTTPConnection(HOST,port,timeout=12)
        pending.request("POST",CHAT,json.dumps(chat),
                        headers={"Authorization":"Bearer "+key, "Content-Type":"application/json"})
        b.wait(lambda e:e["event"]=="state" and len(e["tasks"])==2)
        b.send("api",enabled=False)
        b.wait(lambda e:e["event"]=="api" and not e["enabled"])
        check_closed(port)
        pending.close()
        state = b.wait(lambda e:e["event"]=="state" and len(e["tasks"])==1)
        assert state["workers"]["chat"] == pid and state["tasks"][0]["id"]=="keep-desktop"
        b.send("cancel",id="keep-desktop")
        b.wait(lambda e:e.get("id")=="keep-desktop" and e["event"]=="cancelled")
        assert b.state(tasks=[],warm=selected)["workers"]["chat"] == pid
        b.send("releaseIdle")
        b.state(workers={},tasks=[])
        check_pid_gone(pid)
        print("PASS API shutdown dropped its queue without interrupting desktop work", flush=True)
        b.send("api",enabled=True,port=port)
        evt = b.wait(lambda e:e["event"]=="api" and "key" in e)
        assert evt.pop("key")!=key
        req(status=401)
        print("PASS pause, close port, reopen with a fresh key", flush=True)
    finally:
        b.close()
    check_closed(port)
    assert not list(home.rglob("*.wav"))
    print("PASS EOF shut down the API and cleaned temporary files", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, default=Path("dist/MicaRun.app"))
    parser.add_argument("--floating", type=Path, help="Optional 16-bit MLX chat folder, copied to a disposable library")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun HTTP ") as tmp:
        test(args.app.resolve()/"Contents/Resources/engine", Path(tmp),args.floating)
