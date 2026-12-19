"""Test the packaged voice library and loopback API without user files or playback."""
from http.client import HTTPConnection
from pathlib import Path
import argparse
import io
import json
import os
import tempfile
import wave

from api_smoke import HOST, check_closed
from smoke import Bridge, check_pid_gone

SPEECH = "/v1/audio/speech"
VOICES = "/v1/audio/voices"
KOKORO = "kokoro-82m"
QWEN = "qwen3-tts-06-4bit"


def test(app, pack, qwen, home):
    root = app.resolve()/"Contents/Resources/engine"
    for code, folder in [(KOKORO,pack),(QWEN,qwen)]:
        if not folder:
            continue
        dest = home/"support/models"/code
        dest.mkdir(parents=True)
        for f in folder.iterdir():
            if f.is_file():
                os.link(f,dest/f.name)
    saved = None
    for attempt in range(2):
        b = Bridge(root/"python/bin/python3.13",root,home)
        try:
            voices = b.wait(lambda e:e["event"]=="voices")
            b.send("api",enabled=True,port=0)
            event = b.wait(lambda e:e["event"]=="api" and e["enabled"])
            key = event.pop("key")
            port = event["port"]

            def request(url=VOICES,data=None,expected=200,auth=True):
                c = HTTPConnection(HOST, port, timeout=90)
                h = {"Authorization":"Bearer "+key} if auth else {}
                if data is not None:
                    h["Content-Type"]="application/json"
                c.request("GET" if data is None else "POST",url,None if data is None else json.dumps(data),h)
                try:
                    res=c.getresponse()
                    raw=res.read()
                    assert res.status==expected, (res.status,raw[:170])
                    if url==SPEECH and expected==200:
                        if data.get("response_format")=="pcm":
                            assert res.getheader("X-MicaRun-Sample-Rate")=="24000"
                            return raw
                        with wave.open(io.BytesIO(raw),"rb") as w:
                            assert w.getframerate()==24000 and w.getnchannels()==1 and w.getsampwidth()==2
                            return w.readframes(w.getnframes())
                    return json.loads(raw)
                finally:
                    c.close()

            def change(action,**args):
                b.send("voices",action=action,**args)
                return b.wait(lambda e:e["event"]=="voices" and e.get("message"))

            if not attempt:
                request(expected=401,auth=False)
                assert not request()["data"]
                assert VOICES in request("/v1/openapi.json")["paths"]
                assert voices["apple"]
                local=next(v for v in voices["apple"] if "tingting" in v["voice"].lower())
                v=change("create",params=dict(model="macos-speech",voice=local["voice"],rate=181),name="朗读")
                saved=v["selected"]
                assert not request()["data"]
                args={"voice":saved,"input":"欢迎收听今天的节目。"}
                request(SPEECH,args,404)
                change("share",preset=saved,shared=True)
                change("rename",preset=saved,name="播客")
                assert request(VOICES+"?model=macos-speech")["data"]==[
                    dict(id=saved,name="播客",model="macos-speech",available=True)]
                assert not request(VOICES+"?model="+KOKORO)["data"]
                request(VOICES+"?model=macos-speech&model=x",expected=400)
                for bad in (dict(speed=1.2),dict(instructions="自然"),dict(model=KOKORO),dict(lightweight=True)):
                    request(SPEECH,{**args,**bad},400)
                wav=request(SPEECH,args)
                pcm=request(SPEECH,dict(args,response_format="pcm"))
                assert len(wav)>24000 and len(pcm)>24000
                print("PASS macOS system voices, WAV / PCM",len(voices["apple"]),len(wav),len(pcm),flush=True)
                k=change("create",params=dict(model=KOKORO,voice="zf_xiaobei"),name="普通话",shared=True)
                sample={"input":"你好，今天天气很好。","voice":k["selected"]}
                if pack:
                    for code,txt in (("zf_xiaobei","你好，今天天气很好。"),("af_heart","Hello, today is a beautiful day.")):
                        for i in range(3):
                            raw=request(SPEECH,dict(model=KOKORO,voice=code,input=txt,response_format="pcm"))
                            assert len(raw)>24000
                            if i==0 and code.startswith("z"):
                                assert raw==request(SPEECH,sample)
                                assert raw==request(SPEECH,dict(sample,response_format="pcm"))
                            print("PASS Kokoro",code,i+1,len(raw),flush=True)
                else:
                    assert request(VOICES+"?model="+KOKORO)["data"][0]["available"] is False
                    request(SPEECH,sample,409)
                change("remove",preset=k["selected"])
                q=change("create",params=dict(model=QWEN,voice="vivian"),name="普通话",shared=True)
                sample={"input":"你好，欢迎收听本期节目。","voice":q["selected"]}
                assert request(VOICES+"?model="+QWEN)["data"]==[
                    dict(id=q["selected"],name="普通话",model=QWEN,available=bool(qwen))]
                if qwen:
                    request(SPEECH,dict(sample,model=KOKORO),400)
                    request(SPEECH,dict(sample,speed=1.2),400)
                    wav=request(SPEECH,sample)
                    pcm=request(SPEECH,dict(sample,model=QWEN,response_format="pcm"))
                    assert len(wav)>24000 and len(pcm)>24000
                    print("PASS Qwen3-TTS preset WAV / PCM",len(wav),len(pcm),flush=True)
                else:
                    request(SPEECH,sample,409)
                change("share",preset=q["selected"],shared=False)
                request(SPEECH,sample,404)
                change("remove",preset=q["selected"])
            else:
                assert voices["presets"][0]["id"]==saved
                assert request()["data"][0]["id"]==saved
                change("share",preset=saved,shared=False)
                request(SPEECH,{"voice":saved,"input":"hello"},404)
                change("share",preset=saved,shared=True)
                change("remove",preset=saved)
                request(SPEECH,{"voice":saved,"input":"hello"},404)
                print("PASS restart, revoke and delete",flush=True)
            workers=b.state()["workers"]
        finally:
            b.close()
        check_closed(port)
        for details in workers.values():
            check_pid_gone(details)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--app",type=Path,default=Path("dist/full/MicaRun.app"))
    parser.add_argument("--pack",type=Path)
    parser.add_argument("--qwen",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        test(args.app,args.pack,args.qwen,Path(tmp))
