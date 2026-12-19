"""Layer selection and control policy. Only workers import MLX."""
import os
from pathlib import Path
import time

from .machine import MIB

ELASTIC_ID = "qwen36-35b-p14"
NINE = "qwen35-9b-8bit"
DENSE = frozenset({NINE, "qwen3-06-4bit", "qwen3-06-8bit", "qwen3-4b-instruct"})
RESTORE_DELAY = 4.0
# Generated with tools/calibrate_layers.py on independent calibration text.
ORDER = {
    NINE: [25, 29, 28, 24, 27, 23, 13, 15, 21, 3, 26, 20, 17, 4, 2, 19, 14, 16, 22, 12, 11, 9, 10, 7, 5, 18, 8, 6],
    "qwen3-4b-instruct": [32, 30, 20, 31, 26, 27, 25, 29, 24, 23, 33, 28, 21, 19, 15, 18, 17, 7, 13, 3, 16, 5, 14, 8, 12, 22, 11, 10, 4, 9, 6, 2],
    "qwen3-06-8bit": [24, 23, 25, 14, 13, 15, 12, 11, 22, 17, 20, 21, 18, 16, 8, 10, 9, 19, 6, 7, 5, 3, 4, 2],
    "qwen3-06-4bit": [14, 13, 23, 12, 24, 15, 17, 11, 25, 18, 22, 7, 9, 10, 20, 8, 21, 19, 16, 6, 4, 5, 3, 2],
}
# Protect the 0.6B 4-bit assistant under normal settings. Its limited memory
# savings did not justify the measured decline on both languages.
COUNTS = {"qwen3-4b-instruct": (0, 6, 18), "qwen3-06-8bit": (0, 8, 14),
          "qwen3-06-4bit": (0, 4, 8), NINE: (0, 8, 24)}


def protected_order(count):
    """Prefer MLPs near the middle. Protect at least one block at either end."""
    return sorted(range(1, count-1), key=lambda i: (abs(i-(count-1)*.5), i))


def policy(job, pressure, free, now):
    """A downgrade is prompt, an upgrade needs sustained headroom."""
    if not job.adaptive or job.yield_requested.is_set():
        return
    p14 = job.args["model"] == ELASTIC_ID
    restore = 3500 if job.args["model"] == NINE else (3000 if p14 else 2500)
    if pressure == "warning" or free is not None and free < 1400*MIB:
        job.relaxed_since = 0
        # Under very low headroom do not attempt a temporary projection copy.
        if free is not None and free < 512*MIB:
            job.yield_requested.set()
            return
        severe = free is not None and free < 960*MIB
        job.target = max(job.target,2 if job.deep or (p14 and severe) else 1)
    elif pressure == "normal" and free is not None and free > restore*MIB:
        job.relaxed_since = job.relaxed_since or now
        if now - job.relaxed_since >= RESTORE_DELAY:
            job.target = 0
    else:
        job.relaxed_since = 0


class Dense:
    """Swap one projection at a time. Never derive restored weights from a lower bit depth."""
    def __init__(self, model, folder):
        self.key = Path(folder).name
        self.paths = tuple(sorted(Path(folder).glob("model*.safetensors")))
        self.prefix = "language_model." if self.key == NINE else ""
        self.version = self.signature()
        self.layers = model.layers
        self.order = ORDER[self.key]
        if sorted(self.order) != list(range(2,len(self.layers)-2)):
            raise ValueError("Calibrated layers do not match this model")
        self.original = self.layers[0].mlp.gate_proj.bits
        self.low = {8: 4, 4: 3}[self.original]
        self.reduced = set()
        self.level = 0

    def signature(self):
        if not self.paths or any(path.is_symlink() for path in self.paths):
            raise ValueError("Invalid shard")
        return tuple((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
                     for s in (os.stat(path, follow_symlinks=False) for path in self.paths))

    def apply(self, level):
        import mlx.core as mx
        if self.signature() != self.version:
            raise ValueError("Weights changed")
        count = len(self.layers)
        target = set(self.order[:COUNTS[self.key][level]])
        # MLX maps safetensors lazily. Evaluate only the selected original projections.
        source = {}
        if self.reduced - target:
            for path in self.paths:
                source.update(mx.load(str(path)))
        for i in sorted(self.reduced ^ target):
            for field in ("gate_proj", "up_proj", "down_proj"):
                mod = getattr(self.layers[i].mlp, field)
                if mod.mode != "affine" or mod.group_size != 64:
                    raise ValueError("Unexpected weight encoding")
                if i in target:
                    if mod.bits != self.original:
                        raise ValueError("Would compound quantization error")
                    arrays = mx.quantize(mx.dequantize(
                        mod.weight, mod.scales, mod.biases, group_size=64, bits=self.original
                    ), group_size=64, bits=self.low)
                    bits = self.low
                else:
                    prefix = self.prefix + f"model.layers.{i}.mlp.{field}."
                    arrays = tuple(source[prefix+k] for k in ("weight", "scales", "biases"))
                    bits = self.original
                mx.eval(*arrays)
                mod.weight, mod.scales, mod.biases = arrays
                mod.bits = bits
            if i in target:
                self.reduced.add(i)
            else:
                self.reduced.remove(i)
            mx.clear_cache()
        self.level = level
        return {"layers": sorted(self.reduced), "layerCount": count,
                "bits": self.low if self.reduced else self.original,
                "baseBits": self.original, "scope": "mlp"}


def switch(adapter, level):
    """Caller has closed all generators and synchronized the generation stream."""
    import mlx.core as mx
    start = time.monotonic()
    mx.synchronize()
    mx.clear_cache()
    before = mx.get_active_memory()
    desc = adapter.apply(level)
    mx.synchronize()
    mx.clear_cache()
    return dict(desc, level=level, before=before, after=mx.get_active_memory(),
                elapsedMs=round((time.monotonic()-start)*1000))
