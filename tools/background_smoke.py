"""Exercise interruption boundaries on real engines in a disposable desktop home."""
import argparse
from contextlib import closing
from pathlib import Path
import json
import tempfile
import time
import wave

from smoke import Bridge, ask


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("engine",type=Path)
    parser.add_argument("--voice",type=Path)
    parser.add_argument("--parts",default="priority,pressure,speech,crash,privacy,neural")
    args=parser.parse_args()
    root=args.engine.resolve()
    include=set(args.parts.split(","))
    long="List all whole numbers from one through one thousand, one number per line."
    prose="We will meet at the local library tomorrow. Please bring your notebook. "
    report={}

    def new():
        return Bridge(root/"python/bin/python3.13",root,home)
    def begin(b,ident):
        ask(b,ident,long,640)
        b.wait(lambda e:e.get("id")==ident and e["event"]=="delta")
    def finish(b,ident):
        done=b.done(ident)
        chunks="".join(e["text"] for e in b.events if e.get("id")==ident and e["event"]=="delta")
        assert done["text"]==chunks and done["resumed"]>0
        return done
    def yielded(b,name):
        return b.wait(lambda e:e.get("id")==name and e.get("deferred"),timeout=12)["cursor"]
    def records():
        return list((home/"support/unfinished").glob("*/task.json"))
    def recover(b):
        entries=b.wait(lambda e:e["event"]=="recovery")["items"]
        assert len(entries)==1,entries
        b.send("restoreTask",key=entries[0]["key"])
        return b.wait(lambda e:e["event"]=="restoring")
    def log(key,**values):
        print(key,values,flush=True)
        report[key]=values

    with tempfile.TemporaryDirectory(prefix="MicaRun interruptions ") as d:
        home=Path(d)
        if "priority" in include:
            with closing(new()) as b:
                begin(b,"slow")
                b.send("background",id="slow")
                b.submit("immediate",messages=[dict(role="user",content="你好！请用中文打个招呼。")],
                         model="auto",temperature=0,maxTokens=32,voiceTurn=True)
                point=yielded(b,"slow")
                assert b.done("immediate")["text"]
                end=finish(b,"slow")
                assert [i["id"] for i in b.events if i["event"]=="done"]==["immediate","slow"]
                log("priority",retained=point,tokens=end["tokens"],voiceFirst=True,streamMatches=True)
            assert not records()
        if "pressure" in include:
            with closing(new()) as b:
                begin(b,"pressure")
                b.send("pressure",level="critical")
                point=yielded(b,"pressure")
                b.wait(lambda e:e["event"]=="state" and not e["workers"] and e["pressure"]=="critical")
                assert len(records())==1
                b.send("pressure",level="normal")
                end=finish(b,"pressure")
                log("pressure",retained=point,tokens=end["tokens"],workersWhileHeld=0,streamMatches=True)
            assert not records()
        if "speech" in include:
            with closing(new()) as b:
                b.submit("slow","tts",text=prose*14,voice="Samantha",stream=False)
                b.wait(lambda e:e.get("id")=="slow" and e.get("committed"))
                b.send("background",id="slow")
                b.submit("short","tts",text="Hi there.",voice="Samantha")
                point=yielded(b,"slow")
                assert b.done("short")["duration"]>0
                end=b.done("slow")
                assert point and end["segmentsCount"]>point and end["resumed"]
                log("speech",retained=point,segments=end["segmentsCount"],shortFirst=True)
            assert not records()
        if "crash" in include:
            b=new()
            try:
                begin(b,"crash")
                started=time.monotonic()
                while time.monotonic()-started<.65:
                    b.wait(lambda e:e.get("id")=="crash" and e["event"] in ("delta","done"),timeout=8)
                b.p.kill()  # Only our own disposable controller subprocess.
                b.p.wait(timeout=10)
            finally:
                b.p.stdin.close()
                b.p.stdout.close()
            assert len(records())==1
            with closing(new()) as b:
                ev=recover(b)
                assert ev["cursor"]>0 and ev["text"]
                end=b.done("crash")
                assert end["text"].startswith(ev["text"]) and end["tokens"]>ev["cursor"]
                log("crash",retained=ev["cursor"],tokens=end["tokens"],prefix=True)
            assert not records()
        if "privacy" in include:
            with closing(new()) as b:
                b.send("settings",keepTasks=False)
                b.state(keepTasks=False)
                begin(b,"private")
                assert not records()
            with closing(new()) as b:
                assert not b.wait(lambda e:e["event"]=="recovery")["items"]
                assert not b.state()["keepTasks"]
                b.send("settings",keepTasks=True)
                begin(b,"erase")
                assert records()
                b.send("cancel",id="erase")
                b.wait(lambda e:e["event"]=="cancelled" and e["id"]=="erase")
                assert not records()
                log("privacy",disabledPersists=True,cancelRemoved=True)
        if "neural" in include and args.voice:
            voice=args.voice.resolve()
            with closing(new()) as b:
                b.send("importModel",model=voice.name,folder=str(voice))
                event=b.wait(lambda e:e["event"]=="store" and "result" in e)
                assert event["result"]=="installed",event
                b.submit("neural","tts",model=voice.name,voice="af_heart",text=prose*6,stream=True)
                b.wait(lambda e:e.get("id")=="neural" and e.get("committed"))
                assert any(e["event"]=="audio" for e in b.events)
            assert len(records())==1
            first=(records()[0].parent/"work/0.pcm").read_bytes()
            with closing(new()) as b:
                ev=recover(b)
                end=b.done("neural")
                assert 0<ev["cursor"]<end["segmentsCount"]
                with wave.open(end["path"]) as w:
                    assert w.readframes(len(first)//2)==first
                assert not any(e["event"]=="audio" for e in b.events)
                log("neural",retained=ev["cursor"],segments=end["segmentsCount"],firstSegmentIdentical=True,
                    playbackAfterRestart=False,sampleRate=end["sampleRate"])
            assert not records()
    print(json.dumps(report))

if __name__=="__main__":
    main()
