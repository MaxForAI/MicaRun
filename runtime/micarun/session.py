"""Small, capability-scoped inference surface independent of AppKit and HTTP.

A client has no access to the desktop control pipe, file exports or job journals.
Only the private owner may supply local media paths. All callbacks run under the
controller's re-entrant lock; writers enqueue frames without blocking admission.
"""
from collections import deque
import json
import uuid

from . import VERSION
from .engines import RunError
from .planner import ID_PATTERN
from .routing import SYSTEM, VOICES

PROTOCOL = 1
MAX_LINE = 512 * 1024
TERMINAL = ("failed", "cancelled", "done")
PUBLIC = frozenset(("chat", "tts", "observe"))
OWNER = PUBLIC | {"asr", "manage"}
PARAMS = {
    "chat": ("model", "messages", "maxTokens", "temperature"),
    "asr": ("model", "path", "language", "simplified"),
    "tts": ("model", "text", "voice", "rate", "instructions", "lightweight"),
}
# In particular never pass local file paths, recovery identifiers or calibration keys.
OUTPUT = frozenset(("event", "kind", "model", "bits", "waitMs", "label", "text", "pcm",
                    "offset", "rate", "message", "cold", "elapsedMs", "tokens", "tps",
                    "promptTokens", "visibleMs", "duration", "sampleRate", "finish",
                    "resumed", "cursor", "deferred", "cachedTokens", "reusedTokens",
                    "keptWorker", "precisionLevel", "changes", "activeBytes", "peakBytes",
                    "choice", "voice", "total", "reason"))


def check_id(value):
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise RunError("请求编号无效。")
    return value


def lines(reader):
    while True:
        raw = reader.readline(MAX_LINE + 1)
        if not raw:
            return
        if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
            raise RunError("消息过长或不完整。")
        try:
            msg = json.loads(raw.decode())
            if type(msg) is not dict:
                raise ValueError
            # Reject invalid surrogate pairs and non-finite numbers up front.
            json.dumps(msg, ensure_ascii=False, allow_nan=False).encode()
        except (ValueError, RecursionError, UnicodeError):
            raise RunError("消息格式无效。") from None
        yield msg


class Session:
    def __init__(self, control, client, send, scopes=OWNER, hub=None):
        self.control = control
        self.label, self.send, self.scopes = check_id(client), send, frozenset(scopes)
        self.hub = hub
        self.jobs = {}
        self.recent = deque(maxlen=1024)
        self.closed = False

    def inventory(self):
        c = self.control
        copies = c.bank.available() if c.bank else {}
        models = []
        for key in c.installed:
            row = c.engines.models[key]
            if row["kind"] not in self.scopes:
                continue
            if "manage" not in self.scopes and row["kind"] == "tts":
                continue  # Guests have only the standard macOS voices.
            bits = row.get("bits")
            levels = sorted({b for k, b in copies if k == key} | ({bits} if type(bits) is int else set()))
            models.append(dict(id=key, title=row["title"], kind=row["kind"], bits=levels,
                               context=row.get("context") or 0, bundled=bool(row.get("bundled")),
                               estimatedBytes=row["estimateMiB"] * 1024**2))
        if "tts" in self.scopes:
            models.append(dict(id=SYSTEM, title="macOS", kind="tts", bits=[],
                               context=0, bundled=True, estimatedBytes=0))
        return models

    def state(self, snap):
        own = set(self.jobs.values())
        visible = "observe" in self.scopes
        state = dict(workers=len(snap["workers"]), tasks=sum(t["id"] in own for t in snap["tasks"]),
                     idle=snap["idle"], pressure=snap["pressure"], warm=snap["warm"] if visible else "",
                     bits=snap["warmBits"] if visible else 0, cap=snap["cap"],
                     available=snap["available"] if visible else None,
                     footprint=sum(n or 0 for n in snap["footprints"].values()) if visible else None)
        if visible:
            state["active"] = len(snap["tasks"])
            state["clients"] = self.hub.usage(snap) if self.hub else []
        return state

    def ready(self):
        with self.control.condition:
            self.send(dict(event="ready", version=VERSION, protocol=PROTOCOL,
                           capabilities=sorted(self.scopes), models=self.inventory(),
                           state=self.state(self.control.snapshot())))

    def update(self, snap):
        if not self.closed and "observe" in self.scopes:
            self.send(dict(event="state", state=self.state(snap)))

    def close(self):
        with self.control.condition:
            if not self.closed:
                self.closed = True
                for internal in list(self.jobs.values()):
                    self.control.cancel(internal)
                self.jobs.clear()

    def handle(self, msg):
        with self.control.condition:
            if self.closed:
                return False
            request = None
            try:
                if msg.get("op") == "close":
                    self.close()
                    return False
                key = check_id(msg.get("id"))
                if key in self.recent or key in self.jobs:
                    raise RunError("请求编号重复。")
                request = key
                self.recent.append(key)
                self._handle(key, msg)
            except (RunError, TypeError, ValueError, OSError, RecursionError) as exc:
                self.send(dict(event="failed", id=request, message=(
                    str(exc) if isinstance(exc, RunError) else "无法完成请求，请检查参数。")))
            return True

    def _handle(self, key, msg):
        op = msg.get("op")
        c = self.control
        if op in ("status", "release"):
            if op == "release":
                if "manage" not in self.scopes:
                    raise RunError("当前连接无权释放其他应用的资源。")
                c.release_idle()
            self.send(dict(event="done", id=key, state=self.state(c.snapshot())))
            return
        if op == "cancel":
            target = self.jobs.get(check_id(msg.get("target")))
            self.send(dict(event="done", id=key, accepted=bool(target and c.cancel(target))))
            return
        if op in ("invite", "revoke") and self.hub and "manage" in self.scopes:
            self.send(dict(event="done", id=key, **self.hub.manage(op, msg)))
            return
        kind = "chat" if op == "warm" else msg.get("kind") if op == "plan" else op
        if kind not in PARAMS or kind not in self.scopes:
            raise RunError("不支持此操作或未授予权限。")
        raw = msg.get("args", {})
        if type(raw) is not dict:
            raise RunError("任务参数错误。")
        args = {k: raw[k] for k in PARAMS[kind] if k in raw}
        precision = raw.get("precision", "auto")
        if kind == "tts":
            if "manage" not in self.scopes and (args.get("model", SYSTEM) != SYSTEM or
                                                args.get("voice", "auto") not in VOICES):
                raise RunError("该连接只能使用标准系统声音。")
            args.update(stream=True, direct=True, retrySlowVoice=raw.get("retrySlowVoice") is True)
        if op == "warm":
            args.update(messages=[dict(role="user", content="…")], maxTokens=1)
        if op == "plan":
            d = c.forecast(kind, args, precision=precision)
            self.send(dict(event="done", id=key, plan=dict(action=d.action, reason=d.reason,
                           model=d.model, bits=d.bits, level=d.level, bytes=d.amount)))
            return
        if len(self.jobs) >= 12:
            raise RunError("当前连接的任务过多，请稍后再试。")
        internal = uuid.uuid4().hex
        self.jobs[key] = internal

        def sink(event):
            if self.closed or self.jobs.get(key) != internal:
                return
            if event["event"] in TERMINAL:
                self.jobs.pop(key, None)
            data = {k: v for k, v in event.items() if k in OUTPUT}
            if "precision" in event:
                data["precisionLevel"] = event["precision"]["level"]
            self.send(dict(data, id=key))

        try:
            c.submit(internal, kind, args, background=op == "warm" or msg.get("background") is True,
                     sink=sink, client=self.label, prepare=op == "warm", precision=precision)
        except Exception:
            self.jobs.pop(key, None)
            raise
