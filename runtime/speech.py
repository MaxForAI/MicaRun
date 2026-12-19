"""Offline MLX speech child. A single verified model, fresh per-request generation state."""
import os
import time

START = time.monotonic()

import json
from pathlib import Path
import sys
import threading
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
from micarun.routing import FISH, VOX, KOKORO, QWEN_TTS
from micarun.fish_decode import lightweight_layers, streamed_fish
from micarun.voice_decode import VoxDecoder, fish_text, vox_patches
from micarun.voice_load import prepare_loader


def monitor(parent):
    while os.getppid() == parent:
        time.sleep(.25)
    os._exit(1)


def send(event, **data):
    print(json.dumps(dict(event=event, **data)), file=channel, flush=True)


def chunks(network, name, request, text, limit):
    if name == KOKORO:
        yield from network.generate(text,request["voice"],request["rate"]/190)
    elif name == QWEN_TTS:
        from micarun.qwen_voice import generate
        yield from generate(network,text,request["voice"],limit)
    elif name == VOX:
        sequence = vox_patches(network, text, request["instructions"], limit,
                               steps=6 if request["lightweight"] else 10)
        yield from network.audio_vae.incremental(sequence)
    else:
        text = fish_text(text, request["instructions"])
        yield from streamed_fish(network, text, request["rate"]/190, limit)


def render(mx, np, network, request):
    model = request["model"]
    root = Path(request["checkpoint"])
    rate = int(network.sample_rate)
    if rate != {VOX:48000,FISH:44100,KOKORO:24000,QWEN_TTS:24000}[model]:
        raise ValueError("Unexpected sample rate")
    for index in range(request["cursor"], len(request["parts"])):
        send("reading", index=index)
        text = request["parts"][index]
        # Each segment has an independent seed for checkpoint replay.
        if mx:
            mx.random.seed(42)
        limit = min(1024, max(110, 40 + len(text)*(6 if model == FISH else 5)))
        samples = 0
        # The controller commits this file only after the final saved message.
        # On interruption it reads only the confirmed prefix; a retry overwrites it.
        with (root / f"{index}.pcm").open("wb") as audio:
            for wave in chunks(network, model, request, text, limit):
                signal = np.asarray(wave.astype(mx.float32) if mx else wave, dtype=np.float32).reshape(-1)
                if not signal.size or not np.isfinite(signal).all():
                    raise ValueError("Invalid audio segment")
                audio.write(np.rint(np.clip(signal, -1, 1) * 32767).astype("<i2").tobytes())
                samples += signal.size
                if samples > rate*120:
                    raise ValueError("Audio segment too long")
                if request["stream"]:
                    audio.flush()
                    send("chunk", index=index, samples=samples, rate=rate)
        if samples < rate*.03:
            raise ValueError("No speech generated")
        send("saved", index=index, samples=samples, rate=rate, peak=mx.get_peak_memory() if mx else 0)
        if mx:
            mx.clear_cache()
    if model == FISH:
        network.codec.reset_streaming_state()
    if mx:
        mx.clear_cache()


def main():
    # Imports overlap the parent's digest check. No weight path is supplied until
    # verification succeeds. Never let a backend look for remote files.
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TOKENIZERS_PARALLELISM="false")
    import numpy as np
    selected = sys.argv[2]
    if selected == KOKORO:
        from micarun.kokoro import Kokoro as load_model
        mx = None
    else:
        import mlx.core as mx
        if selected == QWEN_TTS:
            # This private serial worker has no process pool. The default tqdm
            # lock would start another process and leave a semaphore on cancel.
            from tqdm import tqdm
            tqdm.set_lock(threading.RLock())
            from micarun.qwen_voice import load_model
        else:
            load_model = prepare_loader(selected)
        mx.set_cache_limit(128*1024**2)
    imported = time.monotonic()
    network, loaded = None, None
    while packet := sys.stdin.buffer.readline(64*1024):
        request = json.loads(packet)
        model, folder = request["model"], Path(request["folder"])
        if model != selected or not folder.is_absolute() or not folder.is_dir():
            raise ValueError("Invalid verified model")
        warm = network is not None
        repack = model == FISH and request["lightweight"]
        weights_ms = conversion_ms = 0
        if not warm:
            before = time.monotonic()
            if mx:
                mx.set_memory_limit(VoxDecoder.memory_hint if model == VOX else 8192*1024**2)
            network = load_model(folder)
            weights_ms = round((time.monotonic()-before)*1000)
            if repack:
                send("converting")
                before = time.monotonic()
                lightweight_layers(network.model)
                conversion_ms = round((time.monotonic()-before)*1000)
            loaded = model, folder, repack
        elif loaded != (model, folder, repack):
            raise ValueError("Unverified model change")
        elif mx:
            mx.reset_peak_memory()
        send("ready", warm=warm, started=START, importsMs=0 if warm else round((imported-START)*1000),
             weightsMs=weights_ms, conversionMs=conversion_ms)
        render(mx, np, network, request)
        send("complete")


if __name__ == "__main__":
    channel, sys.stdout = sys.stdout, sys.stderr
    threading.Thread(target=monitor, args=(int(sys.argv[1]),), daemon=True).start()
    try:
        main()
    except Exception:
        if os.getenv("MICA_DIAGNOSTICS") == "1":
            traceback.print_exc()
        send("error")
        sys.exit(1)
