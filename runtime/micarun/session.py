"""Small, capability-scoped inference surface independent of AppKit and HTTP.

A client has no access to the desktop control pipe, file exports or job journals.
Only the private owner may supply local media paths. All callbacks run under the
controller's re-entrant lock; writers enqueue frames without blocking admission.
"""
from collections import deque
import json
import subprocess
import threading
import time
import uuid

from . import VERSION
from .kit_config import OWNER, PROTOCOL, RequestError
from .kit_library import OPERATIONS
from .kit_audio import Upload, speech_params, voices
from . import kit_jobs
from .engines import RunError
from .planner import ID_PATTERN, validate
from .routing import SYSTEM, VOICES, SYSTEM_MODELS

MAX_LINE = 512 * 1024
TERMINAL = ("failed", "cancelled", "done")
PARAMS = {
    "chat": ("model", "messages", "maxTokens", "temperature", "kvBits", "contextWindow", "overflow"),
    "asr": ("model", "path", "language", "simplified"),
    "tts": ("model", "text", "voice", "rate", "instructions", "lightweight"),
}
# In particular never pass local file paths, recovery identifiers or calibration keys.
OUTPUT = frozenset(("event", "kind", "model", "bits", "waitMs", "label", "text", "pcm",
                    "offset", "rate", "message", "cold", "elapsedMs", "tokens", "tps",
                    "promptTokens", "visibleMs", "duration", "sampleRate", "finish",
                    "resumed", "cursor", "deferred", "cachedTokens", "reusedTokens",
                    "keptWorker", "precisionLevel", "changes", "activeBytes", "peakBytes",
                    "choice", "voice", "total", "reason", "verifyMs", "loadMs", "context",
                    "maxOutputTokens", "cacheSource", "prefixTokens", "savedPrefixTokens", "prefixBytes",
                    "diskReadMs", "diskWriteMs", "diskSaved", "diskDecision", "percent", "engine","kvBits","compacted",
                    "compactedTurns","originalPromptTokens","estimatedTokens","rateScope", "diagnostics", "batchResults"))


def check_id(value):
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise RunError("请求编号无效。")
    return value


def lines(reader):
    while True:
        raw = reader.readline(MAX_LINE + 1)
        if not raw:
            return
        yield decode_line(raw)


def decode_line(raw):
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
    return msg


class Session:
    MAX_LIVE = 12

    def __init__(self, control, client, send, scopes=OWNER, hub=None):
        self.control = control
        self.label, self.send, self.scopes = check_id(client), send, frozenset(scopes)
        self.hub = hub
        self.voice_ids = None if "manage" in self.scopes else frozenset()
        self.jobs = {}
        self.measuring = None
        self.measure_cancel = threading.Event()
        self.shelf = self.job_reader = None
        self.upload = None
        self.recent = deque(maxlen=1024)
        self.closed = False
        self.aggregate = False
        self.expires_at = None
        self.memory_scope = uuid.uuid4().hex

    def inventory(self):
        c = self.control
        copies = c.bank.available() if c.bank else {}
        models = []
        for key in c.installed:
            row = c.engines.models[key]
            if row["kind"] not in self.scopes:
                continue
            if row["kind"] == "tts" and ("manage" not in self.scopes or
                                         self.hub and "neuralVoice" not in self.hub.components):
                continue  # Guests have only the standard macOS voices.
            bits = row.get("bits")
            levels = sorted({b for k, b in copies if k == key} | ({bits} if type(bits) is int and bits>0 else set()))
            models.append(dict(id=key, title=row["title"], kind=row["kind"], bits=levels,
                               context=row.get("context") or 0, bundled=bool(row.get("bundled")),
                               engine=row.get("engine"), trainedContext=row.get("trainedContext"),
                               kv8=bool(row.get("kv8")), quantization=row.get("quantization"),
                               estimatedBytes=row["estimateMiB"] * 1024**2))
        if "tts" in self.scopes:
            models.append(dict(id=SYSTEM, title="macOS", kind="tts", bits=[],
                               context=0, bundled=True, estimatedBytes=0))
        if "video" in self.scopes:
            from .planner import VIDEO_RESERVE
            models.extend(dict(id=name,title=title,kind=kind,bits=[],context=0,
                               bundled=True,estimatedBytes=VIDEO_RESERVE)
                          for name,(kind,title) in SYSTEM_MODELS.items() if kind=="video")
        return models

    def state(self, snap):
        own = set(self.jobs.values())
        visible = "observe" in self.scopes or self.aggregate
        state = dict(workers=len(snap["workers"]), tasks=sum(t["id"] in own for t in snap["tasks"]),
                     idle=snap["idle"], pressure=snap["pressure"], warm=snap["warm"] if visible else "",
                     bits=snap["warmBits"] if visible else 0, cap=snap["cap"],
                     available=snap["available"] if visible else None,
                     footprint=sum(n or 0 for n in snap["footprints"].values()) if visible else None)
        if self.hub:
            from .fairness import identity
            state["usage"] = dict(name=self.label,**self.control.accounts.usage(identity(self.label),
                                    self.control.queue,self.control.busy,snap.get("footprints",{}),time.monotonic()))
        if visible:
            state["active"] = len(snap["tasks"])
            if "chat" in self.scopes:
                state["foundationStatus"]=snap.get("foundationStatus")
            state["lastReleaseMs"]=(snap.get("receipt") or {}).get("elapsedMs")
            if state["warm"]:
                task = self.control.busy.get("chat")
                row = self.control.engines.models.get(state["warm"], {})
                report = row.get("calibration") or {}
                state["calibration"] = ("checking" if task and task.maintenance else
                                        "pending" if report.get("reason") in ("idle","interrupted")
                                        else report.get("status"))
            if "observe" in self.scopes:
                state["clients"] = self.hub.usage(snap) if self.hub else []
        return state

    def features(self):
        features = ["tasks","taskPlan"]
        if "chat" in self.scopes and hasattr(self.control.engines, "meter"):
            features.extend(["context","chatWindow","chatEngines","stageDiagnostics"])
            features.append("prefixCache")
            if "manage" in self.scopes:
                features.append("prepareChat")
                features.append("batchChat")
            if "manage" in self.scopes and getattr(self.control, "prefix_disk", None):
                features.append("ssdCache")
                features.append("adaptiveSSD")
        if "asr" in self.scopes:
            features.append("pcm16")
        if "tts" in self.scopes:
            features.append("voices")
            if "manage" in self.scopes:
                features.append("prepareSpeech")
                if self.hub and self.hub.data:
                    features.append("voicePresets")
                if self.hub and "neuralVoice" in self.hub.components:
                    features.append("prepareNeuralSpeech")
        if self.hub and "manage" in self.scopes:
            features.append("sharing")
            features.append("clientLimits")
            features.append("localAPI")
            if self.hub.data is not None:
                features.append("jobsPerKey")
            if "neuralVoice" in self.hub.components:
                features.append("neuralVoice")
            if self.hub.library:
                features.extend(sorted(OPERATIONS))
                features.append("comparePrecision")
                if self.control.bank:
                    features.extend(["precisionInfo","quantize","selectPrecision","removePrecision"])
        return features

    def ready(self, *, rejoined=False):
        with self.control.condition:
            self.send(dict(event="ready", version=VERSION, protocol=PROTOCOL,
                           capabilities=sorted(self.scopes), models=self.inventory(),
                           profile=self.hub.profile if self.hub else "full",
                           shared=bool(self.hub and self.hub.shared), rejoined=rejoined,
                           features=self.features(), leaseExpiresAt=self.expires_at,
                           state=self.state(self.control.snapshot())))

    def update(self, snap):
        if not self.closed and ("observe" in self.scopes or self.aggregate):
            self.send(dict(event="state", state=self.state(snap)))

    def close(self):
        with self.control.condition:
            if not self.closed:
                self.closed = True
                if self.measuring:
                    self.measure_cancel.set()
                    self.control.engines.meter.stop(owner=self.measure_cancel)
                if self.library:
                    self.library.detach()
                for internal in list(self.jobs.values()):
                    self.control.cancel(internal)
                self.jobs.clear()
                kit_jobs.park(self)
                self._discard_audio()

    def _discard_audio(self):
        if self.upload:
            audio, self.upload = self.upload, None
            audio.close()

    def _audio(self, key, op, msg):
        if "asr" not in self.scopes:
            raise RequestError("forbidden", "当前连接未获转写权限。")
        token = check_id(msg.get("upload"))
        if op == "beginAudio":
            if self.upload:
                raise RequestError("busy", "请先完成当前转写。")
            self.upload = Upload(self.control.engines.temp, token, msg.get("bytes"))
        elif not self.upload or self.upload.key != token or self.upload.in_use:
            raise RequestError("invalidRequest", "当前连接没有对应的音频传输。")
        elif op == "appendAudio":
            self.upload.append(msg.get("offset"), msg.get("data"))
        else:
            self._discard_audio()
        self.send(dict(event="done", id=key))

    @property
    def library(self):
        return self.hub.library if self.hub and "manage" in self.scopes else None

    def handle(self, msg, *, lease=None):
        def active():
            return not self.closed and (lease is None or lease())

        request = None
        try:
            with self.control.condition:
                if not active():
                    return False
                if msg.get("op") == "close":
                    self.close()
                    return False
                key = check_id(msg.get("id"))
                if key in self.recent or key == self.measuring or key in self.jobs or (self.library and self.library.pending(key)):
                    raise RunError("请求编号重复。")
                request = key
                self.recent.append(key)
                if msg.get("op") != "readJob":
                    self._handle(key, msg)
                    return True
            # Each connection is serial. The checksum pass may block this
            # reader, but must not hold up another app's inference.
            return kit_jobs.read_job(self,key,msg,active)
        except (RunError, TypeError, ValueError, OSError, RecursionError) as exc:
            with self.control.condition:
                if not active():
                    return False
                self.send(dict(event="failed", id=request, code=getattr(exc, "code", "invalidRequest"), message=(
                    str(exc) if isinstance(exc, RunError) else "无法完成请求，请检查参数。")))
            return True

    def _measure(self, key, args, plan, precision, background):
        if self.measuring:
            raise RequestError("busy", "请等待当前上下文预估完成。")
        engines = self.control.engines
        self.measuring = key

        def run():
            try:
                counts={}
                for attempt in range(2):
                    name,bits=plan["model"],plan["bits"]
                    model,folder=engines.weights(name,bits)
                    tag=(name,bits,engines.models[name].get("revision"))
                    query=dict(args,contextWindow=plan["context"],kvBits=plan.get("kvBits",16),
                               _countScope=self.memory_scope,_countCancel=self.measure_cancel)
                    measured=engines.meter.measure(model,folder,query)
                    if args.get("contextWindow") or not measured.get("contextChecked") or not plan.get("kvBits"):
                        plan.update(measured)
                        break
                    counts[tag]=measured.get("originalPromptTokens",measured["promptTokens"])
                    new=self.control.forecast("chat",args,precision=precision,persistent=background,
                                              counts=counts,client=self.label)
                    plan.clear()
                    plan.update(action=new.action,reason=new.reason,model=new.model,bits=new.bits,
                                level=new.level,bytes=new.amount,contextChecked=False)
                    plan.update({k:v for k,v in new.window.items() if v is not None})
                    if new.action not in ("run","evict"):
                        break
                    if (new.model,new.bits)!=(name,bits):
                        # A different tokenizer requires its own count. Do not
                        # advertise the first model's tokens after replanning.
                        continue
                    if tag[2]!=engines.models[name].get("revision"):
                        raise ValueError("Model changed during measurement")
                    if (query["contextWindow"],query["kvBits"])!=(plan["context"],plan["kvBits"]):
                        query.update(contextWindow=plan["context"],kvBits=plan["kvBits"])
                        measured=engines.meter.measure(model,folder,query)
                    plan.update(measured)
                    break
            except (OSError, ValueError, KeyError, TypeError, RunError, subprocess.SubprocessError):
                plan.update(action="unknown", reason="无法核对本地分词器和上下文长度。")
            finally:
                with self.control.condition:
                    if self.measuring == key:
                        self.measuring = None
                        if not self.closed:
                            self.send(dict(event="done", id=key, plan=plan))
        threading.Thread(target=run, daemon=True).start()

    def _precision(self, key, op, msg):
        if not self.library or not self.control.bank:
            raise RequestError("forbidden", "当前连接无权管理精度副本。")
        name = msg.get("model")
        c = self.control
        row = c.engines.models.get(name)
        if (not row or name not in c.installed or row["kind"] not in ("chat", "asr")
                or row["kind"] not in self.scopes or not self.library.supported(row)):
            raise RequestError("unavailable", "请先安装要调整的本地对话或转写模型。")
        if op != "precisionInfo" and msg.get("approved") is not True:
            raise RequestError("forbidden", "请确认要进行的精度操作。")
        if op == "quantize":
            return dict(model=name, bits=msg.get("bits"))
        if op == "selectPrecision":
            mode = msg.get("precision")
            if type(mode) is int:
                mode = str(mode)
            elif mode == "source":
                mode = "source" if row.get("planes") else str(row["bits"])
            elif mode != "auto":
                raise RequestError("invalidRequest", "请指定原始、自动或可用的本地精度。")
            c.change_precision(name, mode)
        if op == "removePrecision":
            c.remove_precision(name, msg.get("bits"))
        data = c.bank.information()[name]
        supported = [int(b) for b in data["estimates"]]
        availability = [int(b) for b in data["versions"]]
        current = data["mode"] or "auto"
        info = dict(model=name, sourceBits=row["bits"], selected=current, targets=sorted(supported),
                    copies=sorted(availability), estimates=data["estimates"], bytes=data["versions"],
                    manualOnly=[int(b) for b in data["manualCopies"]],
                    damaged=[int(b) for b in data["damaged"]])
        self.send(dict(event="done", id=key, precisionInfo=info, models=self.inventory()))

    def _handle(self, key, msg):
        op = msg.get("op")
        c = self.control
        if op in kit_jobs.OPS:
            kit_jobs.handle(self, key, op, msg)
            return
        if op=="taskPlan":
            from .task_plan import task_plan
            scope=set(self.scopes)
            if self.hub and "manage" in scope and "neuralVoice" in self.hub.components:
                scope.add("neuralVoice")
            storage=self.hub.data if self.hub and "jobs" in scope else None
            plan=task_plan(c,msg.get("args"),scope,storage=storage,session=self,shelf=self.shelf)
            self.send(dict(event="done",id=key,plan=plan))
            return
        if op in ("beginAudio", "appendAudio", "discardAudio"):
            self._audio(key, op, msg)
            return
        if op == "voices" and "tts" in self.scopes:
            self.send(dict(event="done", id=key, voices=voices(self)))
            return
        if op in ("saveVoice", "removeVoice"):
            if ("manage" not in self.scopes or "tts" not in self.scopes or not self.hub
                    or not self.hub.data or msg.get("approved") is not True):
                raise RequestError("forbidden", "管理音色需要启动应用明确授权。")
            if op == "saveVoice":
                params = msg.get("args")
                if type(params) is not dict or params.get("model", SYSTEM) != SYSTEM and (
                        "neuralVoice" not in self.hub.components or params["model"] not in c.installed):
                    raise RequestError("unavailable", "请先安装所需语音模型。")
                saved = c.voices.update(dict(action="create", name=msg.get("name"), params=params, shared=False))
                self.send(dict(event="done", id=key, result=saved["selected"]))
            else:
                c.voices.update(dict(action="remove", preset=msg.get("preset")))
                self.send(dict(event="done", id=key, result="deleted"))
            return
        if op in OPERATIONS:
            if not self.library:
                raise RequestError("forbidden", "该连接无权访问模型管理。")
            self.library.handle(key, op, msg)
            return
        if op in ("precisionInfo","quantize","selectPrecision","removePrecision"):
            conversion = self._precision(key, op, msg)
            if op != "quantize":
                return
        if op in ("cacheStatus", "clearCache"):
            if "manage" not in self.scopes:
                raise RequestError("forbidden", "当前连接无权管理缓存。")
            self.send(dict(event="done", id=key, cache=c.prefix_status(clear=op=="clearCache")))
            return
        if op in ("startAPI", "rotateAPI", "stopAPI"):
            if not self.hub or "manage" not in self.scopes:
                raise RequestError("forbidden", "仅启动应用可以管理本机接口。")
            self.send(dict(event="done", id=key, **self.hub.endpoint(op, msg)))
            return
        if op in ("status", "release"):
            if op == "release":
                if "manage" not in self.scopes:
                    raise RequestError("forbidden", "当前连接无权释放其他应用的资源。")
                c.release_idle()
            self.send(dict(event="done", id=key, state=self.state(c.snapshot())))
            return
        if op == "tasks":
            jobs = {v:k for k,v in self.jobs.items()}
            running = {t.id for t in c.busy.values()}
            rows = [dict(id=jobs[t.id], kind=t.kind, background=t.background,
                         running=t.id in running, stage=t.stage)
                    for t in [*c.busy.values(), *c.queue] if t.id in jobs]
            self.send(dict(event="done", id=key, tasks=rows))
            return
        if op == "cancel":
            request = check_id(msg.get("target"))
            target = self.jobs.get(request)
            accepted = c.cancel(target) if target else self.library and self.library.cancel(request)
            self.send(dict(event="done", id=key, accepted=bool(accepted)))
            return
        if op in ("invite", "revoke") and self.hub and "manage" in self.scopes:
            self.send(dict(event="done", id=key, **self.hub.manage(op, msg)))
            return
        preparing = op in ("warm", "prepareChat", "prepareSpeech")
        kind = ("tts" if op == "prepareSpeech" else "chat" if preparing or op == "batchChat"
                else msg.get("kind") if op == "plan" else op)
        if op != "quantize" and (kind not in PARAMS or kind not in self.scopes):
            raise RequestError("forbidden", "不支持此操作或未授予权限。")
        raw = msg.get("args", {})
        if type(raw) is not dict:
            raise RunError("任务参数错误。")
        args = conversion if op == "quantize" else {k: raw[k] for k in PARAMS[kind] if k in raw}
        precision = raw.get("precision", "auto")
        batch = None
        if op == "batchChat":
            if "manage" not in self.scopes:
                raise RequestError("forbidden","仅启动应用可以提交批量对话。")
            from .batching import prepare
            args, inputs, reserve = prepare(c,raw)
            batch = (inputs,reserve)
            precision = "source"
        cache = None
        if op == "chat":
            mode = raw.get("cache", "memory")
            if mode in ("ssd", "adaptive-ssd"):
                if "manage" not in self.scopes or not getattr(c, "prefix_disk", None):
                    raise RequestError("forbidden", "仅启动应用可以选择本地 SSD 缓存。")
                cache = (("adaptive:" if mode == "adaptive-ssd" else "owner:")+self.label, mode)
            elif mode == "memory":
                cache = (self.memory_scope, mode)
            elif mode != "off":
                raise RequestError("invalidRequest", "对话缓存选项无效。")
        upload = None
        if kind == "asr":
            if "upload" in raw:
                if (not self.upload or self.upload.key != raw["upload"] or "path" in raw or op != "asr"):
                    raise RequestError("invalidRequest", "请使用当前连接已上传的音频。")
                upload = self.upload
            elif "manage" not in self.scopes:
                raise RequestError("forbidden", "当前连接不能读取运行端的文件。")
        if op == "prepareSpeech":
            if "manage" not in self.scopes:
                raise RequestError("forbidden", "只有启动应用可以启用自动预热。")
            phrases = {"zh":"好。","en":"Hi.","ja":"はい。","ko":"네."}
            language = raw.get("language", "zh")
            if language not in phrases:
                raise RequestError("invalidRequest", "请选择支持的语言。")
            args = dict(model=raw.get("model", SYSTEM), text=phrases[language],
                        voice=raw.get("voice", "auto"), lightweight=raw.get("lightweight",False))
            if args["model"] == SYSTEM and args["voice"] not in VOICES:
                raise RequestError("invalidRequest", "请选择标准系统音色。")
            if args["model"] != SYSTEM and args["model"] not in c.installed:
                raise RequestError("unavailable", "请先安装要预热的语音模型。")
        if kind == "tts":
            args = speech_params(self, args)
            args.update(stream=True, direct=True, retrySlowVoice=raw.get("retrySlowVoice") is True)
        if preparing and kind == "chat":
            args.update(messages=[dict(role="user", content="…")], maxTokens=1)
        if op in ("prepareChat","prepareSpeech"):
            if "manage" not in self.scopes:
                raise RequestError("forbidden", "只有启动应用可以启用自动预热。")
            advice = c.warm_advice(args, precision, kind=kind)
            if advice != "prepare":
                self.send(dict(event="done", id=key, result=advice, accepted=advice=="resident"))
                return
        if op == "plan":
            d = c.forecast(kind, args, precision=precision, client=self.label, persistent=msg.get("background") is True)
            plan = dict(action=d.action, reason=d.reason, model=d.model, bits=d.bits,
                        level=d.level, bytes=d.amount)
            if kind == "chat" and d.model:
                plan.update(context=c.engines.models[d.model].get("context"), contextChecked=False)
                plan.update({k:v for k,v in d.window.items() if v is not None})
                if (msg.get("exact", True) is not False and hasattr(c.engines, "meter")
                        and d.action in ("run", "evict")):
                    return self._measure(key, validate("chat", args), plan, precision, msg.get("background") is True)
            self.send(dict(event="done", id=key, plan=plan))
            return
        if len(self.jobs) >= self.MAX_LIVE:
            raise RequestError("busy", "当前连接的任务过多，请稍后再试。")
        if upload:
            args["path"] = upload.commit()
        internal = uuid.uuid4().hex
        self.jobs[key] = internal

        def sink(event):
            if self.closed or self.jobs.get(key) != internal:
                return
            if op == "prepareSpeech" and event["event"] == "audio":
                return
            if event["event"] in TERMINAL:
                self.jobs.pop(key, None)
                if upload and self.upload is upload:
                    self._discard_audio()
            data = {k: v for k, v in event.items() if k in OUTPUT}
            if (kind == "tts" and "voice" in data and "manage" not in self.scopes
                    and str(raw.get("voice", "")).startswith("preset_")):
                # Workers may report the resolved system identifier or speaker.
                # Guests receive only the opaque handle they presented.
                data["voice"] = raw["voice"]
            if op == "quantize" and event["event"] == "done":
                data.update(models=self.inventory(), bits=args["bits"], model=args["model"])
            if op in ("prepareChat","prepareSpeech") and event["event"] == "done":
                data.update(result="prepared", accepted=True)
            if event["event"] == "failed":
                data["code"] = {"context_length":"contextLength", "template":"invalidRequest","batch_layout":"unsupported",
                                "admission":"unavailable", "queue_timeout":"timeout",
                                "integrity":"integrity", "budget_exhausted":"unavailable"}.get(
                                    event.get("reason"), "busy" if preparing else "runtime")
            if "precision" in event:
                data["precisionLevel"] = event["precision"]["level"]
            self.send(dict(data, id=key))

        try:
            c.submit(internal, kind, args, background=preparing or batch is not None or msg.get("background") is True,
                     sink=sink, client=self.label, prepare=preparing, precision=precision,
                     prefix_cache=cache, batch=batch, count_scope=self.memory_scope)
            if op == "prepareChat":
                c.last_hint = time.monotonic()
            elif op == "prepareSpeech":
                c.last_voice_hint = time.monotonic()
        except Exception:
            self.jobs.pop(key, None)
            if upload and self.upload is upload:
                self._discard_audio()
            raise
