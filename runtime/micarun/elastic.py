"""Pressure policy. MLX is loaded only inside a text worker."""
import os
from pathlib import Path
import time

from .machine import MIB
from .capabilities import block_tag
from .repack import tensors

ELASTIC_ID = "qwen36-35b-p14"
RESTORE_DELAY = 4.0


def protected_order(count):
    return sorted(range(1, count-1), key=lambda i: (abs(i-(count-1)*.5), i))


def policy(job, pressure, free, now, *, budget_room=None, current=0):
    """A downgrade is prompt, an upgrade needs sustained headroom and reload space."""
    if job.yield_requested.is_set():
        return
    if budget_room is not None and budget_room < 0 and pressure == "normal":
        # The measured footprint exceeded its reservation. Retrying the same
        # plan indefinitely would churn workers. A smaller copy takes priority
        # in the controller before reaching this branch.
        job.budget_exhausted = True
        job.yield_requested.set()
        return
    if not job.adaptive:
        return
    minimum = max(512*MIB, job.swap_bytes)
    if (pressure == "normal" and budget_room is not None and budget_room < minimum
            and (free is None or free >= minimum)):
        # The admitted weights fit, but there isn't room for a temporary copy.
        # This is not OS pressure. Keep the current level and finish the turn.
        job.relaxed_since = 0
        job.target = current
        return
    # A budget is a ceiling, not a second measurement of system-wide free RAM.
    # Only actual pressure can justify lowering precision mid-response. Check
    # the runtime ceiling separately for enough temporary and restore space.
    restore = max(3000*MIB, job.restore_bytes + 1400*MIB)
    can_restore = budget_room is None or budget_room >= job.restore_bytes + minimum
    if pressure == "warning" or free is not None and free < 1400*MIB:
        job.relaxed_since = 0
        if ((free is not None and free < minimum) or
                (budget_room is not None and budget_room < minimum)):
            job.yield_requested.set()
            return
        severe = free is not None and free < 960*MIB
        job.target = max(job.target, 2 if job.deep or (job.planes and severe) else 1)
    elif pressure == "normal" and free is not None and free > restore and can_restore:
        job.relaxed_since = job.relaxed_since or now
        if now - job.relaxed_since >= RESTORE_DELAY:
            job.target = 0
    else:
        job.relaxed_since = 0


class FloatingProjection:
    """A replaceable *plain* nn.Linear slot, never a subclass or arbitrary module."""
    def __init__(self,parent,attribute):
        self.parent=parent
        self.attribute=attribute

    @property
    def current(self):
        return self.parent[self.attribute]

    @property
    def bits(self):
        return getattr(self.current,"bits",16)

    @property
    def weight(self):
        return self.current.weight

    def replace(self,value):
        self.parent[self.attribute]=value

    def restore(self,weight):
        import mlx.nn as nn
        before=self.current
        linear=nn.Linear(weight.shape[1],weight.shape[0],bias=False)
        linear.weight=weight
        if "bias" in before:
            linear.bias=before.bias
        self.replace(linear)


class Dense:
    """Match live, ordinary linear projections to their original read-only tensors.

    Never change an output head, embedding, norm, attention, recurrent state,
    expert/router or an ambiguous alias. A restored projection always comes from
    the authenticated source shard, never by expanding its low-bit approximation.
    """
    def __init__(self, model, folder):
        import mlx.nn as nn
        self.paths = tuple(sorted(Path(folder).glob("model*.safetensors")))
        self.version = self.signature()
        self.layers = model.layers
        self.model = model
        table = {}
        for file in self.paths:
            for name,entry in tensors(file):
                if name in table:
                    raise ValueError("Duplicate source tensor")
                table[name] = entry
        disk = {}
        for key in table:
            if key.endswith(".weight"):
                tag=block_tag(key[:-7])
                if tag:
                    disk.setdefault(tag,[]).append(key[:-6])
        self.blocks = {}
        self.savings = {}
        self.workspace = 0
        seen = set()
        modules=dict(model.named_modules())
        for name,mod in modules.items():
            tag = block_tag(name)
            if not tag or not 2 <= tag[0] < len(self.layers)-2:
                continue
            if type(mod) is nn.Linear:
                if len(disk.get(tag,()))!=1 or id(mod) in seen:
                    raise ValueError("Ambiguous floating-point module")
                key=disk[tag][0]+"weight"
                path,_,length,dtype,shape=table[key]
                if (len(shape)!=2 or shape[1]%64 or dtype not in ("BF16","F16")
                        or shape!=list(mod.weight.shape) or length!=mod.weight.nbytes):
                    continue
                parent,attr=name.rsplit(".",1)
                slot=FloatingProjection(modules[parent],attr)
                if slot.current is not mod:
                    raise ValueError("Transformed linear projection")
                self.workspace=max(self.workspace,length*2)
                self.blocks.setdefault(tag[0],[]).append((slot,((path,key),)))
                seen.add(id(mod))
                continue
            if getattr(mod,"mode",None) != "affine" or getattr(mod,"bits",None) not in (4,6,8):
                continue
            group = mod.group_size
            if group not in (32,64,128) or len(disk.get(tag,())) != 1 or id(mod) in seen:
                raise ValueError("Unmatched MLX module")
            base = disk[tag][0]
            keys = tuple(base+field for field in ("weight","scales","biases"))
            arrays = (mod.weight,mod.scales,mod.biases)
            if (len(mod.weight.shape)!=2 or mod.weight.shape[-1]*32 != mod.scales.shape[-1]*group*mod.bits
                or any(list(x.shape)!=table[key][-1] or x.nbytes!=table[key][2] for key,x in zip(keys,arrays))):
                raise ValueError("Transformed or sharded projection")
            seen.add(id(mod))
            self.workspace = max(self.workspace, mod.scales.size * group * 4)
            self.blocks.setdefault(tag[0],[]).append((mod,tuple((table[k][0],k) for k in keys)))
        self.blocks = {i:items for i,items in self.blocks.items() if len(items) >= 2}
        widths = {m.bits for items in self.blocks.values() for m,_ in items}
        if len(widths) != 1 or len(self.blocks) < 2:
            raise ValueError("No unambiguous uniform feed-forward stack")
        self.original = widths.pop()
        self.low = {16:8,8:4,6:4,4:3}[self.original]
        for i,items in self.blocks.items():
            if self.original==16:
                # 8-bit codes plus a 16-bit scale and bias per 64 values.
                self.savings[i]=sum(m.weight.size//64*60 for m,_ in items)
            else:
                self.savings[i]=sum(m.weight.nbytes*(self.original-self.low)//self.original for m,_ in items)
        self.order = []
        self.counts = (0,0,0)
        self.reduced = set()
        self.level = 0

    def signature(self):
        if not self.paths or any(path.is_symlink() for path in self.paths):
            raise ValueError("Invalid shard")
        return tuple((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
                     for s in (os.stat(path, follow_symlinks=False) for path in self.paths))

    def verify_sources(self, checkpoint=None):
        """A loader can reorder tensors without changing shape, dtype or size.

        Only permit reversible swaps if the on-disk arrays exactly reproduce
        each live projection. Validate once per model+runtime calibration.
        """
        import mlx.core as mx
        shards={}
        for items in self.blocks.values():
            if checkpoint:
                checkpoint()
            for mod,refs in items:
                live=(mod.weight,) if isinstance(mod,FloatingProjection) else (mod.weight,mod.scales,mod.biases)
                for array,(file,key) in zip(live,refs):
                    if file not in shards:
                        shards[file]=mx.load(str(file))
                    # Drop each lazy source immediately after comparison. Never
                    # keep an evaluated duplicate of the full model.
                    disk=shards[file].pop(key)
                    if array.dtype!=disk.dtype or not mx.array_equal(array,disk).item():
                        raise ValueError("Loader transformed the source")
                    del disk
            mx.clear_cache()
        if self.signature()!=self.version:
            raise ValueError("Weights changed during calibration")

    @staticmethod
    def snapshot(mod):
        if isinstance(mod,FloatingProjection):
            return mod.current
        return mod.weight,mod.scales,mod.biases,mod.bits

    @staticmethod
    def reset(mod,previous):
        if isinstance(mod,FloatingProjection):
            mod.replace(previous)
        else:
            mod.weight,mod.scales,mod.biases,mod.bits=previous

    def reduce(self, mod):
        import mlx.core as mx
        if mod.bits != self.original:
            raise ValueError("Would compound quantization error")
        if isinstance(mod,FloatingProjection):
            replacement=mod.current.to_quantized(group_size=64,bits=self.low)
            mx.eval(replacement.weight,replacement.scales,replacement.biases)
            mod.replace(replacement)
            return
        arrays = mx.quantize(mx.dequantize(
            mod.weight,mod.scales,mod.biases,group_size=mod.group_size,bits=self.original
        ),group_size=mod.group_size,bits=self.low)
        mx.eval(*arrays)
        mod.weight,mod.scales,mod.biases = arrays
        mod.bits = self.low

    def apply(self, level):
        import mlx.core as mx
        if self.signature() != self.version:
            raise ValueError("Weights changed")
        if self.counts[level] == 0:
            level = 0
        target = set(self.order[:self.counts[level]])
        source = {}
        for i in sorted(self.reduced ^ target):
            # A reduction may be interrupted halfway through a multi-matrix
            # block. Mark it first so apply(0) restores every projection.
            if i in target:
                self.reduced.add(i)
            for mod,refs in self.blocks[i]:
                if i in target:
                    self.reduce(mod)
                else:
                    for file,key in refs:
                        if file not in source:
                            source[file] = mx.load(str(file))
                    arrays = tuple(source[file].pop(key) for file,key in refs)
                    mx.eval(*arrays)
                    if isinstance(mod,FloatingProjection):
                        mod.restore(arrays[0])
                    else:
                        mod.weight,mod.scales,mod.biases=arrays
                        mod.bits=self.original
            if i not in target:
                self.reduced.remove(i)
            mx.clear_cache()
        self.level = level
        return {"layers":sorted(self.reduced), "layerCount":len(self.layers),
                "bits":self.low if self.reduced else self.original,
                "baseBits":self.original,"scope":"mlp"}


def switch(adapter, level):
    import mlx.core as mx
    start = time.monotonic()
    mx.synchronize()
    mx.clear_cache()
    before = mx.get_active_memory()
    desc = adapter.apply(level)
    mx.synchronize()
    mx.clear_cache()
    return dict(desc, level=adapter.level, before=before, after=mx.get_active_memory(),
                elapsedMs=round((time.monotonic()-start)*1000))
