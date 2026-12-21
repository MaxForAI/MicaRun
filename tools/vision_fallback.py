"""Test bounded same-frame Vision retry on generated video only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from video_smoke import BASE,generate


def check(folder):
    generate(folder)
    clip = folder/"演示 01.mov"
    exe = folder/"vision-check"
    subprocess.run(["swiftc","-swift-version","5","-target","arm64-apple-macosx14.0",
                    "-module-cache-path",str(BASE/".build/swift-cache"),"-D","VISION_CHECKS",
                    "-parse-as-library","-O",BASE/"native/VideoWorker.swift","-o",exe],check=True)
    cases = []
    for mode in ("once","always"):
        p = subprocess.run([exe,clip,"1","1","-",str(os.getpid()),"apple-vision-v2"],
                           env=dict(os.environ,MICARUN_TEST_VISION_FAULT=mode), capture_output=True,timeout=130)
        events = [json.loads(line) for line in p.stdout.splitlines()]
        assert [e["index"] for e in events if e["event"]=="analysisRetry"] == [1]
        frames = [e for e in events if e["event"]=="frame"]
        if mode=="once":
            assert [f["index"] for f in frames]==[1,2,3,4,5]
            assert all(f["tags"] and f["text"] for f in frames)
            assert p.returncode==0 and events[-1]["event"]=="complete"
        else:
            assert not frames and p.returncode!=0 and events[-1]["event"]=="error"
        result = dict(mode=mode,retries=1,delivered=[f["index"] for f in frames],
                      outcome=events[-1]["event"])
        cases.append(result)
        print("PASS",result,flush=True)
    out = BASE/".build/logs/vision-retry.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(cases,indent=2)+"\n")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="MicaRunVision-") as td:
        check(Path(td))
