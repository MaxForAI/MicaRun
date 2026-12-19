"""Packaged offline push-to-talk path with synthetic input. Never opens the microphone."""
import argparse
import json
from pathlib import Path
import tempfile
import time
from smoke import Bridge, ask, check_pid_gone
from elastic_smoke import verify_stream

LONG="List all whole numbers from one through one thousand, one number per line."


def test(root,home,rounds):
    b=Bridge(root/"python/bin/python3.13",root,home)
    def event(task,kind):
        return b.wait(lambda e:e["event"]==kind and e.get("id")==task)
    try:
        b.send("settings",idle=120)
        ask(b,"straight",LONG,896)
        original=b.done("straight")
        assert original["tokens"]>200
        for lang,question in (("zh","中国的首都是哪里？"),("en","What is the capital of France?")):
            seed="input"+lang
            b.submit(seed,"tts",text=question)
            path=b.done(seed)["path"]
            for i in range(rounds):
                tag=lang+str(i)
                ask(b,tag,LONG,896)
                event(tag,"delta")
                b.send("background",id=tag)
                start=time.monotonic()
                b.submit("ears"+tag,"asr",path=path,language=lang,voiceTurn=True)
                heard=b.done("ears"+tag)["text"]
                assert heard
                b.submit("ask"+tag,messages=[{"role":"user","content":heard}],maxTokens=48,
                         temperature=0,voiceTurn=True)
                held=b.wait(lambda e:e.get("id")==tag and e.get("deferred"))
                assert held["cursor"]>0
                answer=b.done("ask"+tag)
                assert answer["text"].strip()
                b.submit("say"+tag,"tts",text=answer["text"],voiceTurn=True)
                wav=b.done("say"+tag)
                assert wav["duration"]>.15
                elapsed=time.monotonic()-start
                result=next((e for e in b.events if e.get("id")==tag and e["event"]=="done"),None) or b.done(tag)
                assert result["resumed"]==1
                verify_stream(b,result)
                assert result["text"]==original["text"],"deterministic interrupted response differs"
                print("PASS",tag,heard,"WAV ready",round(elapsed,2),"s, uninterrupted match, saved",held["cursor"],flush=True)
        ask(b,"hold",LONG,896)
        event("hold","delta")
        b.send("suspend")
        b.wait(lambda e:e.get("id")=="hold" and e.get("deferred"))
        paused=b.state(workers={},suspended=True)
        assert paused["tasks"][0]["id"]=="hold" and paused["paused"]
        b.send("resume")
        restored=b.done("hold")
        assert restored["text"]==original["text"]
        verify_stream(b,restored)
        pid=b.state()["workers"]["chat"]
        b.send("releaseIdle")
        released=b.wait(lambda e:e["event"]=="state" and (e.get("receipt") or {}).get("cause")=="idleOnly")
        assert not released["paused"] and not released["workers"]
        check_pid_gone(pid)
        print("PASS suspend, resume, unload idle",flush=True)
        if (home/"support/timings.json").exists():
            assert LONG not in (home/"support/timings.json").read_text()
    finally:
        b.close()


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--app",type=Path,default=Path("dist/full/MicaRun.app"))
    p.add_argument("--rounds",type=int,default=1)
    args=p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        test(args.app.resolve()/"Contents/Resources/engine",Path(tmp),args.rounds)
