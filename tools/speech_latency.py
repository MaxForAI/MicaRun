"""Time actual desktop protocol stages and verify every streamed sample against the export."""
import argparse
from array import array
import base64
import hashlib
import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import time
import wave

from routing_smoke import CN, EN, ROOT, VOX, FISH, WHISPER, mount, check_words, pcm
from smoke import Bridge, check_pid_gone
from micarun.catalog import read_catalog


class ResidentEvicted(Exception):
    """The scheduler released the voice before a paired warm trial."""


def gpu_percent():
    """One optional preflight observation, separate from the timed request."""
    try:
        data = subprocess.check_output(
            ["/usr/sbin/ioreg", "-r", "-c", "IOAccelerator", "-d", "1", "-a"],
            stderr=subprocess.DEVNULL, timeout=3)
        stats = (n.get("PerformanceStatistics", {}) for n in plistlib.loads(data))
        return max((s["Device Utilization %"] for s in stats if "Device Utilization %" in s),
                   default=None)
    except (OSError, ValueError, plistlib.InvalidFileException, subprocess.SubprocessError):
        return None


def compare_pcm(previous, current):
    """Compare the actual 16-bit exports. Do not align or trim different lengths."""
    if len(previous) != len(current):
        return {"sampleCountDelta": (len(current)-len(previous))//2}
    if previous == current:
        return dict(sampleCountDelta=0, differingSamples=0, peakDelta=0, rmsDelta=0)
    a, b = array("h",previous), array("h",current)
    changed = peak = error = 0
    for x, y in zip(a,b):
        if x != y:
            delta = abs(x-y)
            changed += 1
            peak = max(peak,delta)
            error += delta**2
    return dict(sampleCountDelta=0, differingSamples=changed, peakDelta=peak,
                rmsDelta=round((error/len(a))**0.5,5))


def measure(bridge, name, model, language, stream, *, text=None, style=None, lightweight=False):
    utterance = text or (CN if language == "zh" else EN)
    instructions = style if style is not None else (
        "自然、清晰的普通话" if language == "zh" else "A calm, clear English voice.")
    frames = bytearray()
    chunks, marks = [], {}
    offset = len(bridge.events)
    begun = time.monotonic()
    bridge.submit(name, "tts", model=model, text=utterance, instructions=instructions,
                  **({"lightweight": True} if lightweight else {}),
                  **({"stream": True} if stream else {}))
    rate = {VOX: 48000, FISH: 44100}[model]
    while True:
        item = bridge.wait(lambda e: e.get("id") == name, timeout=600)
        at = round((time.monotonic() - begun) * 1000)
        event = item["event"]
        if event == "started":
            marks["admission"] = at
        elif event == "stage":
            label = item["label"]
            if label.startswith("校验 "):
                marks["verify"] = at
            elif label.startswith("加载 "):
                marks["load"] = at
            elif label.startswith("合成语音"):
                marks.setdefault("generate", at)
        elif event == "audio":
            assert stream and item["rate"] == rate and item["offset"] == len(frames)//2
            block = base64.b64decode(item["pcm"], validate=True)
            assert 0 < len(block) <= 65536 and len(block)%2 == 0
            frames.extend(block)
            chunks.append([at, len(frames)//2])
        elif event == "done":
            marks["done"] = at
            break
        elif event not in ("queued", "stage"):
            raise AssertionError((event, item.get("message")))
    path = Path(item["path"])
    assert item["model"] == model and item["sampleRate"] == rate
    data = pcm(path.read_bytes())
    with wave.open(str(path),"rb") as f:
        raw = f.readframes(f.getnframes())
    if stream:
        assert len(chunks)>1 and chunks[0][0]<marks["done"] and frames==raw
    # Distinguish an early packet containing silence from one with speech.
    # Native little-endian signed 16-bit samples on Apple silicon. -50 dBFS.
    signal = next(i for i,v in enumerate(array("h",raw)) if abs(v) >= 104)
    result = dict(language=language, model=model, duration=data["duration"], marksMs=marks,
                  signalOffsetMs=round(signal*1000/rate),
                  signalAvailableMs=next((ms for ms,end in chunks if end>signal),at),
                  pcmSHA256=hashlib.sha256(raw).hexdigest(), firstPCMms=chunks[0][0] if stream else None,
                  chunks=chunks, totalMs=at, sampleRate=rate, peakMLXBytes=item.get("peak"))
    states = [e for e in bridge.events[offset:] if e["event"]=="state"]
    result.update(peakObservedBytes=max([0]+[(e["footprints"].get("tts") or 0) for e in states]),
                  pressures=sorted({e["pressure"] for e in states}), resumed=item.get("resumed",0))
    if "timing" in item:
        result["timing"] = item["timing"]
        assert bool(item["timing"].get("lightweight")) == lightweight
    if "generate" in marks:
        result["generateThroughDoneMs"] = at-marks["generate"]
        result["beforeGenerateMs"] = marks["generate"]
    print(name, model, language, at, "ms", len(chunks), "blocks",
          result.get("timing",marks), flush=True)
    return result, path


def normal(b, required, timeout, gpu_limit=None, resident=None):
    start = time.monotonic()
    report = start
    while True:
        # A status request publishes state, store, then API. Drain its trailing
        # events so periodic snapshots cannot build up behind each poll.
        begin = len(b.events)
        b.state()
        b.wait(lambda e:e["event"]=="api")
        state = next(e for e in reversed(b.events[begin:]) if e["event"]=="state")
        if resident and (state["workers"].get("tts") != resident or state["pressure"]!="normal"):
            raise ResidentEvicted(state["pressure"])
        gpu = None if gpu_limit is None else gpu_percent()
        if (state["pressure"]=="normal" and (state["available"] or 0) >= required
                and (gpu is None or gpu <= gpu_limit)):
            return round(time.monotonic()-start,3)
        if time.monotonic() >= report:
            print("Preflight",state["pressure"], (state["available"] or 0)//2**20,
                  "MiB available, need",required//2**20,"MiB, GPU",gpu,flush=True)
            report = time.monotonic()+30
        if time.monotonic()-start > timeout:
            raise RuntimeError("Preflight timeout waiting for memory or GPU headroom")
        time.sleep(2)


def run(args):
    model = args.pack.name
    assert model in (VOX,FISH)
    records = []
    pair_audio = {}
    ready = (read_catalog(ROOT/"resources/catalog.json")[model]["estimateMiB"]+384)*1024**2
    def save():
        if args.output:
            args.output.write_text(json.dumps(records,ensure_ascii=False,indent=2)+"\n")

    def session(app, schedule):
        engine = app.resolve()/"Contents/Resources/engine"
        with tempfile.TemporaryDirectory(prefix="MicaRun time ") as tmp:
            home = Path(tmp)
            if not args.fresh_import:
                mount(home,[args.pack.resolve()])
            b = Bridge(engine/"python/bin/python3.13",engine,home)
            try:
                if args.fresh_import:
                    before = time.monotonic()
                    b.send("importModel",model=model,folder=str(args.pack.resolve()))
                    event = b.wait(lambda e:e.get("name")==model and "result" in e,timeout=300)
                    assert event["result"]=="installed" and event["items"][model]=="managed"
                    import_ms = round((time.monotonic()-before)*1000)
                    print("Verified local import",model,import_ms,"ms",flush=True)
                assert model in b.state()["installed"]
                pid = None
                pending = []
                for trial,lang,mode in schedule:
                    name = f"voice-{trial}-{lang}-{mode}"
                    live = mode != "wav"
                    idle = 30 if mode in ("reuse","cold","warm") and not args.cold_only else 0
                    b.send("settings",idle=idle)
                    if not idle:
                        b.state(idle=idle,workers={})
                        if pid:
                            check_pid_gone(pid)
                            pid = None
                    else:
                        b.state(idle=idle)
                    # Waiting for the GPU on a resident trial would consume
                    # its 30-second idle window and invalidate that trial.
                    try:
                        wait = normal(b,0 if pid else ready,args.wait_memory,
                                      None if pid else args.max_gpu,pid if mode in ("warm","reuse") else None)
                    except ResidentEvicted:
                        if mode != "reuse" and not args.allow_eviction:
                            raise
                        pid = None
                        wait = normal(b,ready,args.wait_memory,args.max_gpu)
                    gpu = gpu_percent()
                    row, path = measure(b,name,model,lang,live,
                                        lightweight=args.lightweight or mode=="light")
                    row.update(round=trial,mode=mode,preflightSeconds=wait,preflightGPUPct=gpu)
                    if args.fresh_import:
                        row["importPackMs"] = import_ms
                        if live:
                            assert row["timing"]["verifiedCache"]
                    records.append(row)
                    pending.append((name,path,lang,row))
                    if args.baseline:
                        with wave.open(str(path),"rb") as f:
                            pair_audio[mode] = f.readframes(f.getnframes())
                    if mode in ("cold","warm","reload"):
                        if mode=="warm" and not row["timing"]["warm"]:
                            if not args.allow_eviction:
                                raise ResidentEvicted("worker changed before admission")
                            # Keep the second request and its ASR/PCM comparisons.
                            # It measures a pressure-induced reload, not a cache hit.
                            row["mode"] = "released"
                            pair_audio["released"] = pair_audio.pop("warm")
                            pid = None
                            print("Worker released before second request",trial,lang,flush=True)
                        assert row["timing"]["warm"] == (row["mode"]=="warm")
                        assert row["timing"]["verifiedCache"] == (mode!="cold" or args.fresh_import)
                    if idle:
                        b.send("status")
                        state = b.wait(lambda e:e["event"]=="state" and not e["tasks"])
                        now = state["workers"].get("tts")
                        if mode=="cold" and not now:
                            cause = (state.get("receipt") or {}).get("cause",state["pressure"])
                            if not args.allow_eviction:
                                raise ResidentEvicted(cause)
                            row["releaseCause"] = cause
                        if mode=="reuse" and not row["timing"]["warm"]:
                            pid = None
                        if now:
                            assert state["warmVoice"]==model and (not pid or pid==now),(pid,now)
                        pid = now
                    else:
                        b.state(workers={})
                    save()
                if pid:
                    b.send("settings",idle=0)
                    b.state(idle=0,workers={})
                    check_pid_gone(pid)
                for name,path,lang,row in pending:
                    b.submit("check-"+name,"asr",model=WHISPER,path=str(path),language=lang)
                    row["transcript"] = b.done("check-"+name)["text"]
                    print("ASR",name,row["transcript"],flush=True)
                    save()
                    check_words(row["transcript"],lang)
                assert not b.state()["workers"]
            finally:
                b.close()

    trials = [(trial,lang) for trial in range(1,args.rounds+1) for lang in args.languages]
    if args.mode == "compare":
        # Same controller and file identity, but always a fresh worker. Include
        # the Fish repack and real startup costs on every lightweight request.
        schedule = []
        for trial,lang in trials:
            order = ["standard","light"]
            if (trial+args.languages.index(lang))%2 == 0:
                order.reverse()
            schedule.extend((trial,lang,mode) for mode in order)
        session(args.app,schedule)
        return
    if not args.baseline:
        session(args.app,[(trial,lang,args.mode) for trial,lang in trials])
        return
    # Fresh controller on each side. Alternate the order independently for
    # each language. The new side also tests resident and verified-only reuse.
    for trial,lang in trials:
        pair_audio.clear()
        modes = ["cold"] if args.cold_only else ["cold","warm","reload"]
        pair = [(args.baseline,["wav"]), (args.app,modes)]
        if (trial+args.languages.index(lang))%2 == 0:
            pair.reverse()
        start = len(records)
        for attempt in range(3):
            try:
                for app,modes in pair:
                    session(app,[(trial,lang,mode) for mode in modes])
                break
            except ResidentEvicted as error:
                print("No warm worker, retrying complete pair", trial, lang, error, flush=True)
                del records[start:]
                pair_audio.clear()
                save()
                if attempt==2:
                    raise
                time.sleep(5)
        for row in records[start:]:
            row["retriesForResidentWorker"] = attempt
            if row["mode"] != "wav":
                row["vsBaselinePCM"] = compare_pcm(pair_audio["wav"], pair_audio[row["mode"]])
                assert pair_audio[row["mode"]] == pair_audio["cold"], row["mode"]
        save()


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--app",type=Path,default=ROOT/"dist/full/MicaRun.app")
    p.add_argument("--pack",type=Path,required=True)
    p.add_argument("--baseline",type=Path,help="Comparison app returning whole WAV files")
    p.add_argument("--cold-only",action="store_true",
                   help="Pair WAV with fresh streamed requests only, including during memory pressure")
    p.add_argument("--allow-eviction",action="store_true",
                   help="Keep every pair and label an unplanned second load as released instead of warm")
    p.add_argument("--fresh-import",action="store_true",
                   help="Import each pack through the app first, timing installation separately")
    p.add_argument("--lightweight",action="store_true",
                   help="Run the opt-in lightweight mode on the current version only")
    p.add_argument("--output",type=Path)
    p.add_argument("--mode",choices=["wav","stream","reuse","compare"],default="stream",
                   help="compare alternates fresh standard and lightweight workers in one session")
    p.add_argument("--rounds",type=int,choices=range(1,11),default=3)
    p.add_argument("--languages",choices=["zh","en"],nargs="+",default=["zh","en"])
    p.add_argument("--wait-memory",type=int,default=900)
    p.add_argument("--max-gpu",type=int,choices=range(101),metavar="PERCENT",
                   help="Wait for this much GPU use or less before starting a new worker")
    args = p.parse_args()
    if args.mode=="compare" and (args.lightweight or args.baseline):
        p.error("--mode compare measures both modes on the current app only")
    if args.cold_only and not args.baseline:
        p.error("--cold-only requires --baseline")
    if args.allow_eviction and (args.cold_only or not args.baseline):
        p.error("--allow-eviction requires a baseline and a warm trial")
    if args.lightweight and args.baseline:
        p.error("Use --lightweight on the current app separately from standard waveform comparisons")
    run(args)
