"""A real neural video interruption and reference render on a private APFS clone.

Requires ffprobe, ffmpeg and an already verified FastMetal pack. Does not
touch the test source or fetch weights. Runs the packaged MLX workers.
"""
import argparse
from contextlib import closing
import ctypes
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from check_movie import check
from generation_smoke import COAST, MODEL, PROFILES
from smoke import Bridge, check_pid_gone


def clone_pack(pack,home):
    """Fail without a clone-capable filesystem. Do not duplicate 8 GB."""
    clone=ctypes.CDLL(None,use_errno=True).clonefile
    clone.argtypes=(ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint)
    folder=home/"support/models"/MODEL
    folder.mkdir(parents=True)
    for file in pack.iterdir():
        if file.name.startswith(".") or file.is_symlink() or not file.is_file():
            continue
        if clone(os.fsencode(file),os.fsencode(folder/file.name),0)!=0:
            raise OSError(ctypes.get_errno(),"APFS clone failed")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("engine",type=Path)
    parser.add_argument("pack",type=Path)
    parser.add_argument("--resume-engine",type=Path,help="Load the interrupted render in another version")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--profile",default="quick",choices=PROFILES)
    args=parser.parse_args()
    engine=args.engine.resolve()
    report={}
    config=dict(prompt=COAST,seed=42,profile=args.profile,model=MODEL)
    width,height,n,*_=PROFILES[args.profile]

    def start(root):
        return closing(Bridge(root/"python/bin/python3.13",root,home))

    def complete(b,name):
        done=b.wait(lambda e:e["event"]=="done" and e.get("id")==name,timeout=360)
        path=Path(done["path"])
        assert done["finalBits"]==6 and done["transitions"]
        assert all(t>0 for t in done["peaks"]) and done["preview"].startswith("/9j/")
        frames=check(path,width,height,n)
        assert not list((home/"support/unfinished").glob("*/task.json"))
        if name=="resumed" and args.output:
            args.output.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,args.output)
        return dict(decoded=frames,stages=[e["cursor"] for e in b.events if e.get("id")==name and e.get("saved")],
                    finalBits=done["finalBits"],peaks=done["peaks"],latentDigest=done["latentDigest"],
                    width=width,height=height,mp4Bytes=path.stat().st_size)

    with tempfile.TemporaryDirectory(prefix="MicaRun motion restart ") as folder:
        home=Path(folder)
        clone_pack(args.pack,home)
        with start(engine) as b:
            assert MODEL in b.state()["installed"]
            b.send("setPrecision",model=MODEL,mode="6")
            b.wait(lambda e:e["event"]=="precisionSaved")
            b.submit("resumed","generate",**config)
            b.wait(lambda e:e.get("id")=="resumed" and e.get("saved") and e.get("cursor")==2,timeout=300)
            previous=next(e["workers"]["generate"] for e in reversed(b.events) if "generate" in e.get("workers",{}))
            tick=time.monotonic()
            b.send("pressure",level="warning")
            hold=b.wait(lambda e:e.get("id")=="resumed" and e.get("deferred"))
            check_pid_gone(previous)
            assert not b.state()["workers"]
            report.update(yieldMs=round(1000*(time.monotonic()-tick)),cursor=hold["cursor"])
            print("Worker exited",report,flush=True)
        with start(args.resume_engine.resolve() if args.resume_engine else engine) as b:
            items=b.wait(lambda e:e["event"]=="recovery")["items"]
            assert len(items)==1 and items[0]["cursor"]==report["cursor"] and 2<=report["cursor"]<4
            assert not b.state()["workers"]
            # The saved task must retain its original tail setting.
            b.send("setPrecision",model=MODEL,mode="8")
            b.wait(lambda e:e["event"]=="precisionSaved")
            b.send("restoreTask",key=items[0]["key"])
            b.wait(lambda e:e["event"]=="restoring")
            report["resumed"]=complete(b,"resumed")
            assert report["resumed"]["stages"]==list(range(report["cursor"]+1,6))
            print("Resumed",report["resumed"]["stages"],flush=True)
            b.send("setPrecision",model=MODEL,mode="6")
            b.wait(lambda e:e["event"]=="precisionSaved")
            b.submit("straight","generate",**config)
            report["straight"]=complete(b,"straight")
            assert report["straight"]["stages"]==list(range(1,6))
            report["sameLatents"]=report["straight"]["latentDigest"]==report["resumed"]["latentDigest"]
            report["sameFrames"]=report["straight"]["decoded"]["rgbSHA256"]==report["resumed"]["decoded"]["rgbSHA256"]
        print(json.dumps(report),flush=True)
        assert report["sameLatents"] and report["sameFrames"]


if __name__=="__main__":
    main()
