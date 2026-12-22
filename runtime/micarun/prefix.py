"""Exact, chunk-aligned KV reuse across turns, separate from interruption checkpoints."""
from array import array
from copy import copy
from dataclasses import dataclass
import hashlib
import json
import os
import time
import traceback

from .prefix_store import Disk, MAX_ENTRY

STEP = 256
MEMORY_TTL = 120
# Require evidence of real reuse and a non-trivial amount of prefill work.
# This guard is an opt-in I/O policy, not a promise of faster cold loads.
MIN_ADAPTIVE_MS = 120
OPTIONAL_ERRORS = (AttributeError, TypeError, KeyError, ValueError, IndexError, OSError,
                   RecursionError, RuntimeError, OverflowError, NotImplementedError)


def trace():
    if os.getenv("MICA_DIAGNOSTICS") == "1":
        traceback.print_exc()


def prefix_keys(scope, model_id, tokens):
    """Hash token IDs, never raw strings. Leave at least one token to compute logits."""
    h = hashlib.sha256(json.dumps([scope, model_id]).encode())
    keys = {}
    for stop in range(STEP, len(tokens), STEP):
        h.update(array("I", tokens[stop-STEP:stop]).tobytes())
        keys[h.hexdigest()] = stop
    return keys


def layout(layers):
    # Exact classes only. Never instantiate a class from a file or load pickle.
    from mlx_lm.models.cache import KVCache, RotatingKVCache
    if not layers or any(type(c) not in (KVCache, RotatingKVCache) for c in layers):
        return None
    return [(c.keep, c.max_size) if type(c) is RotatingKVCache else None for c in layers]


@dataclass
class Snapshot:
    key: str
    offset: int
    tensors: dict
    scalars: list
    size: int
    expires: float
    persisted: bool = False
    prefill_ms: float = 0

    def worth_writing(self):
        return self.offset >= 2 * STEP and self.prefill_ms >= MIN_ADAPTIVE_MS

    @classmethod
    def freeze(cls, key, layers, offset, limit):
        import mlx.core as mx
        size = sum(c.nbytes for c in layers)
        if not 0 < size < limit or any(c.offset != offset for c in layers):
            return None
        tensors, scalars = {}, []
        for i, c in enumerate(layers):
            keys, values, *params = c.state
            # MLX slice updates replace array descriptors. Retain the exact
            # prefill view independently of subsequent decode/lookahead.
            tensors[f"k{i}"], tensors[f"v{i}"] = keys[:], values[:]
            scalars.append(params)
        mx.eval(list(tensors.values()))
        snap = cls(key, offset, tensors, scalars, size, time.monotonic()+MEMORY_TTL)
        snap.validate(layout(layers), limit)
        return snap

    def validate(self, kinds, limit):
        import mlx.core as mx
        if (not kinds or len(self.scalars) != len(kinds) or len(self.tensors) != 2 * len(kinds)
                or not 0 < self.size < limit):
            raise ValueError("Unsupported KV cache layout")
        for i, (params, kind) in enumerate(zip(self.scalars, kinds)):
            k, v = self.tensors[f"k{i}"], self.tensors[f"v{i}"]
            n = self.offset
            if (not isinstance(params, list) or not all(type(x) is int for x in params)
                    or k.ndim != 4 or v.ndim != 4 or k.shape[0] != 1 or k.shape[:3] != v.shape[:3]
                    or min(*k.shape, v.shape[-1]) <= 0 or k.dtype != v.dtype
                    or k.dtype not in (mx.float16, mx.bfloat16, mx.float32)):
                raise ValueError("Invalid KV dimensions")
            if kind is None:
                if params != [n] or k.shape[2] != n:
                    raise ValueError("Unexpected KV offset")
            elif (params != [n, *kind, k.shape[2]] or
                  not min(kind[1], n) <= k.shape[2] <= min(n, kind[1]+STEP-1)):
                raise ValueError("Unexpected rotating KV position")

    def restore(self, layers):
        # Keep the caller's empty cache until every layer is ready. An
        # optional restore failure must still allow a full prompt prefill.
        staged = [copy(c) for c in layers]
        for i, c in enumerate(staged):
            c.state = (self.tensors[f"k{i}"][:], self.tensors[f"v{i}"][:], *self.scalars[i])
        layers[:] = staged

    def write(self, f):
        import mlx.core as mx
        mx.save_safetensors(f, self.tensors, {"key":self.key, "scalars":json.dumps(self.scalars)})

    @classmethod
    def load(cls, f, n, key, kinds, limit):
        import mlx.core as mx
        total = os.fstat(f.fileno()).st_size
        header = int.from_bytes(f.read(8), "little")
        if not 2 < header < min(total, 256*1024) or total - header - 8 >= limit:
            raise ValueError("Invalid KV file")
        f.seek(0)
        tensors, meta = mx.load(f, format="safetensors", return_metadata=True)
        if meta["key"] != key:
            raise ValueError("Wrong prefix")
        snap = cls(key, n, tensors, json.loads(meta["scalars"]), sum(x.nbytes for x in tensors.values()),
                   time.monotonic()+MEMORY_TTL, persisted=True)
        snap.validate(kinds, limit)
        mx.eval(list(tensors.values()))
        return snap


class PrefixCache:
    """One bounded RAM snapshot per worker. A new turn only reuses its own scope."""
    def __init__(self):
        self.saved = None

    def expire(self):
        if self.saved and self.saved.expires <= time.monotonic():
            self.saved = None

    def begin(self, config, tokens, layers):
        self.expire()
        if self.saved and config and self.saved.size >= config["budget"]:
            self.saved = None
        turn = Turn(self)
        if config and len(tokens) > STEP:
            try:
                turn.start(config, tokens, layers)
            except OPTIONAL_ERRORS:
                trace()
                self.saved = None
                return Turn(self)
        return turn


class Turn:
    def __init__(self, bank):
        self.bank = bank
        self.key = self.disk = self.capture = None
        self.source = "none"
        self.adaptive = False
        self.restored_ms = 0
        self.offset = self.stop = self.read_ms = self.write_ms = 0

    def start(self, config, tokens, layers):
        kinds = layout(layers)
        if not kinds:
            return
        self.limit = min(config["budget"], MAX_ENTRY)
        keys = self.keys = prefix_keys(config["scope"], config["model"], tokens)
        self.key = next(reversed(keys))
        self.stop = keys[self.key]
        self.adaptive = config.get("adaptive", False)
        if config.get("directory") and (not self.adaptive or self.stop >= 2 * STEP):
            self.disk = Disk(config["directory"])
        snap = self.bank.saved
        # Evict a stale prefix before restoring or allocating a new one.
        # In particular, two clients with disjoint scopes never pin two
        # snapshots while a fresh prompt is being evaluated.
        self.bank.saved = None
        if snap and snap.key in keys and snap.offset == keys[snap.key] and snap.size < self.limit:
            snap.validate(kinds, self.limit)
            self.source = "memory"
            if self.adaptive and not snap.persisted and snap.worth_writing():
                # Promote only the observed shared prefix, never the new tail.
                # Don't pin two snapshots while the answer is generated.
                self.key = None
        elif self.disk:
            del snap
            started = time.monotonic()
            snap = self.disk.read(keys, lambda f, n, k: Snapshot.load(f, n, k, kinds, self.limit))
            self.read_ms = round(1000*(time.monotonic()-started), 2)
            if not snap:
                return
            self.source = "ssd"
        else:
            return
        snap.restore(layers)
        self.offset = snap.offset
        self.restored_ms = snap.prefill_ms
        self.capture = snap

    def progress(self, count, total, layers):
        try:
            self._progress(count, total, layers)
        except OPTIONAL_ERRORS:
            # Cache accounting is best-effort. Keep the live KV for decoding.
            self.key = None
            trace()

    def _progress(self, count, total, layers):
        # The final callback follows speculative lookahead, so never snapshot it.
        if self.key and count == STEP and count < total and not self.offset:
            # Large GQA models can exceed the per-entry ceiling well before the
            # last chunk. Choose a smaller usable prefix from the actual layout.
            block = sum(c.nbytes for c in layers)
            steps = (self.limit-1) // max(1, block)
            if not steps:
                self.key = None
            elif steps*STEP < self.stop:
                self.stop = steps*STEP
                self.key = next(k for k,n in self.keys.items() if n == self.stop)
        elif self.key and self.offset and self.capture and count == STEP and count < total:
            # Grow only if the new aligned boundary can still fit.
            block = sum(c.nbytes for c in layers)
            if block >= self.limit:
                self.key = None
            else:
                steps = ((self.limit-1)*(self.offset+STEP)//block)//STEP
                if steps*STEP < self.stop:
                    self.stop = steps*STEP
                    self.key = next(k for k,n in self.keys.items() if n == self.stop)
        if self.key and 0 < count < total and count + self.offset == self.stop:
            try:
                self.capture = Snapshot.freeze(self.key, layers, self.stop, self.limit) or self.capture
            except OPTIONAL_ERRORS:
                trace()

    def finish(self, save, prefill_ms=None, prompt_tokens=0):
        snap = self.capture if save else None
        decision = None
        if snap:
            self.bank.saved = snap
            if self.adaptive:
                if snap.offset > self.offset and prefill_ms and prompt_tokens > self.offset:
                    # During a growing conversation the worker only prefills
                    # the suffix. Preserve observed cost without counting the
                    # reused prefix twice or charging the final partial chunk.
                    fraction = (snap.offset - self.offset) / (prompt_tokens - self.offset)
                    snap.prefill_ms = self.restored_ms + prefill_ms * fraction
                if snap.persisted:
                    decision = "cached"
                elif snap.offset < 2 * STEP:
                    decision = "shortPrefix"
                elif not self.offset or self.offset != snap.offset:
                    decision = "firstUse"
                elif not snap.worth_writing():
                    decision = "cheapPrefill"
                else:
                    decision = "promote"
            if self.disk and not snap.persisted and (not self.adaptive or decision == "promote"):
                started = time.monotonic()
                try:
                    snap.persisted = self.disk.write(snap.key, snap.size, snap.write)
                except OPTIONAL_ERRORS:
                    trace()
                self.write_ms = round(1000*(time.monotonic()-started), 2)
                if self.adaptive:
                    decision = "stored" if snap.persisted else "unavailable"
        return dict(prefixTokens=self.offset, cacheSource=self.source, diskReadMs=self.read_ms,
                    **({"diskDecision":decision} if decision else {}),
                    diskWriteMs=self.write_ms, savedPrefixTokens=snap.offset if snap else 0,
                    prefixBytes=snap.size if snap else 0, diskSaved=bool(snap and snap.persisted))
