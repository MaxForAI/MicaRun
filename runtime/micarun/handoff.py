"""A single-use, local-only KV checkpoint. No prompt matching across requests."""
import time

MAX_BYTES = 192 * 1024**2
LIFETIME = 30


class PrefillInterrupted(Exception):
    """Exit only after MLX has evaluated a complete chunk."""


def replay_plan(ids, prompt_length, offset):
    """Keep prompt prefill and the original single-token decode boundary.

    Batched prompt+answer evaluation can change near-tied logits at 4 bits.
    With partial KV, feed the first unconsumed token and force just the
    remaining committed answers. Never re-sample them or stream them twice.
    """
    boundary = max(prompt_length, offset + 1)
    return ids[offset:boundary], ids[boundary:]


class Checkpoint:
    def __init__(self):
        self.clear()

    def clear(self):
        self.owner = self.layers = self.ids = self.level = None
        self.bits = None
        self.expires = 0

    def expire(self):
        if self.owner and time.monotonic() >= self.expires:
            self.clear()

    def save(self, key, ids, level, layers, allowance, *, bits=16):
        """Keep one prompt ID for the next sample, removing MLX's lookahead.

        Recurrent layers, inconsistent offsets, wrapped sliding windows and
        oversized allocations fall back to deterministic prompt reconstruction.
        """
        self.clear()
        if not key or not layers or allowance <= 0 or len(ids) < 2 or bits not in (8,16):
            return 0
        try:
            sizes = [layer.nbytes for layer in layers]
            if any(type(n) != int or n <= 0 for n in sizes) or sum(sizes) > min(allowance, MAX_BYTES):
                return 0
            offset = layers[0].offset
            if (type(offset) is not int or not 0 < offset <= len(ids) or
                    not all(c.offset == offset and c.is_trimmable() for c in layers)):
                return 0
            if offset == len(ids):
                if not all(c.trim(1) == 1 and c.offset == offset - 1 for c in layers):
                    return 0
                offset -= 1
        except (AttributeError, ValueError, TypeError, NotImplementedError, RuntimeError):
            return 0
        self.owner, self.ids, self.level = key, tuple(ids[:offset]), level
        self.layers, self.bits = layers, bits
        self.expires = time.monotonic() + LIFETIME
        return offset

    def take(self, key, ids, level, *, bits=16):
        self.expire()
        if not self.owner or key != self.owner:
            return None, 0
        saved, n = self.layers, len(self.ids)
        valid = (self.level == level and self.bits == bits and n < len(ids) and self.ids == tuple(ids[:n])
                 and all(c.offset == n for c in saved))
        self.clear()
        return (saved, n) if valid else (None, 0)
