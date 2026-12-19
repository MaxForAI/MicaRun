"""Verify progressive speech under pressure, cancellation and real HTTP reads."""
import argparse
import base64
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import time
import wave

from routing_smoke import CN, ROOT, Client, FISH, VOX, WHISPER, check_words, mount
from smoke import Bridge, check_pid_gone
from speech_latency import normal


KOKORO, QWEN_TTS = "kokoro-82m", "qwen3-tts-06-4bit"
RATES = {VOX:48000, FISH:44100, QWEN_TTS:24000, KOKORO:24000}


def elapsed(start):
    return round((time.monotonic()-start)*1000)


@contextmanager
def http(client, model, text, *, by_flag=False, lightweight=False):
    conn = HTTPConnection("127.0.0.1",client.port,timeout=600)
    params = dict(model=model,input=text,instructions="自然、清晰的普通话" if model in (VOX,FISH) else "")
    if lightweight:
        params["lightweight"] = True
    params.update({"stream":True} if by_flag else {"response_format":"pcm"})
    try:
        conn.request("POST","/v1/audio/speech",json.dumps(params).encode(),headers={
            "Authorization":"Bearer "+client.key,"Content-Type":"application/json"})
        res = conn.getresponse()
        assert res.status == 200, (res.status,res.read(400))
        with res:
            assert res.getheader("X-MicaRun-Model")==model
            assert res.getheader("Content-Type")=="audio/pcm" and res.chunked
            assert res.getheader("X-MicaRun-Sample-Rate")==str(RATES[model])
            yield res
    finally:
        conn.close()


def probe(root, home, pack, lightweight=False):
    model = pack.name
    assert model in RATES
    assert not lightweight or model in (VOX,FISH)
    mount(home,[pack])
    b = Bridge(root/"python/bin/python3.13",root,home)
    result = dict(model=model,lightweight=lightweight)
    request = dict(model=model,text=CN,instructions="自然、清晰的普通话" if model in (VOX,FISH) else "",stream=True,lightweight=lightweight)
    required = {FISH:9884, VOX:5034, QWEN_TTS:3484, KOKORO:1204}[model]*1024**2

    def after_request():
        # A pressure notification can reclaim an idle worker immediately,
        # even before we have read the last packet.
        b.send("status")
        return b.wait(lambda e:e["event"]=="state" and not e["tasks"])

    def active_pid():
        b.send("status")
        current = b.wait(lambda e:e["event"]=="state" and e["workers"].get("tts")
                         and any(t["kind"]=="tts" and t["running"] for t in e["tasks"]))
        return current["workers"]["tts"]

    try:
        normal(b,required,900)
        b.send("settings",idle=30)
        b.state(idle=30)
        b.submit("pressure","tts",**request)
        first = b.wait(lambda e:e["event"]=="audio" and e["id"]=="pressure",timeout=600)
        pid = next(e["workers"]["tts"] for e in reversed(b.events) if "tts" in e.get("workers",{}))
        start = time.monotonic()
        b.send("pressure",level="critical")
        deferred = b.wait(lambda e:e.get("id")=="pressure" and e.get("deferred"))
        assert deferred["cursor"]==0
        b.state(pressure="critical",workers={})
        check_pid_gone(pid)
        result.update(yieldMs=elapsed(start),firstSamples=len(base64.b64decode(first["pcm"]))//2)
        # Interrupt the reload before it can extend the audio prefix. A
        # second admission must now wait for continuous memory headroom.
        b.send("pressure",level="normal")
        b.wait(lambda e:e.get("id")=="pressure" and e.get("resumed")==1)
        second = active_pid()
        b.send("pressure",level="critical")
        b.wait(lambda e:e.get("id")=="pressure" and e.get("deferred"))
        held = b.state(pressure="critical",workers={})
        check_pid_gone(second)
        assert held["tasks"][0]["audioSeconds"] > 0
        stable = time.monotonic()
        b.send("pressure",level="normal")
        b.wait(lambda e:e["event"]=="state" and not e["workers"] and
               any(t["stage"]=="等待内存稳定" for t in e["tasks"]))
        b.wait(lambda e:e.get("id")=="pressure" and e.get("resumed")==2)
        result["stableWaitMs"] = elapsed(stable)
        assert result["stableWaitMs"] >= 1950
        done = b.wait(lambda e:e.get("id")=="pressure" and e["event"]=="done",timeout=600)
        assert done["resumed"]==2 and done["timing"]["lightweight"] == lightweight
        result["queueMs"] = done["timing"]["queueMs"]
        assert result["queueMs"] >= 1950 and done["timing"]["preparationMs"] > 0
        with wave.open(done["path"],"rb") as f:
            original = f.readframes(f.getnframes())
        frames = bytearray()
        for event in b.events:
            if event.get("id")=="pressure" and event["event"]=="audio":
                assert event["offset"]==len(frames)//2 and event["rate"]==done["sampleRate"]
                frames.extend(base64.b64decode(event["pcm"],validate=True))
        assert frames==original and not list(home.rglob("*.pcm"))
        result.update(resumeMatchesWav=True,pcmSHA256=hashlib.sha256(frames).hexdigest())
        print("PASS mid-sentence process exit, replay and byte-identical stream",result,flush=True)

        cached = after_request()
        if not cached["warmVoice"]:
            assert cached["pressure"]!="normal" or (cached.get("receipt") or {}).get("cause")=="pressure"
            normal(b,required,900)
        client = Client(b)
        started = time.monotonic()
        raw = bytearray()
        with http(client, model, CN, lightweight=lightweight) as res:
            first = res.read1()
            firstms = elapsed(started)
            assert first and len(first)<len(original)
            raw.extend(first)
            pid = active_pid()
            result["httpReusedWorker"] = pid==cached["workers"].get("tts")
            while packet:=res.read1():
                raw.extend(packet)
        wall = elapsed(started)
        assert raw==original and firstms < wall
        result.update(httpFirstMs=firstms,httpDoneMs=wall,httpMatchesWav=True)
        print("PASS HTTP PCM before synthesis finished",firstms,"of",wall,"ms",flush=True)
        if not after_request()["warmVoice"]:
            normal(b,required,900)
        with http(client,model,CN*3,by_flag=True,lightweight=lightweight) as res:
            assert res.read1()
            pid = active_pid()
        start = time.monotonic()
        b.state(workers={},tasks=[])
        check_pid_gone(pid)
        assert not list(home.rglob("api-*.wav")) and not list(home.rglob("*.pcm"))
        result.update(disconnectMs=elapsed(start))
        print("PASS HTTP reader disconnect cancelled and released worker",result["disconnectMs"],"ms",flush=True)

        normal(b,required,900)
        b.submit("idle","tts",**request)
        last = b.wait(lambda e:e.get("id")=="idle" and e["event"]=="done",timeout=600)
        start = time.monotonic()
        assert last["timing"]["verifiedCache"] and not last["timing"]["warm"]
        warm = after_request()
        assert warm["warmVoice"]==model, ("Worker released before idle test",warm["pressure"])
        pid = warm["workers"]["tts"]
        assert warm["voiceIdle"] == 30
        state = b.state(workers={},tasks=[])
        check_pid_gone(pid)
        waited = elapsed(start)
        assert state["receipt"]["cause"]=="idle" and 28500<=waited<35000, waited
        result.update(idleMs=waited,residentBytes=warm["footprints"]["tts"])
        b.submit("asr","asr",model=WHISPER,path=done["path"],language="zh")
        result["transcript"] = b.done("asr")["text"]
        check_words(result["transcript"],"zh")
        print("PASS idle release and offline transcript",waited,result["transcript"],flush=True)
        return result
    finally:
        b.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--pack",type=Path,required=True)
    p.add_argument("--app",type=Path,default=ROOT/"dist/full/MicaRun.app")
    p.add_argument("--output",type=Path)
    p.add_argument("--lightweight",action="store_true")
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun PCM ") as tmp:
        data=probe(args.app.resolve()/"Contents/Resources/engine",Path(tmp),args.pack.resolve(),args.lightweight)
    if args.output:
        args.output.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
