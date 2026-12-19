"""Development-only verification of every decoded output frame (requires ffmpeg)."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

def check(path, w, h, count):
    meta=json.loads(subprocess.check_output(
        ["ffprobe","-v","error","-show_streams","-of","json",path]))
    assert len(meta["streams"])==1
    stream=meta["streams"][0]
    assert stream["codec_name"]=="h264"
    assert (stream["width"],stream["height"],int(stream["nb_frames"]))==(w,h,count)
    assert stream["avg_frame_rate"]=="16/1"
    data=subprocess.check_output(["ffmpeg","-v","error","-i",path,"-an","-f","rawvideo",
                                  "-pix_fmt","rgb24","pipe:1"])
    frame=w*h*3
    assert len(data)==frame*count
    frames=[memoryview(data)[start:start+frame] for start in range(0,len(data),frame)]
    unique=len({hashlib.sha256(f).digest() for f in frames})
    # A uniform, static or undecodable clip cannot pass this regression check.
    diffs=[sum(abs(x-y) for x,y in zip(a[::47],b[::47]))/len(a[::47]) for a,b in zip(frames,frames[1:])]
    assert unique==count and min(diffs)>0
    return dict(decoded=count,distinct=unique,rate=16,codec="h264",duration=count/16,
                meanAbsFrameDelta=round(sum(diffs)/len(diffs),3),
                rgbSHA256=hashlib.sha256(data).hexdigest())


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("movie",type=Path)
    args=parser.parse_args()
    rec=json.loads(args.movie.with_suffix(".json").read_text())["baseline"]
    print(json.dumps(check(args.movie, rec["width"],rec["height"],rec["frames"]),indent=2))
