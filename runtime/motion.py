"""One short-lived MLX process per video stage. The parent owns the checkpoint."""
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
from micarun.motion_spec import MODEL, PROFILES, stage, validate_motion


def report(event, **values):
    print(json.dumps(dict(event=event, **values)), file=channel, flush=True)


def supervise(parent):
    while os.getppid() == parent:
        time.sleep(.25)
    os._exit(1)


def main():
    import mlx.core as mx
    mx.set_cache_limit(128*1024**2)
    request = json.loads(sys.stdin.buffer.readline(24000))
    config = validate_motion(request["args"])
    folder, work = Path(request["folder"]), Path(request["checkpoint"])
    width, height, frames, _, _ = PROFILES[config["profile"]]
    shape = (1,16,1+(frames-1)//4,height//8,width//8)
    cursor = request["cursor"]
    phase = stage(cursor)

    def file(index):
        return work / f"state-{index}.safetensors"

    def restore(index, expected):
        data = mx.load(str(file(index)))["data"]
        if data.shape != expected or not mx.all(mx.isfinite(data)).item():
            raise ValueError("invalid checkpoint")
        return data

    def save(data):
        if not mx.all(mx.isfinite(data)).item():
            raise ValueError("non-finite model output")
        part = work / "pending.safetensors"
        mx.save_safetensors(str(part), {"data": data})
        # Ack after atomic rename. An interrupted write never replaces a good state.
        part.replace(file(cursor+1))
        report("saved", cursor=cursor+1, peak=mx.get_peak_memory(),
               digest=hashlib.sha256(file(cursor+1).read_bytes()).hexdigest())

    def progress(done, total):
        report("progress", cursor=cursor, current=done, total=total)

    if phase == 0:
        from micarun.wan import encode
        save(encode(folder, config["prompt"], progress))
    elif phase == 1:
        from micarun.wan import Denoiser, noise
        model = Denoiser(folder, restore(1, (1,512,4096)), shape, config["model"])
        seed = config["seed"]
        z = noise(seed,0,shape) if cursor == 1 else restore(cursor, shape)
        while cursor <= 3:
            if cursor == 3 and config["model"] == MODEL:
                report("select", cursor=cursor)
                bits = json.loads(sys.stdin.buffer.readline(128))["bits"]
                if bits == 6:
                    report("precision", change=model.reduce_tail())
                elif bits != 8:
                    raise ValueError("unsupported denoiser precision")
            z = model.step(z,seed,cursor-1,progress)
            save(z)
            cursor += 1
    elif phase == 2:
        from micarun.wan_decoder import Decoder
        decoder = Decoder(folder)
        with (work/"pending.rgb").open("wb") as output:
            decoder.decode(restore(4, shape), output, progress)
        if (work/"pending.rgb").stat().st_size != width*height*frames*3:
            raise ValueError("frame count mismatch")
        (work/"pending.rgb").replace(work/"frames.rgb")
        report("saved", cursor=5, peak=mx.get_peak_memory())
    else:
        raise ValueError("invalid phase")


if __name__ == "__main__":
    channel, sys.stdout = sys.stdout, sys.stderr
    threading.Thread(target=supervise, args=(int(sys.argv[1]),), daemon=True).start()
    try:
        main()
    except Exception:
        if os.environ.get("MICA_DIAGNOSTICS") == "1":
            traceback.print_exc()
        report("error")
        sys.exit(1)
