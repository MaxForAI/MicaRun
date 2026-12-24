"""Owner-only model acquisition. No ambient desktop discovery or implicit HTTP."""
from pathlib import Path
import shutil
import time

from .catalog import valid
from .kit_config import RequestError
from .machine import MIB
from .planner import DEFAULT_MODEL
from .profile import Profile, rank
from .quality import Quality
from .routing import SYSTEM, WHISPER
from .selection import LANGUAGES, measured, member, strength
from .store import Store

OPERATIONS = frozenset(("catalog", "recommend", "benchmark", "evaluate", "importLocal", "install", "remove", "discard",
                        "storageStatus","storageBudget","storageClean"))
PURPOSES = ("all", "general", "writing", "code", "follow", "instruction")


class ModelLibrary:
    """Adapter to the same catalog, hardware probe, staging and validation as the Mac app."""
    def __init__(self, hub, data):
        self.hub = hub
        self.c = hub.control
        self.data = data
        self.store = Store(self.c,data=data)
        self.profile = Profile(self.c, data)
        self.quality = self.c.quality = Quality(self.c, data)
        self.transfer = self.probe = self.evaluation = None
        self.retired = set()
        self.last_progress = 0

    def supported(self, model):
        kind = model["kind"]
        return kind in self.hub.components and (kind != "tts" or "neuralVoice" in self.hub.components)

    def catalog(self, source):
        if source is not None:
            if not isinstance(source, str):
                raise RequestError("invalidRequest", "请选择已有模型目录。")
            source = Path(source)
            if not source.is_absolute() or source.is_symlink() or not source.is_dir():
                raise RequestError("invalidRequest", "请选择有效的本机模型目录。")
        state = self.c.snapshot()
        space = shutil.disk_usage(self.data).free
        left = self.store.storage.remaining()
        store = self.store.describe()
        from .memory_plan import snapshot
        rows = []
        for name, model in self.c.engines.models.items():
            if not self.supported(model) or model.get("localOnly") or model.get("imported") or model.get("system"):
                continue
            installed = name in self.c.installed
            partial = store["partial"].get(name, 0)
            # The read-only scan is only a hint. Verify every digest on import.
            reusable = bool(source and not installed and valid(model, source/name, full=False))
            memory=snapshot(model,state) or None
            estimate = memory["bytes"] if memory else model["estimateMiB"] * MIB
            rows.append(dict(id=name, title=model["title"], kind=model["kind"],
                             revision=model["revision"], repository=model["repository"],
                             license=model.get("license"), publisher=model.get("publisher"),
                             specialty=model.get("specialty"), architecture=model.get("architecture"),
                             upstream=model.get("upstream"), context=model.get("context"),
                             manualOnly=bool(model.get("manualOnly")),
                             autoCandidate=model["kind"] == "chat" and installed and member(model),
                             bits=model.get("bits") or 0, bytes=model["bytes"], estimatedBytes=estimate,
                             installed=installed, bundled=bool(model["bundled"]), reusable=reusable,
                             managed=store["items"].get(name) == "managed", partialBytes=partial,
                             memoryPlan=memory,
                             fitsBudget=estimate <= state["cap"]-(state.get("asrReserve",0) if memory else 0),
                             fitsDisk=installed or (model["bytes"] - partial + 512*MIB <= space
                                      and (left is None or model["bytes"] - partial <= left))))
        return rows

    def recommend(self, msg):
        kind = msg.get("kind", "chat")
        language, purpose = msg.get("language", "zh"), msg.get("purpose", "all")
        if language not in LANGUAGES or purpose not in PURPOSES:
            raise RequestError("invalidRequest", "请选择支持的语言和用途。")
        if kind not in ("chat", "asr", "tts") or kind not in self.hub.components:
            raise RequestError("unsupported", "当前运行包不支持这项任务。")
        c = self.c
        state = c.snapshot()
        space = shutil.disk_usage(self.data).free
        left = self.store.storage.remaining()
        models = c.engines.models
        available = state["available"]
        room = min(state["cap"], available or 0)
        normal = state["pressure"] == "normal"
        sample = self.profile.sample
        ready = choice = bits = score = None
        if kind == "chat":
            self.quality.check_current()
            advice = rank(models, state, sample, space, language, purpose, capacity_only=True, model_room=left)
            extra = advice["reserve"]
            estimate = c.advise_chat(language, purpose)
            if estimate.action in ("run", "evict") and estimate.model and available is not None:
                ready, bits = estimate.model, estimate.bits
                score = measured(models[ready], bits, language)
            name = advice["recommended"]
            if (name != DEFAULT_MODEL and name not in c.installed and
                    (not ready or strength(models[name], advice["recommendedBits"]) >
                     strength(models[ready], bits or 4)
                     or purpose == "code" and models[name].get("specialty") == "code")):
                choice = name
            reason = advice["reason"] if choice else estimate.reason
            if available is None:
                reason = "暂时无法读取可用内存，请稍后重试。"
        elif kind == "asr":
            extra = 384*MIB
            fits = [k for k,m in models.items() if m["kind"] == kind and normal
                    and m["estimateMiB"]*MIB <= room]
            installed = [k for k in fits if k in c.installed]
            if installed:
                ready = max(installed, key=lambda k:models[k]["estimateMiB"])
            else:
                options = [k for k in fits if models[k]["bytes"]+512*MIB <= space
                           and (left is None or models[k]["bytes"] <= left)
                           and models[k]["estimateMiB"]*MIB+extra <= room]
                choice = min(options, key=lambda k:(k != WHISPER, models[k]["bytes"]), default=None)
            reason = ("优先复用已安装的语音识别模型。" if ready else
                      "可按需安装多语言语音识别模型。" if choice else "当前内存或磁盘不足。")
        else:
            extra, ready = 0, SYSTEM
            reason = "使用本机系统语音，无需下载额外权重。"
        return dict(kind=kind, language=language, purpose=purpose, ready=ready, suggested=choice,
                    readyBits=bits, evidence=score,
                    reason=reason, chip=state["chip"], totalBytes=state["total"], capBytes=state["cap"],
                    reserveBytes=extra, availableBytes=available, diskBytes=space,
                    pressure=state["pressure"], measuredTps=sample.get("tps"))

    def handle(self, key, op, msg):
        owner = self.hub.owner

        def done(**data):
            owner.send(dict(id=key, event="done", **data))

        if op in ("storageStatus","storageBudget","storageClean"):
            done(storage=self.store.storage.request(op,msg))
            return
        if op == "catalog":
            done(catalog=self.catalog(msg.get("directory")))
            return
        if op == "recommend":
            done(recommendation=self.recommend(msg))
            return
        if op == "benchmark":
            if self.probe or self.evaluation:
                raise RequestError("busy", "正在检测设备。")
            self.probe = key
            try:
                self.profile.start(force=True)
            except Exception:
                self.probe = None
                raise
            return
        if op=="importLocal":
            path=msg.get("directory")
            if msg.get("approved") is not True or not isinstance(path,str) or not Path(path).is_absolute():
                raise RequestError("forbidden","导入需要本机文件或文件夹及明确授权。")
            if self.transfer:
                raise RequestError("busy","已有模型传输任务。")
            self.transfer=key
            self.last_progress=0
            try:
                self.store.import_mlx(path)
            except Exception:
                self.transfer=None
                raise
            owner.send(dict(id=key,event="queued",model="local"))
            return
        name = msg.get("model")
        model = self.c.engines.models.get(name)
        if (not model or not self.supported(model) or model.get("localOnly")
                or model.get("imported") and op not in ("evaluate","remove")
                or model.get("system") and op!="evaluate"):
            raise RequestError("unsupported", "请选择当前组件支持的目录模型。")
        if op == "install" and name in self.c.installed:
            done(model=name, result="available", models=owner.inventory())
            return
        if self.transfer:
            raise RequestError("busy", "已有模型传输任务，稍后再试。")
        if msg.get("approved") is not True:
            raise RequestError("forbidden", "请先确认本次模型操作。")
        if op == "evaluate":
            if self.probe or self.evaluation:
                raise RequestError("busy", "正在进行本机检查。")
            if name not in self.c.installed or model["kind"] != "chat":
                raise RequestError("unavailable", "请先安装要检查的对话模型。")
            bits = msg.get("bits", model.get("bits") or 0)
            enroll = msg.get("enroll", False)
            compare = msg.get("compare",False)
            if type(compare) is not bool or type(bits) is not int or type(enroll) is not bool:
                raise RequestError("invalidRequest", "请选择有效的精度和自动选择设置。")
            previous = model.get("_probes", {}).get(str(bits))
            self.evaluation = (key, name, bits, previous)
            try:
                self.quality.start(name, enroll=enroll, bits=bits, compare=compare)
            except Exception:
                self.evaluation = None
                raise
            return
        if op == "remove":
            self.store.remove(name)
            done(model=name, result="removed", models=owner.inventory())
            return
        if op == "discard":
            self.store.discard(name)
            done(model=name, result="discarded")
            return
        method = msg.get("method")
        if method == "local" and isinstance(msg.get("directory"), str):
            sources = {"model":msg["directory"]}
        elif method == "download" and "directory" not in msg:
            sources = None
        else:
            raise RequestError("invalidRequest", "请明确选择本地导入或下载。")
        partial = 0 if sources else self.store.describe()["partial"].get(name, 0)
        if shutil.disk_usage(self.data).free < model["bytes"]-partial+512*MIB:
            raise RequestError("insufficientSpace", "剩余空间不足，请检查存储。")
        self.transfer = key
        self.last_progress = 0
        try:
            self.store.start(name, sources=sources)
        except Exception:
            self.transfer = None
            raise
        owner.send(dict(id=key, event="queued", model=name,
                        progress=dict(received=partial, total=model["bytes"], resumable=not sources)))

    def pending(self, key):
        return key == self.transfer or key == self.probe or bool(self.evaluation and key == self.evaluation[0])

    def detach(self):
        # A cancelled transfer or probe can finish after the owner reconnects.
        # The new lease must never receive the previous lease's replies.
        for key in (self.evaluation[0] if self.evaluation else None, self.transfer, self.probe):
            if key and key not in self.retired:
                self.retired.add(key)
                self.cancel(key)

    def deliver(self, key):
        if key in self.retired:
            self.retired.discard(key)
            return False
        return not self.hub.owner.closed

    def cancel(self, key):
        # Do not join a thread that needs the scheduler lock to finish.
        if self.evaluation and key == self.evaluation[0]:
            self.quality.cancel()
            return True
        if key == self.transfer and self.store.cancel:
            self.store.keep = True
            self.store.cancel.set()
            return True
        if key == self.probe and self.profile.current:
            return self.c.cancel(self.profile.current)
        return False

    def update(self, item):
        owner = self.hub.owner
        event = item["event"]
        if event == "quality" and self.evaluation:
            key, name, bits, previous = self.evaluation
            if item["current"]:
                if not owner.closed and key not in self.retired:
                    owner.send(dict(id=key, event="stage", assessmentProgress=item["current"]))
                return
            self.evaluation = None
            if not self.deliver(key):
                return
            row = item["items"].get(name, {})
            report = row.get("reports", {}).get(str(bits))
            if report is not None and report is not previous:
                owner.send(dict(id=key, event="done", assessment=dict(
                    model=name, bits=bits, time=report["time"], revision=report["revision"],
                    comparison=row.get("comparisons",{}).get(str(bits)),
                    languages=report["languages"], autoCandidate=row["enabled"])))
            elif self.quality.stop.is_set():
                owner.send(dict(id=key, event="cancelled"))
            else:
                owner.send(dict(id=key, event="failed", code="unavailable",
                                message=row.get("problem") or "检查未完成，未更新推荐。"))
            return
        if event == "profile" and self.probe and not item["current"]:
            key, self.probe = self.probe, None
            if self.deliver(key):
                if item.get("message") or not self.profile.sample:
                    owner.send(dict(id=key, event="failed", code="busy",
                                    message=item.get("message") or "设备检测未完成。"))
                else:
                    owner.send(dict(id=key, event="done", sample=self.profile.sample))
        if event == "progress" and self.transfer and not owner.closed and self.transfer not in self.retired:
            now = time.monotonic()
            if now - self.last_progress >= .1 or item["bytes"] == item["total"]:
                self.last_progress = now
                owner.send(dict(id=self.transfer, event="stage", model=item["name"],
                                progress=dict(received=item["bytes"], total=item["total"],
                                              resumable=item["pausable"])))
        if event != "store" or not item.get("result"):
            return
        if item["result"] in ("removed", "installed"):
            for grant in list(self.hub.claims.values()):
                peer = grant.get("session")
                if peer and not peer.closed and peer.scopes - {"observe"}:
                    peer.send(dict(event="state", models=peer.inventory()))
        if self.transfer:
            key, self.transfer = self.transfer, None
            if self.deliver(key):
                result = item["result"]
                kind = {"installed":"done", "paused":"cancelled", "cancelled":"cancelled"}.get(result,"failed")
                owner.send(dict(id=key, event=kind, model=item["name"], result=result,
                                code=item.get("code", "transfer") if kind == "failed" else None,
                                message=item["message"], models=owner.inventory()))
