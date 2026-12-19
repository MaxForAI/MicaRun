"""Offline voice integration tests with no playback, writes outside the sample directory."""
from argparse import ArgumentParser
from array import array
import base64
import json
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import wave

from smoke import Bridge, check_pid_gone

TEXT = {
    "zh": "你好，今天天气很好，我们一起去公园散步。",
    "en": "Hello there, this is a short test of local speech recognition.",
    "ja": "こんにちは。今日はとてもいい天気ですね。",
    "ko": "안녕하세요. 오늘은 날씨가 정말 좋습니다.",
}


def run(app, pack, home, rounds):
    root = app.resolve()/"Contents/Resources/engine"
    target = home/"support/models"/pack.name
    target.mkdir(parents=True)
    for entry in pack.iterdir():
        if entry.is_file():
            os.link(entry,target/entry.name)
    b = Bridge(root/"python/bin/python3.13",root,home)
    try:
        voices = b.wait(lambda e: e["event"]=="voices")
        qwen = pack.name=="qwen3-tts-06-4bit"
        codes = voices["qwen" if qwen else "kokoro"]
        assert len(codes)==(9 if qwen else 10)
        assert pack.name in b.state()["installed"]
        b.send("settings",idle=120)

        def say(uid, lang, voice="auto", transcribe=False):
            start=len(b.events)
            b.submit(uid,"tts",model=pack.name,stream=True,voice=voice,text=TEXT[lang])
            result=b.done(uid)
            t=result["timing"]
            pieces=[e for e in b.events[start:] if e.get("id")==uid and e["event"]=="audio"]
            assert pieces and all(p["rate"]==24000 for p in pieces)
            data=b"".join(base64.b64decode(p["pcm"]) for p in pieces)
            with wave.open(result["path"]) as w:
                assert w.getframerate()==24000 and w.getnchannels()==1
                assert data==w.readframes(w.getnframes())
            audio = array("h",data)
            assert len(data)>24000 and any(abs(n)>1024 for n in audio)
            onset = next(i for i,n in enumerate(audio) if abs(n)>104)
            if not qwen:
                assert onset < 24000 // 4, "unexpected leading silence"
            state=b.state(warmVoice=pack.name)
            footprint=max((e["footprints"].get("tts") or 0) for e in b.events[start:] if e["event"]=="state")
            fields=dict(id=uid,lang=lang,voice=voice,warm=t["warm"],first=t["firstAudioMs"],
                        total=t["totalMs"],ready=t["beforeGenerateMs"],chunks=len(pieces),
                        leadMs=round(onset/24),
                        seconds=result["duration"],rtf=round(t["totalMs"]/(1000*result["duration"]),3),
                        footprintMiB=round(footprint/2**20),mlxMiB=round(result["peak"]/2**20))
            if transcribe:
                b.submit("asr"+uid,"asr",path=result["path"],language=lang)
                fields["asr"]=b.done("asr"+uid)["text"]
                assert fields["asr"].strip()
            print(json.dumps(fields,ensure_ascii=False),flush=True)
            return fields,state["workers"]["tts"]

        for lang in ["zh","en"]:
            results=[]
            for r in range(rounds):
                for is_warm in [False,True]:
                    obs,pid=say(f"{lang}-{r}-{int(is_warm)}",lang)
                    assert obs["warm"]==is_warm
                    results.append(obs)
                b.send("releaseIdle")
                b.state(warmVoice="")
                check_pid_gone(pid)
            for warm in [False,True]:
                rows=[r for r in results if r["warm"]==warm]
                print("MEDIAN",lang,"warm" if warm else "cold",
                      {k:median(r[k] for r in rows) for k in ("first","ready","rtf","footprintMiB","mlxMiB")},flush=True)

        for code in codes:
            lang = "en" if code.startswith("a") or code=="ryan" else {"ono_anna":"ja","sohee":"ko"}.get(code,"zh")
            _,pid = say("voice-"+code,lang,code,True)

        b.submit("stop","tts",model=pack.name,stream=True,text=TEXT["zh"]*12)
        b.wait(lambda e:e.get("id")=="stop" and e["event"]=="audio")
        b.send("cancel",id="stop")
        b.wait(lambda e:e.get("id")=="stop" and e["event"]=="cancelled")
        assert not b.state()["workers"].get("tts")
        check_pid_gone(pid)
        print("PASS",pack.name,"all speakers, ASR, stream matches WAV, idle eviction, restart and cancel")
    finally:
        b.close()


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--app",type=Path,default=Path("dist/full/MicaRun.app"))
    parser.add_argument("--pack",type=Path,required=True)
    parser.add_argument("--rounds",type=int,default=3)
    args = parser.parse_args()
    with TemporaryDirectory() as home:
        run(args.app,args.pack,Path(home),args.rounds)
