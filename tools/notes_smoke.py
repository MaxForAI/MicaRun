"""Generate an offline meeting, quit after a committed clip, then verify the archive."""
from contextlib import closing
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import time
import wave

from smoke import Bridge

EXAMPLES=[
    "We agreed to launch the new website next Thursday. The approved budget is five thousand dollars.",
    "Alice will send the sales report by Monday. Bob will review the document on Tuesday.",
    "The design team approved the new layout. We decided to keep the existing color scheme.",
    "Please confirm the library booking before next Wednesday. We will meet there at three o'clock.",
    "The final decision is to release the update in September. Please share the report with everyone."
]


def fixture(b,home,count):
    clips=[]
    for i,phrase in enumerate(EXAMPLES):
        name="voice"+str(i)
        b.submit(name,"tts",voice="Samantha",model="macos-speech",text=phrase)
        path=b.done(name)["path"]
        wav=home/(name+".wav")
        subprocess.run(["afconvert","-f","WAVE","-d","LEI16@16000","-c","1",path,str(wav)],check=True)
        with wave.open(str(wav),"rb") as f:
            clips.append(f.readframes(f.getnframes()))
    out=home/"Quarterly Review.wav"
    with wave.open(str(out),"wb") as f:
        f.setparams((1,2,16000,0,"NONE",""))
        for n in range(count):
            pair=b"".join(clips[i%len(clips)]+b"\0"*32000 for i in (n,n+1))
            assert len(pair)<28*32000
            f.writeframes(pair.ljust(28*32000,b"\0"))
    return out


def ask_while_transcribing(b,path,first):
    """Use the same queue and voiceTurn flags as the desktop, without a microphone."""
    started=time.monotonic()
    def elapsed():
        return round(1000*(time.monotonic()-started))
    b.submit("ears","asr",model="whisper-base",path=path,language="en",voiceTurn=True)
    held=b.wait(lambda e:e.get("id")=="meeting" and e.get("deferred"))
    assert held["cursor"]>=first["cursor"]>0
    heard=b.done("ears")
    recognized=elapsed()
    assert "france" in heard["text"].lower() or "capital" in heard["text"].lower()
    b.submit("reply","chat",model="qwen3-06-4bit",messages=[dict(role="user",content=heard["text"])],
             voiceTurn=True,maxTokens=55,temperature=0)
    text=b.done("reply")["text"]
    assert "paris" in text.lower(),text
    b.submit("listen","tts",model="macos-speech",text=text,voice="Samantha",stream=True,
             direct=True,voiceTurn=True)
    packet=b.wait(lambda e:e.get("id")=="listen" and e["event"]=="audio")
    audio=elapsed()
    assert packet["offset"]==0 and packet["pcm"] and b.done("listen")["duration"]>.15
    def subsequent(e):
        return e.get("id")=="meeting" and e.get("committed") and e["cursor"]>held["cursor"]
    next_clip=next((e for e in b.events if subsequent(e)),None) or b.wait(subsequent)
    return dict(yieldMs=held["cursor"],nextClipMs=next_clip["cursor"],asrMs=recognized,
                firstPacketMs=audio,synthesizedAnswer=True,expectedCity=True)


def run(engine,source,home,count,talk=False):
    def new():
        return Bridge(engine/"python/bin/python3.13",engine,home)
    with closing(new()) as b:
        b.send("importLegacy",folder=str(source))
        assert b.wait(lambda e:e.get("name")=="legacy-app" and "result" in e)["result"]=="installed"
        original=fixture(b,home,count)
        if talk:
            assert count>=15
            b.submit("question","tts",model="macos-speech",text="What is the capital of France?",voice="Samantha")
            clip=b.done("question")["path"]
        start=time.monotonic()
        b.submit("meeting","asr",model="whisper-base",path=str(original),language="en",noteTitle=original.stem)
        first=b.wait(lambda e:e.get("id")=="meeting" and e.get("committed"))
        if talk:
            interruption=ask_while_transcribing(b,clip,first)
            print("Interactive voice",interruption,flush=True)
        b.send("suspend")
        b.wait(lambda e:e.get("id")=="meeting" and e.get("deferred"))
        print("Suspended at",first["cursor"],"ms",flush=True)
    with closing(new()) as b:
        pending=b.wait(lambda e:e["event"]=="recovery")["items"]
        assert len(pending)==1 and pending[0]["cursor"]>=first["cursor"]
        if talk:
            assert pending[0]["cursor"]>=interruption["nextClipMs"]
        b.send("restoreTask",key=pending[0]["key"])
        last=0
        while True:
            row=b.wait(lambda e:e.get("id")=="meeting" and
                       (e["event"]=="done" or e.get("committed")),timeout=270)
            if row["event"]=="done":
                break
            if row["cursor"]>=last+120000:
                last=row["cursor"]
                print("Committed",last,"ms",flush=True)
        elapsed=round(time.monotonic()-start,2)
        assert row["duration"]>=28*count-.1
        key=row["noteKey"]
        b.send("notes",action="open",key=key)
        item=b.wait(lambda e:e["event"]=="noteOpened")["item"]
        assert not item["saved"] and item["audio"] and item["rows"]==row["segments"]
        assert item["digest"]["highlights"] and item["digest"]["actions"],item["digest"]
        assert item["rows"][-1]["to"]>(count-1)*28000
        assert all(x["to"]<=y["from"] for x,y in zip(item["rows"],item["rows"][1:]))
        assert item["rows"][0]["from"]<first["cursor"]<item["rows"][-1]["to"]
        b.send("notes",action="find",key=key,query="report")
        found=b.wait(lambda e:e["event"]=="noteHits")
        assert found["items"] and found["items"][0]["key"]==key
        b.send("notes",action="select",key=key,question="Who will send the sales report?")
        matched=b.wait(lambda e:e["event"]=="noteSelection")["indices"]
        assert matched and "report" in item["rows"][matched[0]]["text"].lower()
        index=item["digest"]["actions"][0]
        b.send("notes",action="toggle",key=key,index=index)
        assert b.wait(lambda e:e["event"]=="noteOpened")["item"]["checked"]==[index]
        assert not (home/"support/notes").exists()
        b.send("notes",action="save",key=key,days=7,title="Quarterly Review",audio=True)
        saved=b.wait(lambda e:e["event"]=="noteOpened")["item"]
        assert saved["saved"] and saved["audio"] and saved["expires"]>time.time()
        b.send("notes",action="document",title="Private draft.md",
               pages=[{"text":"Private note, keep in memory.","page":0}])
        b.wait(lambda e:e["event"]=="noteOpened")
    with closing(new()) as b:
        notes=b.wait(lambda e:e["event"]=="notes")
        assert [x["key"] for x in notes["items"]]==[key]
        b.send("notes",action="open",key=key)
        assert b.wait(lambda e:e["event"]=="noteOpened")["item"]==saved
        b.send("notes",action="listen",key=key,index=index)
        cue=b.wait(lambda e:e["event"]=="noteAudio")
        assert cue["start"]==saved["rows"][index]["from"] and cue["end"]==saved["rows"][index]["to"]
        assert Path(cue["path"]).read_bytes()==original.read_bytes()
        b.send("notes",action="delete",key=key)
        assert not b.wait(lambda e:e["event"]=="notes")["items"]
        assert not Path(cue["path"]).exists() and original.exists()
    return dict(seconds=count*28,elapsed=elapsed,source="Samantha, five English fixtures repeated",
                model="whisper-base",resumedAtMs=pending[0]["cursor"],segments=len(item["rows"]),
                highlights=len(item["digest"]["highlights"]),actions=len(item["digest"]["actions"]),
                searchMatches=len(found["items"]),reference=[cue["start"],cue["end"]],
                privateDraftExpired=True,savedAudioVerified=True,deletedOnlyArchive=True,
                voiceInterruption=interruption if talk else None)


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--engine",type=Path,required=True)
    args.add_argument("--source",type=Path,required=True)
    args.add_argument("--out",type=Path)
    args.add_argument("--count",type=int,default=30,choices=range(4,258))
    args.add_argument("--talk",action="store_true",help="Also interrupt with a spoken question. Use >=15 clips.")
    a=args.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun-Notes-") as tmp:
        result=run(a.engine.resolve(),a.source.resolve(),Path(tmp),a.count,a.talk)
    print(json.dumps(result))
    if a.out:
        a.out.write_text(json.dumps(result,indent=2)+"\n")
