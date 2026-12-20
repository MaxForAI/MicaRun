"""Schema-guided decoding for a single MLX stream, using the active tokenizer.

A sampler may see one speculative step beyond the last committed ID. The
worker rebuilds this object from committed IDs after resuming or repacking.
"""
import time


class GuidedSampler:
    def __init__(self, sampler, tokenizer, pattern, stop, prefix):
        import regex
        self.inner = sampler
        self.tokenizer = tokenizer
        self.pattern = regex.compile(pattern)
        self.stop = min(stop)
        self.stops = set(stop)
        self.special = set(getattr(tokenizer,"all_special_ids",[]) or ())
        self.ids = list(prefix)
        self.done = False
        self.fallback = None
        self.prev = self.decode(self.ids) if self.ids else ""
        if self.prev:
            match = self.pattern.fullmatch(self.prev,partial=True,timeout=.04)
            self.done = bool(match and not match.partial)

    def decode(self, tokens):
        return self.tokenizer.decode(tokens, skip_special_tokens=False)

    def accept(self, token):
        if token in self.stops or token in self.special:
            return False
        try:
            current = self.decode([*self.ids,token])
        except (TypeError, ValueError, OverflowError, IndexError, KeyError):
            return False
        # A byte-level token may end part-way through a non-ASCII scalar.
        if not current or current==self.prev and not current.endswith("\ufffd"):
            return False
        candidate = current.rstrip("\ufffd")
        if len(current)-len(candidate)>3:
            return False
        match = self.pattern.fullmatch(candidate,partial=True,timeout=.04)
        if match is None:
            return False
        self.ids.append(token)
        self.prev = current
        self.done = not match.partial and candidate==current
        return True

    def extras(self):
        if self.fallback is None:
            alphabet = dict.fromkeys('{}[]":,.-_0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
                                     +self.pattern)
            self.fallback = list(dict.fromkeys(i for char in list(alphabet)[:512]
                for i in self.tokenizer.encode(char,add_special_tokens=False)))
        return self.fallback

    def __call__(self, logprobs):
        import mlx.core as mx
        def pick(token):
            return mx.array([token],dtype=mx.uint32)
        if self.done:
            return pick(self.stop)
        try:
            likely = self.inner(logprobs)
            if self.accept(int(likely.item())):
                return likely
            # Keep normal model preference for unconstrained spans. Only when
            # the proposed token fails, search its most likely alternatives.
            scores = logprobs[0]
            limit = min(96,scores.size)
            candidates = mx.argpartition(-scores,limit-1)[:limit]
            ids = candidates[mx.argsort(-scores[candidates])].tolist()
            deadline = time.monotonic()+.18
            for token in ids:
                if self.accept(token):
                    return pick(token)
                if time.monotonic()>deadline:
                    break
            alternatives = [i for i in self.extras() if 0<=i<scores.size]
            if alternatives:
                ids = mx.array(alternatives)
                for token in ids[mx.argsort(-scores[ids])].tolist():
                    if self.accept(token):
                        return pick(token)
                    if time.monotonic()>deadline:
                        break
        except TimeoutError:
            pass
        # Truncation is never a valid completion. The HTTP layer verifies
        # every field before publishing success, including after a timeout.
        self.done = True
        return pick(self.stop)
