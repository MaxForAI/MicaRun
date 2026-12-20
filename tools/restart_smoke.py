"""Real desktop bridge exit/restart tests in an isolated library.

Only uses a supplied synthetic video, synthetic speech and existing model packs.
Never opens the microphone or plays audio. Do not use personal files as fixtures.
"""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import wave

from smoke import Bridge, ask


def simulate_decoded_movie(root,home):
    """Exercise real MP4 export and restart without pretending to run a DiT.

    The four inert stage files are synthetic. The decoded RGB payload is real.
    A clean bridge must finish encoding with no video model installed.
    """
    sys.path.insert(0,str(root))
    from micarun.catalog import read_catalog
    from micarun.generation import Checkpoint, packet
    from micarun.motion_spec import MODEL, PROFILES, stage
    from micarun.planner import Task, validate
    from micarun.recovery import Recovery
    models=read_catalog(root/"catalog.json")
    data=home/"support"
    data.mkdir(exist_ok=True)
    shelf=Recovery(data,models,lambda e:None)
    task=Task("encode","generate",validate("generate",dict(
        prompt="Synthetic colour swatches",model=MODEL,profile="quick")),True)
    shelf.begin(task)
    task.checkpoint=Checkpoint(None,task)
    task.final_bits=8
    w,h,n,_,_=PROFILES["quick"]
    for i in range(1,6):
        file=task.record.work/(f"state-{i}.safetensors" if i<5 else "frames.rgb")
        if i<5:
            file.write_bytes(bytes([i])*44)
        else:
            with file.open("wb") as out:
                for j in range(n):
                    out.write(bytes([j*8,64,160])*(w*h))
        marker=hashlib.sha256(file.read_bytes()).hexdigest()
        packet(task,stage(task.cursor),dict(event="saved",cursor=i,digest=marker,peak=0),lambda *a,**k:None)
        task.record.save(task)
    return MODEL,w,h,n


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("engine",type=Path)
    parser.add_argument("whisper",type=Path)
    parser.add_argument("--resume-engine",type=Path,help="Resume saved tasks in another app version")
    parser.add_argument("--movie",type=Path)
    parser.add_argument("--chat-model",type=Path)
    parser.add_argument("--parts",default="chat,tts,asr,video,quantize,whisper,encode")
    args=parser.parse_args()
    root=args.engine.resolve()
    include=set(args.parts.split(","))
    report={}

    destination=args.resume_engine.resolve() if args.resume_engine else root

    def start(engine=root):
        return closing(Bridge(engine/"python/bin/python3.13",engine,home))

    def resume(b,kind):
        items=b.wait(lambda e:e["event"]=="recovery")["items"]
        assert len(items)==1 and items[0]["kind"]==kind,items
        b.send("profile")
        assert not b.wait(lambda e:e["event"]=="profile")["current"]
        state=b.state()
        assert not state["workers"] and not state["tasks"]
        b.send("restoreTask",key=items[0]["key"])
        e=b.wait(lambda e:e["event"]=="restoring")
        assert e["cursor"]==items[0]["cursor"]
        return e

    def saved():
        docs=list((home/"support/unfinished").glob("*/task.json"))
        assert len(docs)==1,docs
        assert docs[0].stat().st_mode & 0o077==0
        return json.loads(docs[0].read_bytes())["task"],docs[0].parent/"work"

    def empty():
        assert not list((home/"support/unfinished").glob("*/task.json"))

    with tempfile.TemporaryDirectory(prefix="MicaRun restart ") as data:
        home=Path(data)
        if "chat" in include:
            prompt="List all whole numbers from one through one thousand, one number per line."
            with start() as b:
                ask(b,"answer",prompt,tokens=750)
                answer=b.done("answer")
                control=answer["text"]
                print("response length",answer["tokens"],len(control),flush=True)
                ask(b,"long",prompt,tokens=750)
                for i in range(50):
                    e=b.wait(lambda e:e["event"] in ("done","delta") and e.get("id")=="long",timeout=10)
                    assert e["event"]=="delta",e["tokens"]
            task,_=saved()
            assert task["cursor"]==len(task["prefix"]) and task["cursor"]>=50
            with start(destination) as b:
                ev=resume(b,"chat")
                done=b.done("long")
                parts=ev["text"]+"".join(e["text"] for e in b.events if e["event"]=="delta")
                assert parts==done["text"] and done["text"].startswith(ev["text"]) and len(parts)>len(ev["text"])
                report["chat"]=dict(retained=ev["cursor"],final=done["tokens"],prefix=True,
                                    greedyMatches=done["text"]==control,streamMatches=parts==done["text"])
                print("chat",report["chat"],flush=True)
            empty()
        if "quantize" in include:
            with start() as b:
                starter=b.state()["installed"][0]
                b.submit("risk","quantize",model=starter,bits=3)
                response=b.wait(lambda e:e.get("id")=="risk" and e["event"] in ("failed","done"))
                assert response["event"]=="failed" and "未能正常回答" in response["message"],response
                assert not b.state()["precisionLibrary"][starter]["versions"]
                print("rejected blank output",starter,flush=True)
                assert args.chat_model,"Supply an MLX fixture with --chat-model"
                b.send("importMLX",folder=str(args.chat_model.resolve()))
                installed=b.wait(lambda e:e["event"]=="store" and "result" in e)
                assert installed["result"]=="installed",installed
                starter=installed["name"]
                b.submit("pack","quantize",model=starter,bits=3)
                b.wait(lambda e:e.get("id")=="pack" and e.get("percent",0)>=23)
            task,work=saved()
            log=work.parent/"blocks.sha256"
            assert log.stat().st_size>=64
            # Simulate one corrupted block marker without touching the source.
            with log.open("rb+") as file:
                file.write(bytes(32))
            with start(destination) as b:
                ev=resume(b,"quantize")
                data=b.done("pack")
                assert data["reusedBytes"]>0 and data["repairedBlocks"]==1,data
                ask(b,"try","Hi! Say hello in one short sentence in English.",tokens=64,model=starter)
                result=b.done("try")
                assert result["bits"]==3 and result["text"],(result["bits"],result["tokens"],repr(result["text"]))
                assert data["check"]["automatic"] is False
                assert b.state()["precisionLibrary"][starter]["manualCopies"]==["3"]
                report["quantize"]=dict(percent=ev["cursor"],check=data["check"],**{k:data[k] for k in
                                          ("blocks","reusedBytes","reusedBlocks","repairedBlocks","bytes")})
                print("quantize",report["quantize"],flush=True)
                b.send("removePrecision",model=starter,bits=3)
                b.wait(lambda e:e["event"]=="precisionRemoved")
            empty()
        if "tts" in include:
            text="We meet at the library tomorrow morning. Please bring your notebook. "*19
            with start() as b:
                b.submit("read","tts",model="macos-speech",voice="Samantha",text=text)
                b.wait(lambda e:e.get("id")=="read" and e.get("committed"))
            task,path=saved()
            first=(path/"0.pcm").read_bytes()
            with start(destination) as b:
                ev=resume(b,"tts")
                done=b.done("read")
                assert 0<ev["cursor"]<done["segmentsCount"]
                with wave.open(done["path"]) as w:
                    assert w.readframes(len(first)//2)==first
                report["tts"]=dict(retained=ev["cursor"],total=done["segmentsCount"],
                                   firstSegmentIdentical=True,seconds=done["duration"])
                print("tts",report["tts"],flush=True)
            empty()
        if "asr" in include:
            with start() as b:
                b.send("importModel",model="whisper-base",folder=str(args.whisper.resolve()))
                assert b.wait(lambda e:e["event"]=="store" and "result" in e)["result"]=="installed"
                b.submit("fixture","tts",model="macos-speech",voice="Samantha",text=
                         "The meeting will be held at the library tomorrow morning. Please bring your notes. "*12+
                         "Update. The final decision is Thursday afternoon.")
                audio=home/"fixture.wav"
                shutil.copyfile(b.done("fixture")["path"],audio)
                b.submit("captions","asr",path=str(audio),model="whisper-base",language="en")
                b.wait(lambda e:e.get("id")=="captions" and e.get("committed"))
            state,_=saved()
            prev=state["progress"]["segments"]
            assert prev and state["cursor"]>=19000
            with start(destination) as b:
                ev=resume(b,"asr")
                output=b.done("captions")
                rows=output["segments"]
                assert len(rows)>len(prev) and rows[:len(prev)]==prev
                assert all(a["to"]<=z["from"] for a,z in zip(rows,rows[1:]))
                report["asr"]=dict(resumeMs=ev["cursor"],total=output["duration"],
                                   retained=len(prev),segments=len(rows),ordered=True,
                                   lastDecision="thursday" in output["text"].lower())
                b.submit("reference","asr",path=str(audio),model="whisper-base",language="en")
                same=b.done("reference")["segments"]==rows
                report["asr"]["straightMatches"]=same
                print("asr",report["asr"],flush=True)
                assert same
            empty()
        if "whisper" in include:
            with start() as b:
                if "whisper-base" not in b.state()["installed"]:
                    b.send("importModel",model="whisper-base",folder=str(args.whisper.resolve()))
                    assert b.wait(lambda e:e["event"]=="store" and "result" in e)["result"]=="installed"
                b.submit("reference-voice","tts",voice="Samantha",
                         text="The meeting will take place at the public library on Thursday afternoon.")
                wav=b.done("reference-voice")["path"]
                audio=home/"utterance.wav"
                shutil.copyfile(wav,audio)
            report["whisper"]={}
            for bits in (8,5):
                key=f"q{bits}"
                src=args.whisper.resolve()/"ggml-base.bin"
                reference=home/f"native-{bits}.bin"
                subprocess.run([root/"bin/whisper-quantize",src,reference,f"q{bits}_0"],
                               check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                with start() as b:
                    b.submit(key,"quantize",model="whisper-base",bits=bits)
                    b.wait(lambda e:e.get("id")==key and e.get("committed") and e.get("percent",0)>=22)
                with start(destination) as b:
                    ev=resume(b,"quantize")
                    pack=b.done(key)
                    output=home/"support/precisions"/f"whisper-base-q{bits}"/src.name
                    assert 0<ev["cursor"]<98 and 0<pack["reusedBlocks"]<pack["blocks"]
                    assert output.read_bytes()==reference.read_bytes()
                    b.submit("spoken-"+key,"asr",path=str(audio),model="whisper-base",language="en")
                    result=b.done("spoken-"+key)
                    assert result["bits"]==bits and "library" in result["text"].lower()
                    report["whisper"][key]=dict(size=pack["bytes"],recognized=True,byteIdentical=True,
                        resumedAt=ev["cursor"],reusedBlocks=pack["reusedBlocks"],blocks=pack["blocks"])
                    b.send("removePrecision",model="whisper-base",bits=bits)
                    b.wait(lambda e:e["event"]=="precisionRemoved")
                reference.unlink()
                empty()
            print("whisper",report["whisper"],flush=True)
        if "encode" in include:
            model,w,h,n=simulate_decoded_movie(root,home)
            with start(destination) as b:
                assert model not in b.state()["installed"]
                assert resume(b,"generate")["cursor"]==5
                output=b.done("encode")
                video=Path(output["path"])
                assert output["frames"]==n and (output["width"],output["height"])==(w,h)
                assert video.read_bytes()[4:8]==b"ftyp" and output["preview"]
                b.submit("readback","video",path=str(video),model="apple-vision-v2",step=1,audio=False)
                count=b.done("readback")["total"]
                assert count
                report["encode"]=dict(source="synthetic-rgb",noVideoWeights=True,width=w,height=h,
                                      frames=n,mp4Bytes=video.stat().st_size,visionSamples=count)
                print("encode",report["encode"],flush=True)
            empty()
        if "video" in include and args.movie:
            with start() as b:
                b.submit("clip","video",path=str(args.movie.resolve()),model="apple-vision-v2",step=1,audio=False)
                b.wait(lambda e:e["event"]=="frame")
            state,_=saved()
            with start(destination) as b:
                ev=resume(b,"video")
                done=b.done("clip")
                frames=[e for e in b.events if e["event"]=="frame"]
                assert [e["index"] for e in frames]==list(range(done["total"]))
                assert 0<ev["cursor"]<len(frames)
                report["video"]=dict(retained=ev["cursor"],total=len(frames),ordered=True)
                print("video",report["video"],flush=True)
            empty()
    print(json.dumps(report,ensure_ascii=False))

if __name__=="__main__":
    main()
