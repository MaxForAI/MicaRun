"""A single offline MLX Audio worker. All output is private to the parent session."""
import json
import os
from pathlib import Path
import sys
import threading
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
from micarun.routing import FISH, VOX
from micarun.voice_decode import VoxDecoder, fish_text, prepare_fish_decoder


def monitor(parent):
    while os.getppid() == parent:
        time.sleep(.25)
    os._exit(1)


def send(event, **data):
    print(json.dumps(dict(event=event, **data)), file=channel, flush=True)


def main():
    request = json.loads(sys.stdin.buffer.readline(64*1024))
    model = request["model"]
    root = Path(request["checkpoint"])
    folder = Path(request["folder"])
    if model not in (VOX, FISH) or not folder.is_absolute() or not folder.is_dir():
        raise ValueError("invalid verified model")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HOME=str(root/"cache"), TOKENIZERS_PARALLELISM="false")
    import mlx.core as mx
    import numpy as np
    from mlx_audio.tts.utils import load_model
    mx.set_cache_limit(128*1024**2)
    mx.set_memory_limit(VoxDecoder.memory_hint if model == VOX else 8192*1024**2)
    network = load_model(folder, strict=True)
    params = dict(verbose=False)
    if model == VOX:
        network.audio_vae = VoxDecoder(network.audio_vae)
        params["instruct"] = request["instructions"] or None
    else:
        prepare_fish_decoder(network.codec)
        mx.clear_cache()
        # Keep the causal DAC state between windows within a sentence.
        params.update(speed=request["rate"] / 190, stream=True, streaming_interval=2.0)
    for index in range(request["cursor"], len(request["parts"])):
        send("reading", index=index)
        text = request["parts"][index]
        # Bound runaway generation per sentence. Seed each new segment so an
        # interrupted job can continue directly at its first uncommitted chunk.
        mx.random.seed(42)
        limit = min(1024, max(110, 40 + len(text)*(6 if model == FISH else 5)))
        if model == FISH:
            text = fish_text(text, request["instructions"])
        partial = root / "rendering.pcm"
        samples = rate = 0
        with partial.open("wb") as audio:
            for piece in network.generate(text=text, max_tokens=limit, **params):
                signal = np.asarray(piece.audio.astype(mx.float32)).reshape(-1)
                if not signal.size and samples and getattr(piece, "is_final_chunk", False):
                    continue
                if (signal.size == 0 or not np.isfinite(signal).all() or
                        (rate and rate != int(piece.sample_rate))):
                    raise ValueError("invalid audio segment")
                rate = int(piece.sample_rate)
                signal = np.clip(signal, -1, 1)
                audio.write(np.rint(signal * 32767).astype("<i2").tobytes())
                samples += signal.size
        if not rate or not .03 <= samples/rate <= 120:
            raise ValueError("invalid audio duration")
        partial.replace(root / f"{index}.pcm")
        send("saved", index=index, samples=samples, rate=rate, peak=mx.get_peak_memory())
        mx.clear_cache()


if __name__ == "__main__":
    channel, sys.stdout = sys.stdout, sys.stderr
    threading.Thread(target=monitor, args=(int(sys.argv[1]),), daemon=True).start()
    try:
        main()
    except Exception:
        if os.environ.get("MICA_DIAGNOSTICS") == "1":
            traceback.print_exc()
        send("error")
        sys.exit(1)
