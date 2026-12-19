"""Use an isolated app home to check local speech, checkpoint replay and cleanup."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from offline_test import PROFILE, verify_denial
from routing_smoke import mount, pcm
from speech_latency import normal
from micarun.catalog import read_catalog
from smoke import Bridge, check_pid_gone
from micarun.routing import FISH, VOX
from micarun.speech import split_text

TEXT = ("清晨的第一班车，穿过安静的城市。"
        "街角的面包店刚刚开门，空气里有一丝甜味。"
        "沿着这条路向前走，就能看见公园里的湖。"
        "几只小鸭子从桥下游过，水面上留下一道道波纹。"
        "我找到了一张长椅，坐下来，打开昨天还没有读完的那本书。"
        "身边有两个孩子在放风筝，他们笑得很开心。"
        "快到中午了，我们准备回家。")


def probe(engine,pack,home,stream=False,lightweight=False):
    verify_denial()
    mount(home,[pack])
    key=pack.name
    assert key in (VOX,FISH)
    b=Bridge(engine/"python/bin/python3.13",engine,home)
    try:
        assert key in b.state()["installed"]
        parts=split_text(TEXT)
        assert len(parts)==2
        args=dict(model=key,text=TEXT,instructions="自然平静，清晰的普通话")
        if lightweight:
            args["lightweight"] = True
        reserve = (read_catalog(engine/"catalog.json")[key]["estimateMiB"]+384)*1024**2
        if stream:
            args["stream"] = True
            b.send("settings",idle=0)
            b.state(idle=0)
        normal(b,reserve,900)
        b.submit("render","tts",**args)
        b.wait(lambda e:e.get("id")=="render" and e.get("current")==1,timeout=600)
        initial=b.state()["workers"]["tts"]
        done=list(home.rglob("0.pcm"))
        assert len(done)==1 and done[0].stat().st_size>4000
        first_length=done[0].stat().st_size
        checksum=hashlib.sha256(done[0].read_bytes()).hexdigest()
        start=time.monotonic()
        b.send("pressure",level="critical")
        event=b.wait(lambda e:e.get("id")=="render" and e.get("deferred"))
        assert event["cursor"]==1
        b.state(pressure="critical",workers={})
        check_pid_gone(initial)
        yielded=round((time.monotonic()-start)*1000)
        print("PASS first segment retained, former PID gone",yielded,"ms",flush=True)
        b.send("pressure",level="normal")
        new=b.wait(lambda e:"tts" in e.get("workers",{}))["workers"]["tts"]
        assert initial!=new
        result=b.wait(lambda e:e.get("id")=="render" and e["event"]=="done",timeout=600)
        check_pid_gone(new)
        assert result["model"]==key and result["segmentsCount"]==2 and result["resumed"]==1
        assert bool(result.get("timing",{}).get("lightweight")) == lightweight
        assert not list(home.rglob("*.pcm"))
        wav=Path(result["path"]).read_bytes()
        data=pcm(wav)
        # Compare exactly the committed bytes, including silence at segment boundaries.
        with wave.open(str(Path(result["path"])), "rb") as f:
            preserved=f.readframes(first_length//2)
            if stream:
                packets = bytearray()
                for item in b.events:
                    if item.get("id")=="render" and item["event"]=="audio":
                        assert item["offset"]==len(packets)//2 and item["rate"]==f.getframerate()
                        packets.extend(base64.b64decode(item["pcm"],validate=True))
                gap = bytes(2*(f.getframerate()//8))
                assert packets[first_length:first_length+len(gap)]==gap
                assert packets==preserved+f.readframes(f.getnframes())
                data.update(streamMatchesWav=True,streamSamples=len(packets)//2)
        assert hashlib.sha256(preserved).hexdigest()==checksum
        b.submit("review", "asr", path=result["path"], language="zh")
        transcription = b.done("review")["text"]
        print("Offline transcription after resume", transcription, flush=True)
        assert "style instruction" not in transcription.lower()
        assert any(word in transcription for word in ("清晨", "城市", "面包", "街角"))
        assert any(word in transcription for word in ("中午", "风筝", "回家"))
        data["baseTranscript"] = transcription
        samples=[e.get("footprints",{}).get("tts") or 0 for e in b.events]
        data.update(model=key, lightweight=lightweight, yieldMs=yielded, resumed=result["resumed"], parts=result["segmentsCount"],
                    elapsedMs=result["elapsedMs"], peakMLXBytes=result["peak"],
                    sampledWorkerBytes=max(samples),offline=True,preservedPCM=True)
        print("PASS resumed the next segment",json.dumps(data),flush=True)
        normal(b,reserve,900)
        b.submit("interrupt","tts",**args)
        b.wait(lambda e:e.get("id")=="interrupt" and e.get("current")==0,timeout=120)
        pid=b.state()["workers"]["tts"]
        b.send("pause")
        b.wait(lambda e:e.get("id")=="interrupt" and e["event"]=="cancelled")
        b.state(paused=True,workers={},tasks=[])
        check_pid_gone(pid)
        assert not list(home.rglob("*.pcm")) and not list(home.rglob("interrupt.wav"))
        print("PASS manual stop released the process and discarded unfinished speech", flush=True)
        return data
    finally:
        b.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--app",type=Path,default=HERE.parent/"dist/full/MicaRun.app")
    parser.add_argument("--pack",required=True,type=Path)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--stream",action="store_true",help="Check every live sample across segment boundaries")
    parser.add_argument("--lightweight",action="store_true")
    parser.add_argument("--under-profile",action="store_true")
    args=parser.parse_args()
    engine=args.app.resolve()/"Contents/Resources/engine"
    if args.under_profile:
        with tempfile.TemporaryDirectory(prefix="MicaRun voice ") as tmp:
            info=probe(engine,args.pack.resolve(),Path(tmp),args.stream,args.lightweight)
        if args.output:
            args.output.write_text(json.dumps(info, indent=2)+"\n")
    else:
        subprocess.run(["/usr/bin/sandbox-exec","-p",PROFILE,engine/"python/bin/python3.13",
                        "-I","-B","-u",Path(__file__).resolve(),"--under-profile",*sys.argv[1:]],check=True)
