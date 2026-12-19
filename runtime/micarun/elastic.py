"""Layer selection and control policy. Only workers import MLX."""
import os
from pathlib import Path
import time

from .machine import MIB

ELASTIC_ID = "qwen36-35b-p14"
DENSE = frozenset({"qwen3-06-4bit", "qwen3-06-8bit", "qwen3-4b-instruct"})
RESTORE_DELAY = 4.0


def protected_order(count):
    """Prefer MLPs near the middle. Protect at least one block at either end."""
    return sorted(range(1, count-1), key=lambda i: (abs(i-(count-1)*.5), i))


def policy(job, pressure, free, now):
    """A downgrade is prompt, an upgrade needs sustained headroom."""
    if not job.adaptive or job.yield_requested.is_set():
        return
    p14 = job.args["model"] == ELASTIC_ID
    if pressure == "warning" or free is not None and free < 1400*MIB:
        job.relaxed_since = 0
        # Under very low headroom do not attempt a temporary projection copy.
        if free is not None and free < 512*MIB:
            job.yield_requested.set()
            return
        job.target = 2 if p14 or (free is not None and free < 960*MIB) else 1
    elif pressure == "normal" and free is not None and free > (3000 if p14 else 2500)*MIB:
        job.relaxed_since = job.relaxed_since or now
        if now - job.relaxed_since >= RESTORE_DELAY:
            job.target = 0
    else:
        job.relaxed_since = 0


class Dense:
    """Swap one projection at a time. Never derive restored weights from a lower bit depth."""
    def __init__(self, model, folder):
        self.path = Path(folder) / "model.safetensors"
        self.version = self.signature()
        self.layers = model.layers
        self.original = self.layers[0].mlp.gate_proj.bits
        self.low = {8: 4, 4: 3}[self.original]
        self.reduced = set()
        self.level = 0

    def signature(self):
        s = os.stat(self.path, follow_symlinks=False)
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)

    def apply(self, level):
        import mlx.core as mx
        if self.signature() != self.version or self.path.is_symlink():
            raise ValueError("Weights changed")
        count = len(self.layers)
        target = set(protected_order(count)[:(0, count//2, count*3//4)[level]])
        # MLX maps safetensors lazily. Evaluate only the selected original projections.
        source = mx.load(str(self.path)) if self.reduced-target else {}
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
                    prefix = f"model.layers.{i}.mlp.{field}."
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
