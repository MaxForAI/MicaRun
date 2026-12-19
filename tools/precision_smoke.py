"""End-to-end desktop precision checks against the signed app, in private storage."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from smoke import Bridge, ask, check_pid_gone

BASE = Path(__file__).resolve().parents[1]
DEFAULT = BASE/"dist/full/MicaRun.app/Contents/Resources/engine"
SMALL = "qwen3-06-4bit"
ASR = "whisper-base"


def clone(folder, home):
    target = home/"support/models"/folder.name
    target.mkdir(parents=True)
    for f in folder.iterdir():
        if f.is_file() and not f.is_symlink():
            subprocess.run(["/bin/cp", "-c", f, target/f.name], check=True)
    return target


def select(b, key, mode):
    b.send("setPrecision", model=key, mode=str(mode))
    b.wait(lambda e:e["event"]=="precisionSaved" and e["model"]==key and e["mode"]==str(mode))


def remove(b, key, bits):
    b.send("removePrecision",model=key,bits=bits)
    b.wait(lambda e:e["event"]=="precisionRemoved" and e["model"]==key and e["bits"]==bits)


def run(engine, home, extra):
    def start():
        return Bridge(engine/"python/bin/python3.13",engine,home)
    def destination(key,bits):
        return home/"support/precisions"/(key+f"-q{bits}")
    if extra:
        clone(extra, home)
    b=start()
    results=[]
    try:
        state=b.state()
        assert state["precisionLibrary"][SMALL]["choices"]==["auto","4","3"]
        b.submit("impossible","quantize",model=SMALL,bits=8)
        b.wait(lambda e:e.get("id")=="impossible" and e["event"]=="failed")
        b.submit("stop","quantize",model=SMALL,bits=3)
        b.wait(lambda e:e.get("id")=="stop" and e.get("percent",0)>1)
        b.send("cancel",id="stop")
        b.wait(lambda e:e.get("id")=="stop" and e["event"]=="cancelled")
        assert not destination(SMALL,3).exists()
        b.submit("make","quantize",model=SMALL,bits=3)
        b.wait(lambda e:e.get("id")=="make" and e.get("percent",0)>1)
        b.send("pressure",level="warning")
        b.wait(lambda e:e.get("id")=="make" and e.get("deferred"))
        assert not destination(SMALL,3).exists()
        b.send("pressure",level="normal")
        converted=b.done("make")
        assert converted["resumed"]==1 and converted["bits"]==3
        results.append(converted)
        print("saved",converted,flush=True)
        assert destination(SMALL,3).is_dir()
        b.close()
        b=start()
        assert b.state()["precisionLibrary"][SMALL]["mode"]=="3"
        ask(b,"hello","你好，请说一句问候语。",24,SMALL)
        reply=b.done("hello")
        assert reply["bits"]==3 and reply["text"] and reply["cold"]
        initial=b.state(warmBits=3)["workers"]["chat"]
        ask(b,"again","What is 2 plus 2?",24,SMALL)
        assert not b.done("again")["cold"]
        select(b,SMALL,4)
        ask(b,"original","What is the capital of Italy?",24,SMALL)
        original=b.done("original")
        assert original["bits"]==4 and original["cold"]
        check_pid_gone(initial)
        print("reload",reply["text"],original["text"],flush=True)
        select(b,SMALL,"auto")
        b.send("pressure",level="warning")
        b.state(pressure="warning",warm="")
        ask(b,"balanced","你好",20,SMALL)
        assert b.done("balanced")["bits"]==4
        b.send("settings",deep=True)
        b.state(deep=True)
        ask(b,"smaller","你好",20,SMALL)
        assert b.done("smaller")["bits"]==3
        b.send("pressure",level="normal")
        b.state(pressure="normal")
        b.send("settings",deep=False)
        ask(b,"larger","你好",20,SMALL)
        assert b.done("larger")["bits"]==4
        select(b,SMALL,3)
        remove(b,SMALL,3)
        assert not destination(SMALL,3).exists()
        assert b.state()["precisionLibrary"][SMALL]["mode"]=="auto"
        b.submit("voice","tts",text="Hello there, this is a short test of local speech recognition.")
        sound=b.done("voice")["path"]
        for bits in (8,5,16):
            if bits!=16:
                key="pack"+str(bits)
                b.submit(key,"quantize",model=ASR,bits=bits)
                results.append(b.done(key))
            else:
                select(b,ASR,16)
            key="listen"+str(bits)
            b.submit(key,"asr",path=sound,language="en")
            transcript=b.done(key)
            print("whisper",bits,transcript["text"],flush=True)
            assert transcript["bits"]==bits and "speech" in transcript["text"].lower()
        for bits in (8,5):
            remove(b,ASR,bits)
        if extra:
            model=extra.name
            choices=b.state()["precisionLibrary"][model]["estimates"]
            for opt in choices:
                key="extra"+opt
                bits=int(opt)
                b.submit(key,"quantize",model=model,bits=bits)
                results.append(b.wait(lambda e:e.get("id")==key and e["event"]=="done",600))
                ask(b,"say"+opt,"请用一句话介绍北京。",44,model)
                reply=b.done("say"+opt)
                print("extra",model,bits,results[-1],reply["text"],flush=True)
                assert reply["bits"]==bits and reply["text"]
                remove(b,model,bits)
        b.send("pause")
        b.wait(lambda e:e["event"]=="released")
        assert not b.state(paused=True)["workers"]
        assert not list((home/"support/precisions").iterdir())
        print(json.dumps(results,ensure_ascii=False))
    finally:
        b.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=DEFAULT)
    parser.add_argument("--extra",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="precision-",dir=BASE/".build") as tmp:
        run(args.engine.resolve(), Path(tmp), args.extra)
