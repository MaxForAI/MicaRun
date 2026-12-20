"""Interrupt media jobs over HTTP, restart the engine and verify the saved artifacts."""
import argparse
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import wave

from check_movie import check as check_movie
from generation_smoke import COAST, MODEL, PROFILES
from jobs_smoke import Client, form
from motion_restart_smoke import clone_pack
from notes_smoke import fixture
from smoke import Bridge
from video_smoke import generate


def round_trip(engine,home,kind,request,suffix,goal):
    def boot():
        return closing(Bridge(engine/"python/bin/python3.13",engine,home))
    start=time.monotonic()
    with boot() as b:
        c=Client(b)
        if kind=="tts" and not goal:
            # In addition to the mid-sentence-list case, exercise queued jobs.
            b.send("pressure",level="critical")
            b.state(pressure="critical")
        key=c.submit(request,suffix)
        if goal:
            pending=c.wait(key,goal=goal,deadline=400)
            assert pending["status"]=="running" and pending["cursor"]>=goal,pending
        else:
            pending=c("GET",key)
            assert pending["status"]=="queued",pending
        print("Quitting",kind,pending["status"],pending.get("cursor",0),flush=True)
        token=c.key
    with boot() as b:
        c=Client(b)
        row=c("GET",key)
        assert row["status"]=="paused" and row["cursor"]>=goal,row
        unit={"tts":"segments","asr":"milliseconds","video":"frames","generate":"steps"}[kind]
        assert row["phase"]==kind and row["cursor_unit"]==unit,row
        if goal:
            assert row["total"]>=row["cursor"],row
        assert not b.state()["tasks"]
        c("GET",key,token=token,expected=401)
        c("GET",key+"/result",expected=409)
        active=home/"support"/"api-jobs"/key.removeprefix("/job_")
        if kind=="tts" and goal:
            prefix=b"".join((b"\x00"*6000 if i else b"")+(active/"work"/f"{i}.pcm").read_bytes()
                            for i in range(row["cursor"]))
            assert prefix and row["cursor"]>=goal
        c("POST",key+"/resume")
        row2=c.wait(key,deadline=540)
        assert row2["status"]=="completed",row2
        payload=c("GET",key+"/result")
        assert row2["cursor_unit"]==("milliseconds" if kind=="video" else unit),row2
        assert row2["total"]==row2["cursor"],row2
        detail=dict(saved=row["cursor"],unit=unit,final=row2["cursor"],finalUnit=row2["cursor_unit"],
                    bytes=row2["size"])
        if kind=="asr":
            assert payload["segments"] and payload["segments"][0]["from"]<row["cursor"]
            assert payload["segments"][-1]["to"]>row["cursor"]
            assert "report" in payload["text"].lower()
            assert all(x["to"]<=y["from"] for x,y in zip(payload["segments"],payload["segments"][1:]))
            detail.update(segments=len(payload["segments"]),lastMs=payload["segments"][-1]["to"])
        if kind=="video":
            frames=payload["frames"]
            assert [x["index"] for x in frames]==list(range(len(frames)))
            assert len(frames)==6 and payload["segments"] and payload["audio"]=="ready"
            detail.update(frames=len(frames),captions=len(payload["segments"]))
        if kind=="tts":
            with wave.open(io.BytesIO(payload)) as audio:
                assert audio.getnframes()>audio.getframerate()
                detail.update(sampleRate=audio.getframerate(),samples=audio.getnframes())
                if goal:
                    assert audio.getframerate()==24000 and row2["cursor"]>row["cursor"]
                    pcm=audio.readframes(audio.getnframes())
                    assert pcm.startswith(prefix) and len(pcm)>len(prefix)
                    detail["prefixVerifiedBytes"]=len(prefix)
        if kind=="generate":
            output=home/"video.mp4"
            output.write_bytes(payload)
            width,height,frames,*_=PROFILES["quick"]
            detail["decoded"]=check_movie(output,width,height,frames)
            detail["sha256"]=hashlib.sha256(payload).hexdigest()
        assert not (active/"work").exists() and not (active/"task.json").exists()
        assert not list(active.glob("input.*"))
    with boot() as b:
        c=Client(b)
        assert c.result(key)==payload
        c("DELETE",key)
        assert not active.exists()
        assert not c("GET")["data"]
        assert not (home/"support"/"unfinished").exists()
    detail.update(elapsed=round(time.monotonic()-start,2),deleted=True)
    print("Verified",kind,detail,flush=True)
    return detail


def run(engine,home,source,pack):
    results={}
    if pack:
        clone_pack(pack,home)
        req=dict(kind="generate",request=dict(model=MODEL,profile="quick",seed=42,prompt=COAST))
        results["generate"]=round_trip(engine,home,"generate",req,"",2)
    if source:
        with closing(Bridge(engine/"python/bin/python3.13",engine,home)) as b:
            b.send("importLegacy",folder=str(source))
            assert b.wait(lambda e:e.get("name")=="legacy-app" and "result" in e)["result"]=="installed"
            # Fixture synthesis is a desktop task. Disable its own recovery
            # so we can detect accidental HTTP writes to the desktop journal.
            b.send("settings",keepTasks=False)
            b.state(keepTasks=False)
            audio=fixture(b,home,4)
        results["asr"]=round_trip(engine,home,"asr",form(file=audio.read_bytes(),language="en"),
                                  "/audio/transcriptions",100)
        media=home/"clips"
        media.mkdir()
        generate(media)
        movie=form(file=(media/"演示 01.mov").read_bytes(),step="1",audio="true")
        results["video"]=round_trip(engine,home,"video",movie,"/videos/analysis",1)
        req=dict(kind="tts",request=dict(input="This is a test of local speech playback.",voice="Samantha"))
        results["ttsQueued"]=round_trip(engine,home,"tts",req,"",0)
        req["request"]["input"]=" ".join(f"Section {i}. Please send an update on the next steps by this Friday. "
                              "We will discuss our plans with the team next week." for i in range(1,17))
        results["tts"]=round_trip(engine,home,"tts",req,"",2)
    return results


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",required=True,type=Path)
    p.add_argument("--source",type=Path,help="Old MicaRun.app with a verified Whisper Base model")
    p.add_argument("--pack",type=Path,help="Verified FastMetal weights on the same APFS volume")
    p.add_argument("--out",type=Path)
    a=p.parse_args()
    if not a.source and not a.pack:
        p.error("Pass --source, --pack, or both")
    with tempfile.TemporaryDirectory(prefix="MicaRun-media-jobs-") as td:
        report=run(a.engine.resolve(),Path(td),a.source and a.source.resolve(),a.pack and a.pack.resolve())
    if a.out:
        a.out.write_text(json.dumps(report,indent=2)+"\n")
