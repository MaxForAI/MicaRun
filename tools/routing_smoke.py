"""End-to-end model switching over authenticated HTTP with optional local test packs."""
from array import array
import argparse
import hashlib
from http.client import HTTPConnection
import io
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import time
import wave

from smoke import Bridge, check_pid_gone
from video_smoke import generate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))
from micarun.routing import FASTMETAL, FASTWAN, FISH, SYSTEM, VISION, VISION_V2, VOX, WHISPER

CN = "你好，今天天气很好，我们一起去公园散步。"
EN = "Today is a beautiful day. Let's take a walk in the park."
PROMPT = "A red sailboat drifts across a quiet lake in the warm morning light. A wide, steady shot."


def mount(home, packs):
    for folder in packs:
        dest = home / "support" / "models" / folder.name
        dest.mkdir(parents=True)
        for file in folder.iterdir():
            if file.is_file() and not file.is_symlink() and not file.name.startswith("."):
                os.link(file, dest / file.name)


def form(**fields):
    boundary = secrets.token_hex(15)
    data = bytearray()
    for name, value in fields.items():
        data.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'.encode())
        if isinstance(value,bytes):
            data.extend(b'; filename="../../ignored"\r\nContent-Type: application/octet-stream')
        else:
            value = str(value).encode()
        data.extend(b"\r\n\r\n" + value + b"\r\n")
    data.extend(f'--{boundary}--\r\n'.encode())
    return bytes(data),"multipart/form-data; boundary="+boundary


def pcm(wav):
    with wave.open(io.BytesIO(wav),"rb") as f:
        n, rate = f.getnframes(),f.getframerate()
        assert f.getnchannels()==1 and f.getsampwidth()==2 and .5*rate<n<60*rate
        signal = array("h", f.readframes(n))
        assert len(signal)==n
        rms = math.sqrt(sum(s*s for s in signal)/n)
        assert 30 < rms < 26000
    return dict(sampleRate=rate, duration=round(n/rate,3), rms=round(rms,1),
                sha256=hashlib.sha256(wav).hexdigest())


def check_words(transcript, language):
    # WAV headers and nonzero signal alone will also pass for spoken style prompts.
    text = transcript.lower()
    expected = ("天气", "公园", "散步") if language == "zh" else ("beautiful", "walk", "park")
    assert "style instruction" not in text and all(word in text for word in expected), transcript


class Client:
    def __init__(self,b):
        self.b=b
        b.send("api",enabled=True,port=0)
        e=b.wait(lambda e:e["event"]=="api" and e["enabled"] and "key" in e)
        self.port,self.key=e["port"],e.pop("key")

    def request(self,path,body=None,*,expected=None,status=200,timing=None):
        conn=HTTPConnection("127.0.0.1",self.port,timeout=720)
        headers={"Authorization":"Bearer "+self.key}
        if isinstance(body,tuple):
            body,headers["Content-Type"]=body
        elif body is not None:
            body=json.dumps(body,ensure_ascii=False).encode()
            headers["Content-Type"]="application/json"
        try:
            conn.request("GET" if body is None else "POST", "/v1/"+path,body,headers)
            res=conn.getresponse()
            data=res.read()
            assert res.status==status,(path,res.status,data[:380].decode("utf-8","replace"))
            if expected:
                assert res.getheader("X-MicaRun-Model")==expected,(path,res.getheader("X-MicaRun-Model"),expected)
                queue=res.getheader("Server-Timing","")
                prefix="queue;dur="
                assert queue.startswith(prefix) and queue[len(prefix):].isdigit(),(path,queue)
                if timing is not None:
                    timing["queueMs"]=int(queue[len(prefix):])
            mime=res.getheader("Content-Type")
            if status==200 and path in ("audio/speech","videos/generations"):
                assert mime==("audio/wav" if path=="audio/speech" else "video/mp4")
                return data
            assert mime.startswith("application/json")
            return json.loads(data)
        finally:
            conn.close()

    def snapshot(self):
        # A status command returns state, store and finally API. Drain the whole
        # response so the next check cannot observe the previous command's tail.
        start=len(self.b.events)
        self.b.send("status")
        self.b.wait(lambda e:e["event"]=="api" and e["enabled"])
        return next(e for e in reversed(self.b.events[start:]) if e["event"]=="state")

    def defaults(self,**fields):
        self.b.send("settings", routes={"api:"+k:v for k,v in fields.items()})
        routes=self.snapshot()["routes"]
        assert all(routes.get("api:"+k)==v for k,v in fields.items())
        current=self.request("models")["defaults"]
        assert all(current[k]==v for k,v in fields.items())

    def wait_memory(self,model,timeout):
        """Optional benchmark preflight. Does not change the scheduler or retry failures."""
        if not timeout or model not in (VOX,FISH):
            return 0
        from micarun.catalog import read_catalog
        required=(read_catalog(ROOT/"resources/catalog.json")[model]["estimateMiB"]+384)*1024**2
        start=time.monotonic()
        while True:
            state=self.snapshot()
            elapsed=time.monotonic()-start
            if state["pressure"]=="normal" and (state["available"] or 0)>=required:
                return round(elapsed,3)
            assert elapsed<timeout,(model,state["pressure"],state["available"])
            if elapsed<2:
                print("Waiting before measurement",model,state["pressure"],state["available"],flush=True)
            time.sleep(2)

    def check_release(self,start,kind):
        self.snapshot()
        samples=[e for e in self.b.events[start:] if e["event"]=="state"]
        assert samples and kind not in samples[-1]["workers"],kind
        for pid in {e["workers"][kind] for e in samples if kind in e["workers"]}:
            check_pid_gone(pid)
        return max((e["footprints"].get(kind) or 0 for e in samples),default=0)


def install(client, folder):
    """Exercise the same local import that the native picker submits."""
    name = folder.name
    b = client.b
    before = {item["id"] for item in client.request("models")["data"]}
    assert name not in before
    b.send("importModel", model=name, folder=str(folder.resolve()))
    event = b.wait(lambda e:e.get("name")==name and "result" in e, timeout=300)
    assert event["result"]=="installed" and event["items"][name]=="managed",event
    after = {item["id"] for item in client.request("models")["data"]}
    assert after == before | {name}
    print("PASS verified local import and live discovery",name,flush=True)


def remove(client, folder):
    name = folder.name
    client.b.send("removeModel",model=name)
    event = client.b.wait(lambda e:e.get("name")==name and "result" in e)
    assert event["result"]=="removed" and folder.is_dir()
    models = client.request("models")
    assert name not in {item["id"] for item in models["data"]}
    assert name not in json.dumps(client.request("openapi.json"))
    if name == models["defaults"]["tts"]:
        client.request("audio/speech",dict(input=CN),status=404)
    if name == models["defaults"]["asr"]:
        client.request("audio/transcriptions",form(file=b"RIFF0000WAVE"),status=404)
    if name == models["defaults"]["generate"]:
        client.request("videos/generations",dict(prompt=PROMPT),status=404)
    print("PASS removed managed copy, updated schema, original preserved",name,flush=True)


def check(client,fixture,dest,parts,wait_memory=0):
    c=client
    rows=c.request("models")["data"]
    catalog={m["id"]:m["kind"] for m in rows}
    spec=c.request("openapi.json")
    props=spec["paths"]["/v1/audio/speech"]["post"]["requestBody"]["content"]
    assert set(props["application/json"]["schema"]["properties"]["model"]["enum"])=={
        k for k,v in catalog.items() if v=="tts"}
    assert c.key not in json.dumps(spec)
    c.request("audio/speech",{"model":WHISPER,"input":CN},status=404)
    c.request("audio/transcriptions",form(file=b"RIFF0000WAVE",model=SYSTEM),status=404)
    c.request("videos/generations",{"model":WHISPER,"prompt":PROMPT},status=404)
    c.request("videos/analysis",form(file=b"0000ftyp",model=SYSTEM),status=404)
    c.request("videos/analysis",form(file=b"0000ftyp",path="/tmp/example.mov"),status=400)
    results={"models":catalog}
    if "chat" in parts:
        results["chat"]={}
        c.b.send("settings",idle=0)
        selected = [k for k,v in catalog.items() if v=="chat" and k!="auto"]
        for model in selected:
            c.defaults(chat=model)
            params=dict(messages=[dict(role="user",content="请只回答中国的首都。")],
                        max_tokens=32,temperature=0)
            data=c.request("chat/completions",params,expected=model)
            assert data["model"]==model and data["choices"][0]["message"]["content"]
            results["chat"][model]=data["choices"][0]["message"]["content"]
            print("PASS chat default",model,results["chat"][model],flush=True)
        if len(selected)>1:
            c.request("chat/completions",dict(params,model=selected[0]),expected=selected[0])
            assert c.request("models")["defaults"]["chat"]==selected[-1]
            print("PASS chat override retained default",flush=True)
        if c.snapshot()["workers"]:
            c.b.wait(lambda e:e["event"]=="state" and not e["workers"] and not e["tasks"])
    available_asr=[k for k,v in catalog.items() if v=="asr"]
    if "video" in parts:
        clip=(fixture/"演示 01.mov").read_bytes()
        results["video"]=[]
        caption="whisper-small" if "whisper-small" in catalog else next(iter(available_asr),WHISPER)
        alternate=WHISPER if WHISPER in catalog else caption
        c.defaults(video=VISION_V2, videoAsr=caption)
        for model in (VISION_V2,VISION):
            params={} if model==VISION_V2 else dict(model=model,audio_model=alternate)
            if not available_asr:
                params.pop("audio_model",None)
                params["audio"]="false"
            response=c.request("videos/analysis",form(file=clip,step=2,**params), expected=model)
            assert response["model"]==model and len(response["frames"])==3
            assert "本地智能" in response["frames"][0]["text"],response["frames"][0]["text"]
            if not available_asr:
                assert response["audio"]=="skipped" and "text" not in response
                results["video"].append(dict(model=model,frames=len(response["frames"])))
                print("PASS visual analysis without speech weights",model,flush=True)
                continue
            assert response["audio_model"]==(caption if not params else alternate)
            assert "公园" in response["text"],response["text"]
            assert not any(s in str(response) for s in ("thumbnail",str(fixture),"path"))
            item=dict(model=model,asr=response["audio_model"],frames=len(response["frames"]),
                      transcript=response["text"])
            results["video"].append(item)
            print("PASS video analysis",item,flush=True)
        silent=c.request("videos/analysis",form(file=clip,audio="false"),expected=VISION_V2)
        assert silent["audio"]=="skipped" and "text" not in silent
    if "asr" in parts:
        results["asr"]={}
        wav=c.request("audio/speech",{"model":SYSTEM,"input":CN},expected=SYSTEM)
        en=c.request("audio/speech",{"model":SYSTEM,"input":EN},expected=SYSTEM)
        if not available_asr:
            assert spec["paths"]["/v1/audio/transcriptions"]["post"]["x-micarun-ready"] is False
            c.request("audio/transcriptions",form(file=wav,language="zh"),status=404)
            print("PASS unavailable transcription advertised, missing model stays uninstalled",flush=True)
        for model in available_asr:
            since=len(c.b.events)
            c.defaults(asr=model)
            trans=c.request("audio/transcriptions",form(file=wav,language="zh"),expected=model)
            assert trans["model"]==model and trans["text"]
            results["asr"][model]=dict(transcript=trans["text"],sampledBytes=c.check_release(since,"asr"))
            c.defaults(asr=WHISPER)
            explicit=c.request("audio/transcriptions",form(file=en,model=model,language="en"),expected=model)
            assert explicit["model"]==model and explicit["text"]
            assert c.request("models")["defaults"]["asr"]==WHISPER
            results["asr"][model]["english"]=explicit["text"]
            print("PASS ASR",model,trans["text"],explicit["text"],flush=True)
        if available_asr:
            c.defaults(asr=available_asr[-1])
    if "tts" in parts:
        results["tts"]={}
        speech=[k for k,v in catalog.items() if v=="tts"]
        for model in speech:
            c.defaults(tts=model)
            for language,text in (("zh",CN),("en",EN)):
                timing=dict(preflightSeconds=c.wait_memory(model,wait_memory))
                since=len(c.b.events)
                args={} if language=="zh" else {"model":model}
                if model in (VOX,FISH):
                    args["instructions"]="自然、清晰的普通话" if language=="zh" else "A calm, clear English voice."
                start=time.monotonic()
                wav=c.request("audio/speech",dict(input=text,**args),expected=model,timing=timing)
                elapsed=round(time.monotonic()-start,3)
                samples=pcm(wav)
                samples.update(elapsed=elapsed,sampledBytes=c.check_release(since,"tts"),**timing)
                assert 0<=samples["queueMs"]<=elapsed*1000+1
                assert samples["sampleRate"]=={SYSTEM:24000, VOX:48000, FISH:44100}[model]
                if dest:
                    (dest/(model+"-"+language+".wav")).write_bytes(wav)
                if WHISPER in available_asr:
                    info=c.request("audio/transcriptions",form(file=wav,language=language,model=WHISPER),expected=WHISPER)
                    check_words(info["text"],language)
                    samples.update(transcript=info["text"])
                results["tts"][model+"-"+language]=samples
                print("PASS speech",model,language,samples,flush=True)
        if len(speech)>1:
            # An explicit request still wins over a different local API default.
            wav=c.request("audio/speech",{"model":SYSTEM,"input":CN},expected=SYSTEM)
            assert pcm(wav)["sampleRate"]==24000
        assert len({x["sha256"] for x in results["tts"].values()})==len(speech)*2
    if "generate" in parts:
        results["generate"]={}
        for model in (FASTMETAL,FASTWAN):
            if model not in catalog:
                continue
            explicit=bool(results["generate"])
            if not explicit:
                c.defaults(generate=model)
            args=dict(prompt=PROMPT,seed=45,profile="quick")
            if explicit:
                args["model"]=model
            since=len(c.b.events)
            start=time.monotonic()
            data=c.request("videos/generations",args,expected=model)
            assert data[4:8]==b"ftyp" and len(data)>8192
            info=dict(bytes=len(data),elapsed=round(time.monotonic()-start,3),
                      sampledBytes=c.check_release(since,"generate"))
            file=(dest or fixture)/(model+".mp4")
            file.write_bytes(data)
            if shutil.which("ffmpeg") and shutil.which("ffprobe"):
                from check_movie import check
                info["decoded"]=check(file,320,176,17)
            if explicit:
                assert c.request("models")["defaults"]["generate"]!=model
                c.defaults(generate=model)
            results["generate"][model]=info
            print("PASS generation",model,info,flush=True)
    return results


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--app",type=Path,default=ROOT/"dist/full/MicaRun.app")
    parser.add_argument("--pack",type=Path,action="append",default=[])
    parser.add_argument("--output",type=Path)
    parser.add_argument("--speech-rounds",type=int,default=1,choices=range(1,11),
                        help="Repeat the full bilingual TTS switch sequence, including release checks")
    parser.add_argument("--wait-memory",type=int,default=0,
                        help="Seconds to wait for normal memory pressure before each MLX speech measurement")
    kinds=["chat","tts","asr","video","generate"]
    parser.add_argument("--parts",nargs="+",default=kinds,choices=kinds)
    args=parser.parse_args()
    engine=args.app.resolve()/"Contents/Resources/engine"
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="MicaRun routes ") as tmp:
        home=Path(tmp)
        if "video" in args.parts:
            generate(home)
        b=Bridge(engine/"python/bin/python3.13",engine,home)
        try:
            c=Client(b)
            for folder in args.pack:
                install(c,folder)
            assert all(folder.name in {m["id"] for m in c.request("models")["data"]} for folder in args.pack)
            result=check(c,home,args.output,args.parts,args.wait_memory)
            if "tts" in args.parts and args.speech_rounds>1:
                result["speechTrials"]=[result.pop("tts")]
                for _ in range(1,args.speech_rounds):
                    result["speechTrials"].append(check(c,home,None,["tts"],args.wait_memory)["tts"])
                print("PASS repeated bilingual speech switches",args.speech_rounds,flush=True)
            defaults=c.request("models")["defaults"]
            state=c.snapshot()
            assert not state["tasks"] and not state["workers"]
        finally:
            b.close()
        b=Bridge(engine/"python/bin/python3.13",engine,home)
        try:
            c=Client(b)
            assert c.request("models")["defaults"]==defaults
            print("PASS settings restored in new process",defaults,flush=True)
            for folder in args.pack:
                remove(c,folder)
        finally:
            b.close()
        if args.output:
            (args.output/"results.json").write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")


if __name__=="__main__":
    main()
