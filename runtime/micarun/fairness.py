"""Admission budgets for one running host. Never include keys or prompts in telemetry."""
from collections import Counter
from dataclasses import dataclass

from .machine import MIB

# Leave three places for another caller and one for interactive work.
DEFAULT_PENDING = 16
AGE_SECONDS = 30
SLICE_SECONDS = 1.0
COOLDOWN = 8.0


def identity(client="", owner=None):
    if client:
        return ("native", client)
    return ("http", owner) if owner is not None else None


@dataclass(frozen=True)
class Limits:
    queued: int = DEFAULT_PENDING
    memory: int = 0

    @classmethod
    def parse(cls, options):
        queued = options.get("maxQueued", DEFAULT_PENDING)
        memory = options.get("memoryMiB")
        if (type(queued) is not int or not 1 <= queued <= DEFAULT_PENDING or
                memory is not None and (type(memory) is not int or not 64 <= memory <= 1_048_576)):
            raise ValueError("每个应用可排队 1 至 16 项，内存配额至少为 64 MiB。")
        return cls(queued, (memory or 0) * MIB)


class Accounts:
    """Under controller.condition. Only finite-lived SDK grants retain totals."""
    def __init__(self):
        self.grants = {}
        self.totals = {}
        self.http = Limits()

    def bind(self, name, limits=Limits()):
        who = identity(name)
        self.grants[who] = limits
        self.totals[who] = Counter()

    def forget(self, name):
        self.grants.pop(identity(name), None)
        self.totals.pop(identity(name), None)

    def limits(self, who):
        if who is None:
            return Limits(queued=0)
        return self.http if who[0] == "http" else self.grants.get(who, Limits())

    def memory(self, who, busy, footprints, *, excluding=None):
        ceiling = self.limits(who).memory
        if not ceiling:
            return 0, None
        used = sum(max(job.charge, footprints.get(lane) or 0)
                   for lane, job in busy.items()
                   if job is not excluding and getattr(job, "account", None) == who)
        return ceiling, max(0, ceiling - used)

    def full(self, who, queue):
        limit = self.limits(who).queued
        return bool(limit and sum(job.account == who for job in queue) >= limit)

    def start(self, job, now):
        # Never attach a previous session's statistics to a re-issued name.
        if job.ledger is not None:
            job.ledger["turns"] += 1
            job.ledger["waitMs"] += max(0, round((now - (job.requeued or job.created)) * 1000))
            job.ledger["slices"] += int(job.protected_until > now)

    def finish(self, job, event, data):
        if job.ledger is not None and event in ("done", "failed", "cancelled"):
            job.ledger[event] += 1
            if event == "done" and job.kind == "chat":
                tokens = data.get("tokens", job.cursor)
                if type(tokens) is int and tokens > 0:
                    job.ledger["outputTokens"] += tokens
            job.ledger["peakWorkerBytes"] = max(job.ledger["peakWorkerBytes"],
                                                 job.metrics.get("sampledPeakBytes", 0))

    def usage(self, who, queue, busy, footprints, now):
        limit = self.limits(who)
        pending = [t for t in queue if t.account == who]
        active = {k:t for k,t in busy.items() if t.account == who}
        stats = self.totals.get(who)
        fields = ("turns","waitMs","slices","done","failed","cancelled","outputTokens","peakWorkerBytes")
        return dict(active=len(active), queued=len(pending), reserved=sum(t.charge for t in active.values()),
                    maxQueued=limit.queued, memoryLimitBytes=limit.memory or None,
                    measuredBytes=sum(footprints.get(k) or 0 for k in active),
                    longestWaitMs=max((max(0,round((now-(t.requeued or t.created))*1000)) for t in pending), default=0),
                    **({k:stats[k] for k in fields} if stats is not None else {}))
