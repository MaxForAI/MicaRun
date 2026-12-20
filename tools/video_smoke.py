"""Validate Vision + Whisper and real process yield using only generated media."""
import argparse
import base64
from pathlib import Path
import subprocess
import tempfile

from smoke import Bridge, check_pid_gone

BASE = Path(__file__).resolve().parents[1]


def generate(folder):
    target = BASE/".build/make-clip"
    subprocess.run(["swiftc","-swift-version","5","-target","arm64-apple-macosx14.0",
                    "-module-cache-path",str(BASE/".build/swift-cache"),
                    "-parse-as-library","-O",str(BASE/"tools/MakeClip.swift"),"-o",target],check=True)
    subprocess.run([target,folder], check=True, timeout=40)


def check(root, home, fixture):
    b = Bridge(root/"python/bin/python3.13", root, home)
    film = fixture/"演示 01.mov"
    silent = fixture/"silent.mov"
    try:
        before = film.read_bytes()
        initial = b.state()
        with_audio = "whisper-base" in initial["installed"]
        if not with_audio:
            b.submit("needs-subs","video",path=str(film),step=1,audio=True)
            failed = b.wait(lambda e:e.get("id")=="needs-subs" and e["event"]=="failed")
            assert "字幕模型" in failed["message"]
            assert b.state()["installed"]==initial["installed"]
        b.submit("movie","video",path=str(film),step=1,audio=with_audio)
        info = b.wait(lambda e:e["event"]=="videoInfo")
        assert info["hasAudio"] and info["total"] == 6
        s = b.state()
        pid = s["workers"]["video"]
        b.wait(lambda e:e["event"]=="frame")
        b.send("pressure",level="warning")
        b.wait(lambda e:e.get("deferred") and e.get("id")=="movie")
        stopped = b.state(pressure="warning",workers={})
        check_pid_gone(pid)
        n = stopped["tasks"][0]["cursor"]
        assert n>0
        print("PASS video yielded",n,"frames, old worker exited",flush=True)
        b.submit("foreground","tts",text="Hello, this is a new request.")
        assert b.done("foreground")["duration"]>0
        b.send("pressure",level="normal")
        b.wait(lambda e:e["event"]=="videoInfo" and e["id"]=="movie")
        new = b.state()["workers"]["video"]
        assert new != pid
        out = b.done("movie")
        check_pid_gone(new)
        frames = [e for e in b.events if e["event"]=="frame" and e["id"]=="movie"]
        assert [f["index"] for f in frames] == list(range(6))
        assert all(abs(f["timeMs"]-i*1000)<=170 for i,f in enumerate(frames))
        assert all(base64.b64decode(f["thumbnail"],validate=True)[:2]==b"\xff\xd8" for f in frames)
        assert all(f["tags"] for f in frames)
        text = "".join(f["text"] for f in frames)
        assert all(x in text for x in ("本地智能","语音识别","内存管理")),text
        assert out["audio"]==("ready" if with_audio else "skipped") and out["resumed"]==1
        print("PASS new process continued without duplicates",[(f["timeMs"],f["tags"][:1]) for f in frames],flush=True)
        if with_audio:
            b.submit("subs","asr",path=out["path"],language="zh")
            asr = b.done("subs")
            segments = asr["segments"]
            assert "公园" in asr["text"] and len(segments)>=1,asr
            assert all(0<=s["from"]<s["to"]<=round(asr["duration"]*1000) for s in segments)
            print("PASS extracted track, Mandarin ASR and timestamps",segments,flush=True)
        else:
            assert "path" not in out and s["asrReserve"]==0
            print("PASS analysis without subtitles, no automatic installation",flush=True)
        b.submit("silent","video",path=str(silent),step=5,audio=with_audio)
        blank = b.done("silent")
        assert blank["audio"]=="silent" and "path" not in blank
        b.submit("manual","video",path=str(film),step=1,audio=with_audio)
        b.wait(lambda e:e["event"]=="videoInfo" and e["id"]=="manual")
        b.send("pause")
        b.wait(lambda e:e["event"]=="released")
        b.state(tasks=[],workers={},paused=True)
        assert any(e["event"]=="cancelled" and e.get("id")=="manual" for e in b.events)
        b.send("resume")
        b.state(tasks=[],workers={},paused=False)
        bad = home/"bad.mp4"
        bad.write_bytes(b"not a movie")
        b.submit("malformed","video",path=str(bad),audio=with_audio)
        b.wait(lambda e:e.get("id")=="malformed" and e["event"]=="failed")
        assert before==film.read_bytes()
        print("PASS silent movie, manual cancellation, invalid file, source unchanged",flush=True)
    finally:
        b.close()
    if with_audio:
        assert not Path(out["path"]).exists()
        print("PASS temporary audio removed",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--app",type=Path,default=BASE/"dist/MicaRun.app")
    parser.add_argument("--fixture",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="MicaRun 视频 ") as data:
        fixture = args.fixture.resolve() if args.fixture else Path(data)
        if not args.fixture:
            generate(fixture)
        check(args.app.resolve() / "Contents/Resources/engine",Path(data),fixture)
