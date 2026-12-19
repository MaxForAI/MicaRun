"""End-to-end video test using the release application, an isolated home and a verified pack."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from smoke import Bridge, check_pid_gone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
from micarun.machine import Mac
from micarun.motion_spec import MODEL, PROFILES
from micarun.routing import FASTWAN

COAST = ("A cinematic aerial view of the Oregon coast at sunrise. White ocean waves crash "
         "against a rugged black sea arch and wash onto a sandy beach. Soft golden sunlight "
         "shines through the mist, turquoise water swirls in the foreground. The camera glides "
         "slowly forward, realistic nature documentary footage, steady motion.")


def sample(bridge, name, profile, prompt, seed, interrupt=False, model=MODEL):
    b = bridge
    mark=len(b.events)
    b.submit(name,"generate",prompt=prompt,profile=profile,seed=seed,model=model)
    old = None
    if interrupt:
        b.wait(lambda e:e.get("id")==name and e.get("saved") and e.get("cursor")==2,timeout=300)
        old = next(e["workers"]["generate"] for e in reversed(b.events)
                   if "generate" in e.get("workers",{}))
        tick = time.monotonic()
        b.send("pressure",level="warning")
        held = b.wait(lambda e:e.get("id")==name and e.get("deferred"))
        check_pid_gone(old)
        yield_ms=round((time.monotonic()-tick)*1000)
        print("PASS yielded at checkpoint",held["cursor"],"in",yield_ms,"ms",flush=True)
        assert 2 <= held["cursor"] <= 3
        b.state(pressure="warning",workers={})
        b.submit("priority","tts",text="这条语音在后台视频让出内存之后完成。",voice="Tingting")
        audio = b.done("priority")
        assert Path(audio["path"]).stat().st_size > 1000
        b.submit("transcribe","asr",path=audio["path"],language="zh")
        assert b.done("transcribe")["text"]
        print("PASS voice synthesis and ASR completed while generation was suspended",flush=True)
        b.send("pressure",level="normal")
        b.wait(lambda e:e.get("id")==name and e.get("resumed")==1 and e["event"]=="stage")
        new = b.wait(lambda e:"generate" in e.get("workers",{}))["workers"]["generate"]
        assert old != new
        print("PASS resumed in a new worker",old,new,flush=True)
    def finished(e):
        if e.get("id")==name:
            if e.get("saved") or e.get("current",1)%10==0:
                print("stage",name,e.get("label"),e.get("current",""),e.get("total",""),flush=True)
            return e["event"]=="done"
        return False
    result = b.wait(finished,timeout=1200)
    rows = [e for e in b.events if e.get("id")==name]
    assert sum(e["event"]=="started" for e in rows)==1
    assert [e["cursor"] for e in rows if e.get("saved")]==[1,2,3,4,5]
    assert result["resumed"]==int(interrupt) and result["model"]==model
    if model==FASTWAN:
        assert result["finalBits"]==16
    assert (result["width"],result["height"],result["frames"])==PROFILES[profile][:3]
    assert all(v>0 for v in result["peaks"]) and result["preview"].startswith("/9j/")
    path = Path(result["path"])
    data = path.read_bytes()
    assert data[4:8]==b"ftyp" and len(data)>8192
    assert not list(path.parent.glob("motion-*"))
    details={k:v for k,v in result.items() if k not in {"event","path","preview","id","kind"}}
    observed=[e.get("footprints",{}).get("generate") or 0 for e in b.events[mark:] if e["event"]=="state"]
    details["largestReportedFootprint"]=max(observed,default=0)
    details["fileBytes"]=len(data)
    details["mp4SHA256"]=hashlib.sha256(data).hexdigest()
    details["profile"]=profile
    if interrupt:
        details.update(yieldMs=yield_ms, heldCursor=held["cursor"])
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        from check_movie import check
        details["decoded"]=check(path,result["width"],result["height"],result["frames"])
    print(json.dumps(details,ensure_ascii=False),flush=True)
    return path,details


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--engine",type=Path,default=ROOT/"dist/full/MicaRun.app/Contents/Resources/engine")
    parser.add_argument("--pack",type=Path,default=ROOT/".build/video-pack"/MODEL)
    parser.add_argument("--model",choices=(MODEL,FASTWAN),help="Defaults to the model ID in the pack name")
    parser.add_argument("--profile",choices=list(PROFILES),default="standard")
    parser.add_argument("--prompt",default=COAST)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--single",action="store_true",help="Only make the demo")
    parser.add_argument("--output",type=Path,default=ROOT/"dist/demo/coast.mp4")
    args=parser.parse_args()
    model = args.model or (FASTWAN if args.pack.name==FASTWAN else MODEL)
    with tempfile.TemporaryDirectory() as tmp:
        home=Path(tmp)
        root=args.engine.resolve()
        if not (root/"models"/model).is_dir():
            folder=home/"support/models"/model
            folder.mkdir(parents=True)
            for f in args.pack.iterdir():
                if f.is_file() and not f.is_symlink():
                    os.link(f,folder/f.name)
        else:
            print("Using verified bundled video model",flush=True)
        b=Bridge(root/"python/bin/python3.13",root,home)
        try:
            initial=b.state()
            assert model in initial["installed"],initial
            assert initial["pressure"]=="normal"
            print("Initial available",initial["available"],initial["chip"],flush=True)
            b.send("settings",idle=0)
            path,baseline=sample(b,"direct",args.profile,args.prompt,args.seed,model=model)
            args.output.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(path,args.output)
            report={"chip":Mac().chip,"prompt":args.prompt,"baseline":baseline}
            args.output.with_suffix(".json").write_text(json.dumps(report,indent=2)+"\n")
            if not args.single:
                path,resume=sample(b,"interrupted",args.profile,args.prompt,args.seed,interrupt=True,model=model)
                report["resumed"]=resume
                assert baseline["latentDigest"]==resume["latentDigest"]
                if "decoded" in baseline:
                    assert baseline["decoded"]["rgbSHA256"]==resume["decoded"]["rgbSHA256"]
                    print("PASS decoded frames match byte-for-byte",flush=True)
                print("PASS uninterrupted and resumed final latent match",flush=True)
                b.submit("cancel","generate",prompt=args.prompt,profile="quick",model=model)
                b.wait(lambda e:e.get("id")=="cancel" and e.get("current"))
                b.send("pressure",level="critical")
                b.wait(lambda e:e.get("id")=="cancel" and e.get("deferred"))
                b.send("cancel",id="cancel")
                b.wait(lambda e:e.get("id")=="cancel" and e["event"]=="cancelled")
                assert not list(path.parent.glob("motion-*"))
                b.send("pressure",level="normal")
                b.state(workers={},tasks=[],pressure="normal")
                print("PASS queued cancellation cleared checkpoint and no worker remained",flush=True)
            args.output.with_suffix(".json").write_text(json.dumps(report,indent=2)+"\n")
        finally:
            b.close()


if __name__=="__main__":
    main()
