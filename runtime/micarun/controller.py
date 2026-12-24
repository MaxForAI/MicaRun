"""One owner for all admissions and lifecycle transitions."""
from collections import deque
import os
import threading
import time
import traceback
import uuid

from .catalog import Cancelled, valid
from .fairness import Accounts, identity as account_id
from .elastic import policy, RESTORE_DELAY
from .handoff import MAX_BYTES
from .capabilities import supports_layers
from .calibration import identity
from .engines import Advance, IntegrityError, QueueFull, RequestRejected, RunError, Yielded
from .motion_spec import label, final_precision
from .routing import FISH, SYSTEM, updated_routes
from .precision import ON_DEMAND, WHISPER, VIDEO, estimate, reservations
from .machine import MIB
from .prefix_store import Disk, MAX_ENTRY
from .diagnostics import observe
from .memory_plan import window_charge
from .planner import (BackgroundTurns, IDLE, ID_PATTERN, PRESETS, Task, budget, chat_charge,
                      kv_relief, lighter_copy, plan, validate)


class Controller:
    MAX_QUEUE = 20

    def __init__(self, machine, engines, emit, settings=None, *, wait_seconds=60):
        self.machine, self.engines, self.emit = machine, engines, emit
        self.empty_interval = 1.0
        self.idle_probe = None
        self.last_hint = float("-inf")
        self.last_voice_hint = float("-inf")
        self.next_probe = 0.0
        self.bank = getattr(engines, "bank", None)
        self.cap = budget(machine.total)
        self.wait_seconds = wait_seconds
        self.condition = threading.Condition()
        self.queue = []
        self.counting = None
        self.turns = BackgroundTurns()
        self.accounts = Accounts()
        self.busy = {}
        self.recent = deque(maxlen=1024)
        self.paused = self.stopping = self.releasing = False
        self.restart_ticket = None
        self.release_before = None
        self.last_release = None
        self.reason = ""
        self.pressure_hint = "unknown"
        self.relaxed_since = 0
        self.idle = 120
        self.preference = "balanced"
        self.conserve = self.follow_precision = self.suspended = False
        self.timings = None
        self.quality = None
        self.recovery = None
        self.storage = None
        self.notebook = None
        self.keep_tasks = True
        self.ssd_cache = False
        self.prefix_disk = Disk(self.bank.root.parent/"kv-cache") if hasattr(self.bank, "root") else None
        self.adaptive = True
        self.deep = False
        self.adjust_pinned = False
        self.history = deque(maxlen=12)
        self.routes = {}
        self.settings(settings or {})
        self.installed = self.discover()
        self.engines.changed = self._worker_changed
        self.thread = threading.Thread(target=self._dispatch, name="admission", daemon=True)
        self.thread.start()

    def _worker_changed(self):
        # Processes start after their task stage is announced. Do not wait for
        # a periodic poll to report short-lived children such as afconvert.
        with self.condition:
            self.condition.notify_all()

    def discover(self):
        return [i for i, m in self.engines.models.items()
                if valid(m, self.engines.paths[i], full=not (m["bundled"] or m.get("localOnly") or m.get("optional")))]

    def settings(self, config):
        with self.condition:
            idle = config.get("idle", self.idle)
            preference = config.get("preference", self.preference)
            conserve = config.get("conserve",self.conserve)
            follow = config.get("followPrecision",self.follow_precision)
            keep = config.get("keepTasks",self.keep_tasks)
            ssd = config.get("ssdCache", self.ssd_cache)
            if preference=="compact":
                preference,conserve="balanced",True
            adaptive = config.get("adaptive", self.adaptive)
            deep = config.get("deep", self.deep)
            adjust = config.get("adjustPinned", self.adjust_pinned)
            if not all(type(flag) is bool for flag in (adaptive,deep,adjust,conserve,follow,keep,ssd)):
                raise RunError("动态精度设置无效。")
            if (type(idle) is not int or idle not in IDLE or not isinstance(preference, str)
                    or preference not in PRESETS):
                raise RunError("设置无效。")
            try:
                routes = updated_routes(self.engines.models, self.routes, config.get("routes", {}))
            except ValueError as exc:
                raise RunError("模型选择与任务类型不匹配。") from exc
            voice = getattr(self.engines, "voice", None)
            if (voice and voice.model and "tts" not in self.busy and
                    any(self.routes.get(k) != routes.get(k) and routes.get(k) != voice.model
                        for k in ("tts","api:tts"))):
                voice.unload()
            self.routes = routes
            self.idle, self.preference, self.adaptive, self.deep = idle, preference, adaptive, deep
            self.adjust_pinned = adjust
            self.keep_tasks = keep
            self.ssd_cache = ssd
            self.conserve, self.follow_precision = conserve,follow
            self.condition.notify_all()
            return {"idle": self.idle, "preference": self.preference, "adaptive": self.adaptive, "deep": self.deep,
                    "adjustPinned": self.adjust_pinned, "keepTasks": self.keep_tasks, "routes": dict(self.routes),
                    "conserve": self.conserve,"followPrecision": self.follow_precision,"ssdCache": self.ssd_cache}

    def prefix_status(self, clear=False):
        with self.condition:
            if not self.prefix_disk:
                raise RunError("该运行环境没有独立缓存目录。")
            if clear:
                if "chat" in self.busy or any(t.kind == "chat" for t in self.queue):
                    raise RunError("请等待对话结束后再清空缓存。")
                self.engines.chat.drop_prefix()
            try:
                return self.prefix_disk.status(clear)
            except OSError:
                raise RunError("无法读取或清理本机缓存目录。") from None

    def _read(self):
        pids = self.engines.pids()
        footprints = {k: self.machine.footprint(pid) for k, pid in pids.items()}
        pressure = self.machine.pressure()
        if self.pressure_hint == "critical" or pressure == "unknown":
            pressure = self.pressure_hint
        if pressure == "normal" and self.pressure_hint == "warning":
            pressure = self.pressure_hint
        available = self.machine.available()
        # Catch low headroom before a delayed OS notification. Never weaken
        # a real signal, and do not treat an unavailable sample as zero.
        if available is not None:
            if available < 384*MIB:
                pressure = "critical"
            elif available < 768*MIB and pressure != "critical":
                pressure = "warning"
        return pids, footprints, available, pressure

    def _asr_budget(self):
        # A single foreground transcription slot is shared by the API and UI.
        # Keep space for the larger configured default. Ignore missing files.
        candidates = [WHISPER, self.routes.get("asr"), self.routes.get("api:asr")]
        return max((self.engines.models[k]["estimateMiB"]*MIB for k in candidates
                    if k in self.installed), default=0)

    def _snapshot(self):
        pids, footprints, available, pressure = self._read()
        chat = self.engines.chat
        voice = getattr(self.engines, "voice", None)
        cached = voice and voice.pid and "tts" not in self.busy
        return dict(total=self.machine.total, available=available, cap=self.cap, chip=self.machine.chip,
                    warmVoice=voice.model if cached else "", voiceIdle=min(30,self.idle),
                    voiceLightweight=voice.lightweight if cached else False,
                    voiceIdleFor=round(time.monotonic()-voice.last) if cached else 0,
                    pressure=pressure, workers=pids, footprints=footprints,
                    reservations={k:j.charge for k,j in self.busy.items() if not j.maintenance},
                    foundationStatus=getattr(self.engines,"foundation_status","notBundled"),
                    activeBytes=chat.active_bytes if chat.pid else 0,
                    warmBits=getattr(chat, "bits", 0) if chat.pid else 0,
                    precisionLibrary=self.bank.information() if self.bank else {},
                    warm=chat.model if chat.pid else "", paused=self.paused or self.suspended, releasing=self.releasing,
                    receipt=self.last_release, reason=self.reason, installed=list(self.installed),
                    preference=self.preference, idle=self.idle, adaptive=self.adaptive, deep=self.deep,
                    conserve=self.conserve,followPrecision=self.follow_precision,suspended=self.suspended,
                    asrReserve=self._asr_budget(),
                    keepTasks=self.keep_tasks, ssdCache=self.ssd_cache, adjustPinned=self.adjust_pinned, routes=dict(self.routes),
                    changes=list(self.history), precision=getattr(chat, "precision", None),
                    idleFor=round(time.monotonic()-chat.last) if chat.model and "chat" not in self.busy else 0,
                    tasks=[task.view() for task in [*self.busy.values(), *self.queue] if not (task.maintenance and task.counting)])

    def snapshot(self):
        with self.condition:
            return self._snapshot()

    def _send(self, job, event, **detail):
        if not job.maintenance:
            if event in ("done","failed","cancelled","stage") and job.started:
                self._sample(job)
            observe(job, event, detail)
            self.accounts.finish(job, event, detail)
        item = dict(event=event, id=job.id, kind=job.kind, **detail)
        (job.sink or self.emit)(item)

    def _sample(self, job, footprints=None):
        # Darwin phys_footprint of this specific child only. Sampling is a lower
        # bound and does not include weights served by macOS out of process.
        if footprints is None:
            pid=self.engines.pids().get(job.kind)
            value=self.machine.footprint(pid) if pid else None
        else:
            value=footprints.get(job.kind)
        if type(value) is int and value>0:
            job.metrics["sampledPeakBytes"]=max(job.metrics.get("sampledPeakBytes",0),value)

    def _preparing(self, name):
        return any(j.kind == "quantize" and j.args["model"] == name
                   for j in [*self.queue, *self.busy.values()])

    def change_precision(self, model, mode):
        with self.condition:
            if not self.bank or model not in self.installed:
                raise RunError("请先安装模型。")
            if self._preparing(model):
                raise RunError("请先等待量化完成或取消生成。")
            self.bank.save(model, mode)
            self.emit(dict(event="precisionSaved", model=model, mode=mode))
            self.condition.notify_all()

    def remove_precision(self, model, bits):
        with self.condition:
            if not self.bank or type(model) is not str or type(bits) is not int:
                raise RunError("请选择要移除的副本。")
            for job in [*self.queue, *self.busy.values()]:
                if ((job.kind == "asr" and job.args["model"] == model)
                    or (job.kind == "chat" and job.args["model"] in (model, "auto"))
                    or (job.kind == "quantize" and job.args["model"] == model)):
                    raise RunError("此模型仍有任务，请稍后移除。")
            chat = self.engines.chat
            if chat.model == model and chat.bits == bits:
                chat.unload()
            if self.quality and self.quality.current and self.quality.current["model"] == model:
                raise RunError("请先等本机检查完成，或停止检查。")
            self.bank.remove(model, bits)
            if self.quality:
                self.quality.removed(model, bits)
            self.emit(dict(event="precisionRemoved", model=model, bits=bits))
            self.condition.notify_all()

    def _configure(self, job):
        # Capture preferences at submission. API clients and the hardware probe
        # retain their existing contracts regardless of the desktop preference.
        if job.kind == "quantize":
            model, bits = job.args["model"], job.args["bits"]
            if not self.bank or model not in self.installed:
                raise RunError("请先安装源权重。")
            self.bank.validate_new(model, bits)
            if self.storage:
                self.storage.admit(estimate(self.engines.models[model],bits))
            if self._preparing(model):
                raise RunError("这个模型正在量化。")
            job.bits = bits
            return
        policy=job.args.pop("precision",None)
        follow=policy=="desktop" or (not policy and self.follow_precision)
        desktop = self.bank is not None and (job.sink is None or (follow and job.kind=="chat"))
        if desktop:
            job.variants = self.bank.available()
            job.manual_copies = {k for k,v in self.bank.versions.items() if v.get("manualCopy")}
            if job.kind=="chat" and job.sink is None:
                job.on_demand.update(q.args["model"] for q in [*self.queue,*self.busy.values()]
                                     if q.automatic_copy and not q.cancel.is_set())
            for name, row in self.engines.models.items():
                fallback = "auto"
                if row["kind"] == "chat" and not self.adaptive:
                    fallback = "source" if row.get("planes") else str(row["bits"])
                mode = self.bank.selected.get(name, fallback)
                if mode == ON_DEMAND:
                    if job.kind=="chat" and job.sink is None:
                        job.on_demand.add(name)
                    mode = "auto"
                job.precision_modes[name] = mode
        if job.kind == "chat":
            chosen = job.args["model"]
            job.adaptive = desktop or self.adaptive and (chosen == "auto"
                            or self.engines.models.get(chosen,{}).get("planes")
                            or (self.adjust_pinned and job.sink is None))
            if policy=="source":
                job.adaptive=False
        if job.kind == "generate":
            if job.args["model"] != VIDEO:
                job.final_bits = 16
                return
            mode = job.precision_modes.get(VIDEO, "auto")
            job.adaptive = mode == "auto" and job.args["adaptive"]
            job.fixed_tail = mode == "6"

    def _client_policy(self, job, precision):
        """Trusted host policy. Never infer priority or ownership from HTTP fields."""
        if job.kind not in ("chat", "asr"):
            return
        job.on_demand.clear()
        job.variants = self.bank.available() if self.bank else {}
        job.manual_copies = ({k for k, v in self.bank.versions.items() if v.get("manualCopy")}
                             if self.bank else set())
        job.precision_modes.clear()
        job.adaptive = job.kind == "chat" and precision in ("auto", "saved") and self.adaptive
        if precision == "saved":
            name = job.args["model"]
            if name not in self.installed or self.engines.models[name]["kind"] != job.kind or not self.bank:
                raise RunError("请选择使用已保存精度的模型。")
            mode = self.bank.selected.get(name, "auto")
            job.precision_modes[name] = "auto" if mode == ON_DEMAND else mode
            return
        if precision == "auto":
            if job.kind == "asr":
                job.precision_modes[job.args["model"]] = "auto"
            return
        if precision == "source":
            job.precision_modes = {k: "source" for k in self.installed}
            return
        name = job.args["model"]
        if (type(precision) is not int or name not in self.installed
                or self.engines.models[name]["kind"] != job.kind
                or (precision != self.engines.models[name]["bits"]
                    and (name, precision) not in job.variants)):
            raise RunError("指定精度需要选择已安装的模型和本地精度副本。")
        job.precision_modes[name] = str(precision)

    def forecast(self, kind, args, *, precision="auto", http=False, persistent=False, counts=None, client="", account=None):
        # Never evict, warm, calibrate, or mutate an existing task during a quote.
        job = Task("forecast", kind, validate(kind, args), background=persistent, sink=lambda _: None)
        if counts:
            job.prompt_counts.update(counts)
        job.client=client
        job.account=account or account_id(client)
        if http and kind=="chat":
            job.args["precision"]=precision
        return self._quote(job, precision, http=http)

    def warm_advice(self, args, precision, *, kind="chat"):
        """An intent to type must never allocate under pressure or evict a peer."""
        with self.condition:
            if not self.idle or self.conserve or self.paused or self.suspended or self.stopping or self.restart_ticket:
                return "disabled"
            if self.queue or self.busy or self.releasing:
                return "busy"
            _, _, available, pressure = self._read()
            if pressure != "normal" or available is None:
                return "pressure"
            plan = self.forecast(kind, args, precision=precision)
            if kind == "tts":
                worker = getattr(self.engines, "voice", None)
                if not worker:
                    return "disabled"
                if worker.pid:
                    same = worker.model == args.get("model", SYSTEM)
                    if same and worker.model == FISH:
                        same = worker.lightweight == args.get("lightweight", False)
                    return "resident" if same else "keepResident"
                if plan.action != "run" or plan.amount > available - 768*MIB:
                    return "budget"
                if time.monotonic()-self.last_voice_hint < min(30,self.idle):
                    return "cooldown"
                return "prepare"
            chat = self.engines.chat
            if chat.pid:
                if chat.model == plan.model and chat.bits == plan.bits:
                    return "resident"
                return "keepResident"
            if getattr(self.engines, "voice", None) and self.engines.voice.pid:
                return "keepResident"
            if plan.action != "run" or plan.level or not plan.model:
                return "budget"
            if plan.amount > min(self.cap, available - max(768*MIB, self._asr_budget())):
                return "budget"
            if time.monotonic()-self.last_hint < min(30, self.idle):
                return "cooldown"
            return "prepare"

    def advise_chat(self, language, purpose):
        # Same precision, pressure and reservation policy as a short SDK chat.
        # No fabricated prompt, persistence or scheduling side effects.
        job = Task("advice", "chat", dict(model="auto"), intent=(language, purpose), sink=lambda _: None)
        return self._quote(job, "auto")

    def _quote(self, job, precision, *, http=False):
        with self.condition:
            if self.quality and job.kind=="chat":
                if job.args["model"] in self.engines.models:
                    self.quality.refresh(job.args["model"])
                else:
                    self.quality.check_current()
            self._configure(job)
            if not http:
                self._client_policy(job, precision)
            job.deep = self.deep
            _, footprints, available, pressure = self._read()
            voice = getattr(self.engines, "voice", None)
            if (job.kind == "tts" and voice and voice.pid and "tts" not in self.busy
                    and voice.model == job.args["model"] and available is not None):
                available += min(voice.charge, footprints.get("tts") or 0)
            active = self.busy.get("chat")
            yielding = active if active and active.maintenance else None
            return self._plan(job, available, pressure, footprints, time.monotonic(), releasing=yielding)

    def reserve_restart(self, ticket, store):
        """Close admission only if no work would be interrupted by a relaunch."""
        with self.condition:
            if (not isinstance(ticket, str) or not ID_PATTERN.fullmatch(ticket)
                    or self.restart_ticket or self.busy or self.queue or self.releasing
                    or self.stopping or store.current or store.closing or self.quality and self.quality.current):
                return False
            self.restart_ticket = ticket
            return True

    def release_restart(self, ticket):
        with self.condition:
            if self.restart_ticket == ticket:
                self.restart_ticket = None

    def queue_full(self, *, background, account=None):
        """Caller holds condition. Reserve the final waiting spot for live work.

        Already admitted work can return after yielding or changing phase. If
        that refills the queue with only background work, keep one live slot.
        All requests still need normal memory and lane admission to run.
        """
        if self.accounts.full(account, self.queue):
            return True
        count = len(self.queue)
        if count < self.MAX_QUEUE-1:
            return False
        only_background = all(item.background for item in self.queue)
        if background:
            return count >= self.MAX_QUEUE or only_background
        return count >= self.MAX_QUEUE and not only_background

    def submit(self, task_id, kind, args, background=False, sink=None, *, persist=False, restore=None, probe_bits=None,
               journal=None, client="", prepare=False, precision="auto", prefix_cache=None, batch=None,
               count_scope="", account=None):
        if not isinstance(task_id, str) or not ID_PATTERN.fullmatch(task_id):
            raise RunError("任务编号无效。")
        job = Task(task_id, kind, validate(kind, args), kind in ("video","generate","quantize") or bool(background), sink)
        job.client, job.preparing = client, prepare
        job.count_scope=count_scope
        record = restore[0] if restore is not None else journal
        job.account=account or account_id(client, getattr(record,"queue_owner",None))
        if not job.count_scope and job.account:
            job.count_scope=job.account
        if batch is not None:
            if kind != "chat" or not client or sink is None or prepare or precision != "source" or persist:
                raise RunError("当前调用不能批量推理。")
            job.batch, job.batch_reserve = batch
        if kind == "chat" and not prepare and not restore and not journal:
            if sink is None:
                prefix_cache = ("desktop", "ssd" if self.ssd_cache else "memory")
            if prefix_cache and prefix_cache[1] in ("memory", "ssd", "adaptive-ssd"):
                job.prefix_config = dict(scope=prefix_cache[0])
                if prefix_cache[1] in ("ssd", "adaptive-ssd") and self.prefix_disk:
                    job.prefix_config["directory"] = str(self.prefix_disk.root)
                    if prefix_cache[1] == "adaptive-ssd":
                        job.prefix_config["adaptive"] = True
        if kind=="chat" and sink is not None and args.get("precision") in ("source","desktop"):
            job.args["precision"]=args["precision"]
        if kind=="chat" and sink is not None and args.get("embedding") is True:
            job.args.update(embedding=True,precision="source")
        if kind=="chat" and sink is not None and args.get("contract"):
            # This is a validated API contract, never an executable client callback.
            job.args["contract"] = args["contract"]
        if (kind == "tts" and job.args["model"] == SYSTEM and job.args["voice"] == "auto"
                and getattr(self, "voices", None) is not None):
            job.args["voice"] = self.voices.automatic_system_voice(job.args["text"])
        if kind=="tts" and (sink is None or client) and job.args["stream"] and args.get("direct") is True:
            job.args["direct"] = True
            if client and job.args["model"] == SYSTEM and args.get("retrySlowVoice") is True:
                job.args["retrySlowVoice"] = True
        job.interactive = sink is None and kind in ("chat","tts","asr") and args.get("voiceTurn") is True
        if client:
            job.interactive = not job.background
        with self.condition:
            if self.restart_ticket:
                raise RunError("正在重启更新，请稍后重试。")
            if self.quality and kind == "chat" and probe_bits is None:
                if job.args["model"] in self.engines.models:
                    self.quality.refresh(job.args["model"])
                else:
                    self.quality.check_current()
            self._configure(job)
            if client:
                self._client_policy(job, precision)
            if prepare:
                if not client or kind not in ("chat","tts") or not self.idle or self.busy or self.queue:
                    raise RunError("暂不预热，已为当前任务保留资源。")
                _, _, _, pressure = self._read()
                if pressure != "normal":
                    raise RunError("当前内存不足，已跳过预热。")
            if probe_bits is not None:
                if kind != "chat" or job.args["model"] == "auto" or sink is None:
                    raise RunError("请选择本机已有的对话模型。")
                name = job.args["model"]
                job.probing = True
                job.variants = self.bank.available() if self.bank else {}
                job.precision_modes[name] = str(probe_bits) if probe_bits else "source"
                job.adaptive = False
                job.on_demand.clear()
            job.deep = self.deep
            if self.paused or self.stopping or self.suspended:
                raise RunError("已暂停，请先恢复接单。")
            if task_id in self.recent or any(t.id == task_id for t in [*self.queue, *self.busy.values()]):
                raise RunError("任务编号重复。")
            # An admitted movie already owns its subtitle pass. Never lose
            # the completed frames because other apps filled the waiting list.
            caption = (kind=="asr" and journal is not None and journal.job is not None
                       and journal.job.kind=="video")
            job.ledger=self.accounts.totals.get(job.account)
            if not caption and self.accounts.full(job.account, self.queue):
                raise QueueFull("当前应用的排队名额已满，请稍后再试。")
            if not caption and self.queue_full(background=job.background):
                raise QueueFull("队列已满，请稍后再试。")
            if kind=="chat" and self.engines.models.get(job.args["model"],{}).get("system"):
                if journal or restore or (job.background and not job.probing):
                    raise RunError("系统模型不支持断点恢复，请使用实时对话。")
                persist=False
            if restore is not None:
                record,state=restore
                record.populate(job,state)
                record.announce(job)
            elif journal is not None:
                journal.attach(job)
            elif (persist and self.keep_tasks and self.recovery and sink is None
                    and not job.interactive and not job.args.get("direct")):
                try:
                    self.recovery.begin(job)
                    job.provisional_autosave=(kind=="chat" and job.args["model"]=="auto" and not job.background)
                except (OSError,ValueError,RunError):
                    self.emit(dict(event="notice",message="无法保存进度，本次任务仅在当前会话运行。"))
            self.recent.append(task_id)
            self.queue.append(job)
            if kind == "quantize":
                self._send(job, "queued", model=job.args["model"], bits=job.bits)
            else:
                self._send(job, "queued")
            self.condition.notify_all()
        return job

    def cancel(self, task_id):
        with self.condition:
            for job in self.queue:
                if job.id == task_id:
                    self.queue.remove(job)
                    job.cancel.set()
                    if self.counting is job:
                        self.engines.meter.stop(owner=job.cancel)
                    job.discard()
                    self._send(job, "cancelled")
                    if job.waits_for and not any(q.waits_for==job.waits_for for q in self.queue):
                        self.cancel(job.waits_for)
                    self.condition.notify_all()
                    return True
            for job in self.busy.values():
                if job.id == task_id:
                    job.stage = "正在停止"
                    force = self.suspended or self.paused or self.stopping or not self.idle
                    if (job.kind == "chat" and not force and (not job.background or job.batch)
                            and (job.cursor or job.prefilling) and not job.preparing
                            and not job.maintenance and not job.probing and not job.args.get("embedding")
                            and not job.yield_requested.is_set() and not job.cancel.is_set()
                            and not job.next_bits and self._read()[3] == "normal"):
                        # Stop delivery immediately regardless of transport. Only
                        # a synchronized handoff can keep weights, never private KV.
                        job.stop_at_boundary = job.interrupted = True
                        job.cache_limit = 0
                        job.yield_requested.set()
                    elif force or not job.stop_at_boundary:
                        job.cancel.set()
                    self.condition.notify_all()
                    return True
        return False

    def background(self, task_id):
        """Let a foreground job of the same kind preempt explicitly backgrounded work."""
        with self.condition:
            for job in [*self.queue,*self.busy.values()]:
                if (job.id==task_id and job.sink is None and not job.interactive
                        and job.window.get("engine")!="foundation"
                        and not self.engines.models.get(job.args.get("model"),{}).get("system")):
                    job.background=True
                    if job.record:
                        job.record.flush(job,force=True)
                    self.condition.notify_all()
                    break

    def release_idle(self):
        with self.condition:
            if self.releasing:
                return
            start=time.monotonic()
            probe = self.busy.get("chat")
            if probe and probe.maintenance:
                probe.cancel.set()
                self.condition.wait_for(lambda: self.busy.get("chat") is not probe, timeout=3)
            pids,before,free,_=self._read()
            for kind,engine in (("chat",self.engines.chat),("tts",getattr(self.engines,"voice",None))):
                if engine and kind not in self.busy and engine.model:
                    engine.unload()
            after,_,available,_=self._read()
            exited=[k for k,p in pids.items() if p not in after.values() and k in ("chat","tts") and k not in self.busy]
            self.last_release=dict(exited=len(exited),before={k:before.get(k) for k in exited},
                cause="idleOnly",availableBefore=free,availableAfter=available,
                elapsedMs=round((time.monotonic()-start)*1000))
            self.condition.notify_all()

    def suspend(self):
        with self.condition:
            if self.paused or self.stopping or self.suspended:
                return
            self.suspended=True
            if self.quality:
                self.quality.cancel()
            self.reason="已暂停，保留本次会话的任务"
            for job in self.busy.values():
                job.interrupted=False
                job.stage="正在暂停并保存进度"
                job.yield_requested.set()
            self.condition.notify_all()

    def pause(self):
        with self.condition:
            if self.paused:
                return
            self.suspended = False
            self.paused = self.releasing = True
            if self.quality:
                self.quality.cancel()
            pids, footprints, available, _ = self._read()
            self.release_before = (pids, footprints, available, time.monotonic())
            self.last_release = None
            for task in [*self.queue, *self.busy.values()]:
                self.cancel(task.id)
            self.reason = "正在停止本应用的任务"
            self.condition.notify_all()

    def resume(self):
        with self.condition:
            if self.releasing or self.stopping:
                raise RunError("引擎仍在退出，请等待释放完成。")
            if self.suspended:
                for task in self.queue:
                    task.requeued=time.monotonic()
                self.suspended=False
            self.paused = False
            self.reason = ""
            self.condition.notify_all()

    def close(self):
        if hasattr(self.engines, "meter"):
            self.engines.meter.stop(closing=True)
        with self.condition:
            # A normal app quit preserves journalled desktop or explicit API work.
            # Give workers a chance to report a final committed boundary, then
            # detach their durable directories from the cancellation path.
            if any(t.record for t in [*self.queue,*self.busy.values()]):
                self.suspend()
                self.condition.wait_for(lambda:not any(t.record for t in self.busy.values()),timeout=2.5)
                for t in [*self.queue,*self.busy.values()]:
                    if t.record and not t.cancel.is_set():
                        if t in self.queue:
                            t.record.flush(t,force=True)
                        t.record.frozen=True
            self.pause()
            self.stopping = True
            self.condition.notify_all()
        self.thread.join(timeout=10)
        if self.thread.is_alive():
            raise RunError("工作进程未在时限内退出。")

    def _run(self, job):
        def progress(event, **info):
            with self.condition:
                if job.cancel.is_set():
                    raise Cancelled
                if event == "selectMotion":
                    # The final denoising step is the only permitted change.
                    # Keep the decision if this step needs to be replayed.
                    _, used, available, pressure = self._read()
                    if job.yield_requested.is_set() or pressure in ("warning","critical"):
                        raise Yielded
                    if not job.final_bits:
                        occupied = sum(max(j.charge,used.get(k) or 0) for k,j in self.busy.items())
                        if "chat" not in self.busy:
                            occupied += used.get("chat") or 0
                        job.final_bits = 6 if job.fixed_tail else final_precision(
                            job.adaptive,pressure,available,self.cap-occupied)
                    return job.final_bits
                if event == "stage":
                    job.stage = info["label"]
                    if "calibration" in info:
                        report=info["calibration"]
                        row=self.engines.models[job.args["model"]]
                        row["calibration"]=report
                        if report.get("reason") == "idle":
                            self.idle_probe = (self.engines.chat.pid, job.args["model"], job.bits,
                                               job.calibration, report["required"])
                        elif report.get("reason") != "interrupted":
                            self.idle_probe = None
                        if report["status"]=="calibrated":
                            row["layerSavings"]=[n//MIB for n in report["savings"]]
                            job.swap_bytes=report["workspace"]+128*MIB
                            job.restore_bytes=max(report["savings"])
                        else:
                            row.pop("layerSavings",None)
                            job.adaptive=False
                            job.target=0
                    if "precision" in info:
                        change = info["precision"]
                        self.history.append(dict(kind=job.kind, event="precision", model=job.args["model"],
                                                 **change))
                        if job.kind == "chat":
                            # The reservation may already include a warm tier.
                            # Recompute from the base instead of counting it twice.
                            name = job.args["model"]
                            row = self.engines.models[name]
                            base = chat_charge(self.engines.models,name,change["level"])
                            context,bits = job.window.get("context"),job.window.get("kvBits")
                            cost = window_charge(row,base,context,bits)
                            job.charge = cost + job.batch_reserve
                            job.window["bytes"] = cost
                            if "kvReliefBytes" in job.window:
                                job.window["kvReliefBytes"] = max(0,cost-window_charge(row,base,context,8))
                        else:
                            job.charge = max(0, job.charge - change["before"] + change["after"])
                    self.condition.notify_all()
                if job.record:
                    if event=="frame":
                        job.record.remember_frame(job,info)
                    if event=="videoInfo":
                        job.progress["total"]=info["total"]
                    if event in ("stage","delta"):
                        job.record.flush(job,force=bool(info.get("saved") or info.get("committed") or
                                                       job.kind=="video" or event=="delta" and job.cursor==1))
                if not job.stop_at_boundary:
                    self._send(job, event, **info)

        status, result = "done", {}
        try:
            if job.cancel.is_set():
                raise Cancelled
            result = self.engines.run(job, progress)
            # Hash completed media on this worker before the short journal
            # commit. The scheduler remains available to other clients.
            prepare_result = getattr(job.record, "prepare_result", None)
            if prepare_result and not job.cancel.is_set():
                prepare_result(job)
            if (job.kind=="asr" and job.sink is None and not job.interactive and
                    self.notebook and "noteTitle" in job.args):
                # Capture before the original recovery record is retired.
                self.notebook.capture(job,result)
            if job.kind == "chat" and job.reloads:
                result["reloads"] = job.reloads
        except Cancelled:
            status = "cancelled"
        except Advance:
            status = "advance"
        except Yielded:
            # Preparation is only a hint. Never restart it after real work
            # requested the lane or the machine asked us to release memory.
            status = "cancelled" if job.preparing else "deferred"
        except IntegrityError as exc:
            with self.condition:
                if exc.model in self.installed:
                    self.installed.remove(exc.model)
            status, result = "failed", {"message": str(exc), "reason":"integrity"}
        except RequestRejected as exc:
            status, result = "failed", dict(message=str(exc), **exc.detail)
        except RunError as exc:
            status, result = "failed", {"message": str(exc)}
        except Exception:
            if os.getenv("MICA_DIAGNOSTICS") == "1":
                traceback.print_exc()
            status, result = "failed", {"message": "执行失败，请检查本地资源后重试。"}
        with self.condition:
            if job.cancel.is_set() or job.stop_at_boundary:
                if job.kind in ("tts","video","generate") and "path" in result:
                    try:
                        extension = {"tts":".wav","video":".m4a","generate":".mp4"}[job.kind]
                        (self.engines.temp / (job.id + extension)).unlink(missing_ok=True)
                    except OSError:
                        pass
                status, result = "cancelled", {}
            if status=="deferred" and job.window.get("engine")=="foundation":
                # System sessions cannot replay partial output or a KV snapshot.
                status, result = "failed", dict(reason="notResumable",
                    message="系统模型已中断，不能重放已生成内容，请重试。")
            if status == "deferred" and job.budget_exhausted:
                status, result = "failed", dict(reason="budget_exhausted",
                    message="实际内存占用超过本次运行预算，已停止重载。请提高预算或选择更小的模型。")
            if job.kind == "quantize":
                if status == "done":
                    try:
                        if self.storage:
                            self.storage.check_copy(job)
                        self.bank.finish(job)
                    except (OSError, RunError) as exc:
                        status = "failed"
                        result = {"message": str(exc) if isinstance(exc, RunError)
                                  else "无法保存副本，源权重已保留。"}
                if status!="deferred":
                    job.percent=0
            if job.record and status in ("advance","deferred"):
                job.record.flush(job,force=True)
            voice = getattr(self.engines, "voice", None)
            if job.kind=="tts" and voice and (status!="done" or not self.idle):
                voice.unload()
            self.busy.pop(job.kind)
            if job.maintenance:
                self.next_probe = time.monotonic() + 3
                self.condition.notify_all()
                return
            if status == "advance":
                job.started = job.charge = 0
                job.requeued = time.monotonic()
                job.stage = "等待" + label(job.cursor)
                job.wait_code = "nextStage"
                job.advancing = True
                job.yield_requested.clear()
                self.queue.append(job)
                self.condition.notify_all()
                return
            if status == "deferred":
                job.started = job.charge = 0
                job.resumed += 1
                job.wait_code = "handoff"
                if job.kind == "tts" and job.checkpoint is not None:
                    job.checkpoint.deferred(job.cursor)
                job.requeued = time.monotonic()
                job.yield_requested.clear()
                job.stage = (f"保留 {job.cursor} 个 token，切换至 {job.next_bits} 位" if job.next_bits
                             else "保留已生成内容，正在调整 KV 缓存" if job.kv_pending
                             else f"已保存 {job.cursor} 个 token，等待内存" if job.kind=="chat"
                             else f"已完成 {job.cursor} 帧，等待资源" if job.kind=="video"
                             else f"已让出内存，等待{label(job.cursor)}" if job.kind=="generate"
                             else f"保留 {job.cursor} 段语音，等待内存" if job.kind=="tts" and job.cursor
                             else "已释放内存，等待重试")
                if self.suspended:
                    job.stage = ("已暂停，已在本机保存进度" if job.record and not job.record.warned
                                 else "已暂停，进度保留在本次会话" if job.cursor else "已暂停，恢复时重试")
                elif job.kept_worker and not job.kv_pending:
                    job.stage = f"为前台任务让行，保留 {job.cursor} 个 token"
                event_type="handoff" if job.kept_worker else "yield"
                self.history.append(dict(kind=job.kind, event=event_type, cursor=job.cursor,
                                         cachedTokens=job.saved_tokens))
                self.queue.append(job)
                self._send(job,"stage", label=job.stage, deferred=True, cursor=job.cursor,
                           cachedTokens=job.saved_tokens, keptWorker=job.kept_worker)
                self.condition.notify_all()
                return
            if status=="failed" and job.record and job.cursor and job.kind!="quantize":
                job.record.retry_later()
            job.discard()
            if (status=="done" and job.kind=="chat" and self.timings and not job.preparing and not job.probing
                    and not job.batch and not job.args.get("embedding")):
                self.timings.record(job,result)
            self._send(job, status, **result)
            self.condition.notify_all()

    def _request_copy(self, job, *, wait):
        """Convert once on an explicit desktop opt-in. Caller holds condition."""
        name=job.args.get("model")
        if (job.kind!="chat" or job.sink is not None or name not in job.on_demand
                or not self.bank or name not in self.installed or job.cancel.is_set()
                or job.precision_modes.get(name)!="auto"):
            return False
        if (name,4) in self.bank.versions:
            if (name,4) in job.manual_copies:
                return False
            job.variants[name,4]=self.bank.versions[name,4]["bytes"]
            job.on_demand.discard(name)
            return wait
        pending=next((q for q in [*self.queue,*self.busy.values()]
                      if q.automatic_copy and q.args["model"]==name and not q.cancel.is_set()),None)
        if not pending:
            if (self.bank.selected.get(name)!=ON_DEMAND or self._preparing(name)
                    or self.queue_full(background=True)):
                return False
            # Do not produce a file that cannot run even on an idle machine.
            voice=self._asr_budget()
            charge=reservations(self.engines.models[name]).get("4")
            if not charge or charge+voice>self.cap:
                return False
            try:
                pending=self.submit("auto-"+uuid.uuid4().hex, "quantize",
                                    dict(model=name,bits=4,useAuto=True),persist=bool(job.record))
                pending.automatic_copy=True
                # Consume consent before the worker can start. Cancelling a
                # conversion must never schedule a hidden retry next turn.
                self.bank.save(name,"auto")
            except RunError as error:
                if pending:
                    self.cancel(pending.id)
                job.on_demand.discard(name)
                self.emit(dict(event="notice",message="无法自动量化。"+str(error)))
                return False
        job.on_demand.discard(name)
        if wait:
            job.waits_for=pending.id
            job.stage="等待本机生成 4 位副本"
            self._send(job,"stage",label=job.stage)
        return True

    def _idle_speech_bytes(self, footprints):
        voice = getattr(self.engines, "voice", None)
        if voice and voice.model == SYSTEM and "tts" not in self.busy and voice.pid:
            return max(voice.charge, footprints.get("tts") or 0)
        return 0

    def _plan(self, task, available, pressure, footprints, now, *, releasing=None, keep_voice=False):
        """Preview a handoff with exactly the same policy as final admission.

        The background lane goes away, but its weights and measured footprint
        remain resident. No capacity is borrowed from unrelated workers.
        """
        engine = self.engines.chat
        busy = self.busy
        if releasing:
            busy = {k: v for k, v in busy.items() if v is not releasing}
        if keep_voice:
            busy = dict(busy, tts=self.engines.voice)
        ceiling, room = self.accounts.memory(task.account, busy, footprints)
        return plan(task, models=self.engines.models, installed=self.installed,
                    owner_limit=ceiling, owner_room=room,
                    asr_reserve=self._asr_budget(),
                    preference="compact" if self.conserve else self.preference,
                    cap=self.cap, available=available, timings=self.timings,
                    pressure=pressure, busy=busy, warm=engine.model if engine.pid else "",
                    warm_bits=getattr(engine, "bits", 0),
                    warm_charge=(releasing.charge if releasing and not releasing.maintenance
                                 else getattr(engine, "charge", 0)),
                    warm_level=(getattr(engine, "precision", None) or {}).get("level", 0),
                    restore_warm=bool(self.relaxed_since and now-self.relaxed_since >= RESTORE_DELAY),
                    footprints={k: v or 0 for k, v in footprints.items()})

    def _preempt(self, task, other, available, pressure, footprints, now):
        if (task.background or not other or task.waits_for
                or (pressure=="normal" and now < other.protected_until and task.kind not in ("asr","tts"))
                or other.yield_requested.is_set() or other.cancel.is_set()):
            return
        # A desktop meeting already checkpoints complete clips. Let a spoken
        # question take the ASR slot without making the user visit the queue.
        # Keep the original priority on return, even when recovery is disabled.
        meeting = (task.interactive and task.kind == other.kind == "asr"
                   and task.sink is None and other.sink is None and not other.interactive
                   and "noteTitle" in other.args)
        if not (other.background or meeting):
            return
        keep = False
        if other.kind == "chat" and not other.next_bits and pressure == "normal":
            engine = self.engines.chat
            incoming = task.args["model"]
            # Interrupt only after the worker announces chunk boundaries.
            # Startup, integrity checks and calibration do not have a checkpoint.
            if (not other.cursor and not other.prefilling and incoming in ("auto", other.args["model"])
                    and now-other.started < 5):
                return
            choice = self._plan(task, available, pressure, footprints, now, releasing=other)
            if choice.action in ("reject", "wait"):
                return
            keep = bool(self.idle and (other.cursor or other.prefilling) and available is not None and engine.pid
                        and choice.action == "run" and choice.model == other.args["model"] == engine.model
                        and choice.bits == other.bits == getattr(engine, "bits", 0))
            if keep and not other.batch:
                committed = sum(max(job.charge, footprints.get(k) or 0)
                                for k, job in self.busy.items() if job is not other)
                committed += self._idle_speech_bytes(footprints)
                headroom = min(available - 1024*MIB - self._asr_budget(),
                               self.cap - committed - choice.amount - self._asr_budget())
                other.cache_limit = max(0, min(MAX_BYTES, headroom // 2))
        other.interrupted = keep
        other.yield_requested.set()
        other.stage = "正在为语音对话保存进度" if task.interactive else "正在为前台任务保存进度"

    def _calibrate_if_idle(self, now, available, pressure, footprints):
        """Use only an already warm worker and the unspent part of its idle window.

        Count the workspace against both physical availability and our budget.
        A newer request can stop the probe at a layer boundary. No token, KV,
        user message, transcript or persistent task is involved.
        """
        if self.idle_probe is None or self.queue or self.busy or self.stopping or self.releasing:
            return
        engine = self.engines.chat
        pid, name, bits, request, required = self.idle_probe
        if not pid or pid != engine.pid or name != engine.model or bits != engine.bits:
            self.idle_probe = None
            return
        elapsed = now - engine.last
        if (now < self.next_probe or elapsed < 2 or self.idle - elapsed < 4 or engine.saved_key
                or pressure != "normal" or available is None or name not in self.installed):
            return
        base = max(engine.charge, footprints.get("chat") or 0)
        idle = self._idle_speech_bytes(footprints)
        if getattr(self.engines, "voice", None) and self.engines.voice.pid and not idle:
            return
        remaining = min(self.cap - base - idle, available - 384*MIB) - self._asr_budget()
        if remaining < required:
            return
        task = Task("idle-"+uuid.uuid4().hex, "chat",
                    dict(model=name, messages=[], maxTokens=0, temperature=0),
                    background=True, sink=lambda _:None, maintenance=True,
                    started=now, stage="空闲校准", bits=bits, adaptive=True, charge=base+required,
                    calibration=dict(request, headroom=remaining, deferProbe=False))
        self.busy["chat"] = task
        threading.Thread(target=self._run, args=(task,), name="idle-calibration", daemon=True).start()

    def _count_before_dispatch(self, task, decision):
        """Only long/near-limit auto windows pay for a tokenizer. No model loads here."""
        if task.counting:
            return True
        if (task.kind!="chat" or task.args.get("contextWindow") or task.prefix or task.resumed
                or task.batch or task.preparing or task.maintenance or task.probing
                or task.args.get("embedding") or not hasattr(self.engines,"meter")
                or decision.action not in ("run","evict") or not decision.window
                or decision.window.get("engine") not in ("mlx","llama.cpp")):
            return False
        key=decision.model
        row=self.engines.models[key]
        if not row.get("kvBytesPerToken"):
            return False
        from .memory_plan import input_bound
        estimate=input_bound(task.args)
        if (estimate<=(row.get("context") or 4096) and estimate<=decision.window["context"]
                and not (decision.window.get("kvBits")==8 and estimate>2048)):
            return False
        tag=(key,decision.bits,row.get("revision"))
        if tag in task.count_attempts or tag in task.prompt_counts or len(task.count_attempts)>=2:
            return False
        task.stage="正在核对实际输入长度"
        task.wait_code="counting"
        if self.counting is not None:
            return True
        task.count_attempts.add(tag)
        task.counting=True
        self.counting=task
        query=dict(task.args,contextWindow=decision.window["trainedContext"],overflow="reject",_countCancel=task.cancel,
                   _countScope=task.count_scope or task.client or ("desktop" if task.sink is None else "api"))
        engine=self.engines.chat
        lease=None
        if (decision.action=="run" and "chat" not in self.busy
                and engine.pid and engine.model==key and getattr(engine,"bits",None)==decision.bits
                and hasattr(engine,"count_idle")):
            # A tiny maintenance job owns both pipes until the response is drained.
            lease=Task("count-"+uuid.uuid4().hex,"chat",dict(model=key),maintenance=True,
                       counting=True,started=time.monotonic(),charge=engine.charge,bits=decision.bits)
            self.busy["chat"]=lease
        def work():
            count=None
            started=time.monotonic()
            try:
                if lease:
                    count=engine.count_idle(lease,query["messages"])
                elif not task.cancel.is_set():
                    model,folder=self.engines.weights(key,decision.bits)
                    measured=self.engines.meter.measure(model,folder,query)
                    if measured.get("contextChecked"):
                        count=measured["promptTokens"]
            except Exception:
                # The normal worker still verifies prompt + output against its actual context.
                pass
            finally:
                with self.condition:
                    if lease and self.busy.get("chat") is lease:
                        self.busy.pop("chat")
                    if (any(q is task for q in self.queue) and self.engines.models.get(key) is row
                            and not task.cancel.is_set() and not self.stopping):
                        if type(count) is int and 0<count<=2**31:
                            task.prompt_counts[tag]=count
                            task.metrics["countWarm"]=bool(lease)
                        task.metrics["countMs"]=task.metrics.get("countMs",0)+round((time.monotonic()-started)*1000)
                    task.counting=False
                    self.counting=None
                    self.condition.notify_all()
        threading.Thread(target=work,name="count-window",daemon=True).start()
        return True

    def _tick(self):
        now = time.monotonic()
        engine = self.engines.chat
        pids, footprints, available, pressure = self._read()
        voice = getattr(self.engines, "voice", None)
        for job in self.busy.values():
            self._sample(job,footprints)
        if voice and voice.model and "tts" not in self.busy:
            pressured = pressure in ("warning","critical")
            if self.paused or self.suspended or not voice.pid or pressured or now-voice.last >= min(self.idle,30):
                previous_pid, previous_size, previous_free = voice.pid, footprints.get("tts"), available
                voice.unload()
                pids, footprints, available, pressure = self._read()
                if previous_pid and not self.paused and previous_pid not in pids.values():
                    self.last_release = dict(exited=1, before={"tts":previous_size},
                        cause="suspended" if self.suspended else "pressure" if pressured else "idle", availableBefore=previous_free,
                        availableAfter=available, elapsedMs=round((time.monotonic()-now)*1000))
                self.condition.notify_all()
        idle = "chat" not in self.busy and (engine.model or engine.pid)
        if idle and getattr(engine, "saved_key", "") and not any(
                job.resume_key == engine.saved_key for job in self.queue):
            engine.drop_checkpoint()
        # A same-worker KV rebuild releases the old context at the handoff.
        # Do not pin the worker during pressure if it cannot continue right away.
        reuse_kv_worker = bool(idle and pressure=="warning" and not self.busy and len(self.queue)==1
                               and self.queue[0].kv_pending and self.queue[0].kept_worker
                               and not self.queue[0].background and available is not None
                               and available>=1400*MIB and self.queue[0].args["model"]==engine.model
                               and self._plan(self.queue[0],available,pressure,footprints,now).action=="run")
        if idle and (self.paused or self.suspended or not engine.pid
                     or pressure=="critical" or (pressure=="warning" and not reuse_kv_worker)
                     or now-engine.last >= self.idle):
            if not self.paused:
                self.reason = ("内存压力回收" if pressure in ("warning", "critical") else
                               "空闲自动释放" if engine.pid else "引擎已退出")
            cause = "pressure" if pressure in ("warning","critical") else "idle"
            previous_pid, previous_size, previous_free = engine.pid, footprints.get("chat"), available
            engine.unload()
            pids, footprints, available, pressure = self._read()
            if previous_pid and not self.paused and previous_pid not in pids.values():
                self.last_release = dict(exited=1, before={"chat":previous_size},
                    cause="suspended" if self.suspended else cause,
                    availableBefore=previous_free,availableAfter=available,
                    elapsedMs=round((time.monotonic()-now)*1000))
                self.condition.notify_all()
        if self.releasing and self.counting is None and not self.busy and not pids:
            before_pids, before, previous_available, start = self.release_before
            self.last_release = dict(exited=len(before_pids), before=before,
                                     availableBefore=previous_available, availableAfter=available,
                                     elapsedMs=round((time.monotonic()-start)*1000))
            self.releasing = False
            self.reason = "本应用的推理进程已全部退出"
            self.emit(dict(event="released", **self.last_release))
        if self.suspended:
            for task in self.queue:
                task.wait_code = "paused"
                task.stage=("已暂停，已在本机保存进度" if task.record and not task.record.warned
                            else "已暂停 · "+("恢复时从头重试" if task.resumed and not task.cursor else "等待继续"))
            return
        if self.paused:
            return
        active = self.busy.get("chat")
        if active and active.maintenance:
            if (pressure != "normal" or available is None or available < 384*MIB
                    or now - engine.last >= self.idle
                    or (footprints.get("chat") or 0) + self._idle_speech_bytes(footprints) > self.cap):
                active.cancel.set()
            elif self.queue and not active.counting:
                active.interrupted = True
                active.yield_requested.set()
            return
        self._calibrate_if_idle(now, available, pressure, footprints)
        if self.busy.get("chat") and self.busy["chat"].maintenance:
            return
        # Stability belongs to the resident model, not the length of a single
        # answer. A series of short turns must not leave it downgraded forever.
        warm_level=(getattr(engine,"precision",None) or {}).get("level",0)
        if warm_level and pressure=="normal" and available is not None and available>3000*MIB:
            self.relaxed_since=self.relaxed_since or now
        else:
            self.relaxed_since=0
        for kind, job in self.busy.items():
            if pressure == "critical" or (job.background and pressure == "warning"):
                if job.background and not job.yield_requested.is_set():
                    job.pressure_yields += 1
                    job.stable_since = 0
                job.interrupted = False
                job.yield_requested.set()
                job.stage = "因内存压力暂时退出"
            elif kind == "chat" and engine.model:
                other = sum(max(j.charge,footprints.get(k) or 0)
                            for k,j in self.busy.items() if k != "chat")
                other += self._idle_speech_bytes(footprints)
                cap_room = self.cap - other - max(job.charge,footprints.get("chat") or 0)
                _, personal = self.accounts.memory(job.account,self.busy,footprints,excluding=job)
                if personal is not None:
                    cap_room = min(cap_room, personal - max(job.charge,footprints.get("chat") or 0))
                # A small but positive balance after admission does not imply
                # system pressure. Avoid a spurious full-model switch as well
                # as a layer change when a client opts into a narrow ceiling.
                free = cap_room if cap_room < 0 else available
                if pressure == "warning" and cap_room < max(512*MIB, job.swap_bytes):
                    free = min(free, cap_room) if free is not None else cap_room
                current = (getattr(engine, "precision", None) or {}).get("level", 0)
                row = self.engines.models[job.args["model"]]
                relief = kv_relief(job,row,pressure,cap_room,now)
                if relief:
                    # Keep weights only when the measured footprint fits.
                    # A private compact checkpoint is part of the new 8-bit
                    # reservation. Never keep an uncompressed copy alongside it.
                    job.kv_pending = relief
                    job.kv_started = now
                    job.cache_limit = 0
                    job.interrupted = bool(self.idle and engine.pid and available is not None
                                           and available>=1400*MIB and footprints.get("chat")
                                           and footprints["chat"]+other<=self.cap)
                    if job.interrupted and row.get("engine","mlx")=="mlx" and not self.queue:
                        job.cache_limit=min(MAX_BYTES,(job.window.get("kvBytes") or 0)*17//32)
                    job.yield_requested.set()
                    job.stage = "保留已生成内容，正在调整 KV 缓存"
                    continue
                target = lighter_copy(job,row,pressure,free,current,now)
                if target:
                    job.next_bits = target
                    job.stage = f"正在退出并切换至 {target} 位"
                    job.yield_requested.set()
                else:
                    if pressure=="warning" and job.pressure_since and now-job.pressure_since>=3:
                        # Queue the work now. The scheduler will only pack
                        # after memory pressure has returned to normal.
                        self._request_copy(job,wait=False)
                    policy(job, pressure, available, now, budget_room=cap_room, current=current)
        for task in self.turns.order(self.queue, self.busy, now):
            if task.waits_for:
                if any(j.id==task.waits_for for j in [*self.queue,*self.busy.values()]):
                    continue
                key=(task.args["model"],4)
                if key not in self.bank.versions:
                    self.queue.remove(task)
                    task.discard()
                    self._send(task,"failed",message="所需的 4 位副本未生成，源模型已保留。")
                    continue
                task.variants[key]=self.bank.versions[key]["bytes"]
                task.waits_for=""
                task.requeued=now
            # A local quality pass consists of short, cancellable background turns.
            # Let its next turn wait for memory like other resumable work.
            patient = task.resumed or task.advancing or task.automatic_copy or task.probing or task.record
            timeout = self.wait_seconds * (10 if patient else 1)
            if now-(task.requeued or task.created) > timeout:
                self.queue.remove(task)
                if task.record and (task.resumed or task.cursor):
                    task.record.retry_later()
                task.discard()
                self._send(task, "failed", reason="queue_timeout", message="排队超时 · " + task.stage)
                continue
            if task.counting:
                continue
            self._preempt(task, self.busy.get(task.kind), available, pressure, footprints, now)
            speech = task.checkpoint if task.kind == "tts" and task.resumed else None
            if task.preparing and (pressure != "normal" or self.busy or len(self.queue) > 1):
                self.queue.remove(task)
                task.discard()
                self._send(task, "failed", message="当前资源不可用，已跳过预热。")
                continue
            if task.background and pressure in ("warning","critical"):
                task.wait_code = "memoryPressure"
                task.stable_since = 0
                if speech is not None:
                    speech.may_resume(now, False)
                task.stage = "等待内存恢复"
                continue
            if task.background and task.pressure_yields >= 2:
                # Flapping VM pressure must not repeatedly reload the same
                # large worker on every brief normal reading.
                task.stable_since = task.stable_since or now
                if now - task.stable_since < min(10, 2 * (task.pressure_yields-1)):
                    task.wait_code = "stabilizing"
                    task.stage = "等待系统内存稳定"
                    continue
            if task.resumed and (pressure == "critical" or (pressure == "warning" and not (task.next_bits or task.kv_pending))
                                 or any(j.yield_requested.is_set() for j in self.busy.values())):
                task.wait_code = "memoryPressure" if pressure in ("critical","warning") else "handoff"
                if speech is not None:
                    speech.may_resume(now, False)
                    task.stage = "等待内存恢复"
                continue
            if task.background and not task.promoted and any(not t.background and t.kind not in self.busy
                                       and t.waits_for!=task.id for t in self.queue):
                if speech is not None:
                    speech.may_resume(now, False)
                task.stage = "等待前台任务"
                task.wait_code = "foreground"
                continue
            room = available
            cached = voice and voice.model and "tts" not in self.busy
            reuse = cached and task.kind == "tts" and task.args["model"] == voice.model
            if reuse and room is not None:
                # The resident pages are already excluded from physical availability.
                room += min(voice.charge, footprints.get("tts") or 0)
            decision = self._plan(task, room, pressure, footprints, now)
            if self._count_before_dispatch(task,decision):
                continue
            if decision.action=="wait" and decision.reason=="等待当前应用释放内存配额":
                task.wait_code="clientMemory"
                task.stage=decision.reason
                continue
            if cached and not reuse and decision.action!="reject":
                # Only retain the small system helper if reserving its full cost
                # leaves the admission, model and precision exactly unchanged.
                # A busy lane is not a request for more memory. Recheck when
                # the foreground job can actually enter after a handoff.
                if not (voice.model == SYSTEM and task.client and task.kind in ("chat", "asr")
                        and (decision.action == "run" or task.kind in self.busy)
                        and pressure == "normal" and room is not None
                        and decision == self._plan(task, room, pressure, footprints, now, keep_voice=True)):
                    if task.preparing:
                        self.queue.remove(task)
                        task.discard()
                        self._send(task, "failed", message="语音仍在使用，已跳过预热。")
                        continue
                    voice.unload()
                    return
            if task.preparing and (pressure != "normal" or decision.action != "run"):
                # A speculative hint never evicts the active model or waits on pressure.
                self.queue.remove(task)
                task.discard()
                self._send(task, "failed", message="当前资源不可用，已跳过预热。")
                continue
            if speech is not None:
                ready = speech.may_resume(now, decision.action == "run")
                if not ready and decision.action == "run":
                    task.wait_code = "stabilizing"
                    task.stage = "等待内存稳定"
                    continue
            if decision.action == "evict":
                task.wait_code = "releaseIdle"
                engine.unload()
                self.reason = decision.reason
                return  # resample, then reconsider the same queue
            if (task.on_demand and not task.resumed and pressure!="critical"
                    and (decision.action=="reject" or (decision.action=="wait"
                         and decision.reason=="等待可用内存" and (not self.busy
                              or self._preparing(task.args["model"]))))
                    and self._request_copy(task,wait=True)):
                continue
            if decision.action == "wait":
                task.wait_code = ("busy" if task.kind in self.busy else "memoryPressure"
                                  if pressure in ("critical", "warning") else "capacity")
                if not task.background and decision.reason == "等待可用内存":
                    for other in self.busy.values():
                        if pressure=="normal" and now < other.protected_until and task.kind not in ("asr","tts"):
                            continue
                        if other.background or (task.kind in ("asr", "tts") and other.kind == "chat"):
                            other.interrupted = False
                            other.yield_requested.set()
                            other.stage = "正在为前台请求让出内存"
                task.stage = decision.reason
                continue
            self.queue.remove(task)
            if decision.action == "reject":
                if task.record and (task.resumed or task.cursor):
                    task.record.retry_later()
                task.discard()
                self._send(task, "failed", message=decision.reason, reason="admission")
                continue
            previous_bits = task.bits
            task.bits = decision.bits
            changed_copy = (task.kind == "chat" and task.resumed and previous_bits
                            and decision.bits != previous_bits)
            if changed_copy:
                change = dict(model=decision.model, beforeBits=previous_bits,
                              afterBits=decision.bits, cursor=task.cursor)
                task.reloads.append(change)
                self.history.append(dict(kind=task.kind, event="reload", **change))
            task.next_bits = 0
            task.pressure_since = 0
            changed_kv = False
            if task.kind == "chat":
                task.args["model"] = decision.model
                row=self.engines.models[decision.model]
                if row.get("system") and task.provisional_autosave:
                    # The user enrolled this live-only backend. Never save
                    # pseudo-token IDs as though they can be replayed later.
                    task.discard()
                task.provisional_autosave=False
                changed_kv = bool(task.prefix and task.window.get("kvBits")==16
                                  and decision.window.get("kvBits")==8)
                if changed_kv:
                    task.kv_started = task.kv_started or now
                    task.kv_change = dict(kvBeforeBits=16,kvChangeToken=task.cursor,
                                          kvChangeReason=task.kv_pending or "resume",
                                          kvReservationDelta=decision.window["kvReliefBytes"])
                    self.history.append(dict(kind="chat",event="kvPrecision",model=decision.model,
                                             kvBits=8,**task.kv_change))
                task.kv_pending = ""
                task.kv_warning_since = 0
                task.prompt_tokens = 0
                task.window=dict(decision.window)
                if task.window.get("kvBits")==8 or row.get("engine","mlx")!="mlx":
                    # Prefix snapshots are only compatible with the original MLX KV layout.
                    task.prefix_config={}
                task.planes=bool(row.get("planes"))
                task.adaptive = (task.adaptive and supports_layers(row)
                                 and task.precision_modes.get(decision.model, "auto") == "auto"
                                 and (not task.bits or task.bits == self.engines.models[decision.model]["bits"]))
                task.calibration={}
                if task.adaptive and not task.planes and self.bank and hasattr(self.bank,"root"):
                    headroom = max(0,min(self.cap,available or 0)-decision.amount)
                    _, personal = self.accounts.memory(task.account,self.busy,footprints)
                    if personal is not None:
                        headroom = min(headroom,max(0,personal-decision.amount))
                    task.calibration=dict(key=identity(row,self.machine.chip),
                                          directory=str(self.bank.root.parent/"calibration"),
                                          headroom=headroom if pressure=="normal" else 0,
                                          deferProbe=bool(task.client and self.idle and not task.background
                                                          and not task.resumed and not decision.level))
                task.target = decision.level
                if task.prefix_config:
                    spare = min(self.cap-decision.amount, (available or 0)-384*MIB)
                    _, personal = self.accounts.memory(task.account,self.busy,footprints)
                    if personal is not None:
                        spare = min(spare,personal-decision.amount)
                    task.prefix_config["budget"] = (max(0, min(MAX_ENTRY, spare//3))
                        if pressure == "normal" and not self.conserve and not task.resumed else 0)
                task.relaxed_since = self.relaxed_since if decision.level else 0
            task.choice = decision.reason
            task.interrupted=False
            task.kept_worker=False
            task.prefilling=False
            task.saved_tokens = task.cache_limit = 0
            task.charge = decision.amount
            task.started, task.stage = now, "正在启动"
            task.wait_code = ""
            if task.record:
                task.record.flush(task,force=True)
            self.busy[task.kind] = task
            self.turns.started(task)
            self.accounts.start(task,now)
            self.condition.notify_all()
            if task.advancing:
                task.advancing = False
            elif task.resumed:
                self.history.append(dict(kind=task.kind, event="resume", cursor=task.cursor))
                resume = ("KV 缓存已降至 8 位，正在恢复上下文" if changed_kv else
                          f"已切换到 {task.bits} 位，正在恢复上下文"
                          if changed_copy else "资源已恢复，正在继续")
                self._send(task,"stage",label=resume,resumed=task.resumed,
                           cursor=task.cursor,bits=task.bits,**({"kvBits":8} if changed_kv else {}))
            else:
                self._send(task, "started", choice=decision.reason, model=decision.model, bits=task.bits,
                           **({k:task.window[k] for k in ("engine","context","kvBits") if k in task.window}),
                           waitMs=round((now-task.created)*1000))
            threading.Thread(target=self._run, args=(task,), name=task.kind, daemon=True).start()

    def _dispatch(self):
        previous, sent, next_cache_check = None, 0, 0
        with self.condition:
            while True:
                wait = 1.0
                try:
                    self._tick()
                    now = time.monotonic()
                    if self.prefix_disk and now >= next_cache_check and "chat" not in self.busy:
                        next_cache_check = now + 300
                        try:
                            self.prefix_disk.entries()
                        except OSError:
                            pass  # Cache maintenance must not affect admission.
                    state = self._snapshot()
                    key = (state["tasks"], state["workers"], state["paused"], state["releasing"], state["warm"], state["warmVoice"],
                           state["precisionLibrary"], state["warmBits"], state["pressure"], state["idle"], state["preference"], state["installed"], state["adaptive"], state["deep"], state["adjustPinned"], state["ssdCache"],
                           state["suspended"],state["keepTasks"],state["conserve"],state["followPrecision"],state["receipt"],state["routes"])
                    interval = .35 if self.busy.keys() - {"chat"} else (
                        1 if self.busy or state["warm"] or state["warmVoice"] else 3)
                    if not state["workers"]:
                        # Model-free SDK hosts can sleep until the next telemetry
                        # update. Enqueue, release and shutdown signal the condition.
                        wait = self.empty_interval
                    if key != previous or now - sent >= interval:
                        self.emit({"event": "state", **state})
                        previous, sent = key, now
                except Exception:
                    if os.getenv("MICA_DIAGNOSTICS") == "1":
                        traceback.print_exc()
                    self.emit({"event": "error", "message": "调度状态异常，正在重试。"})
                if self.stopping and not self.releasing and not self.busy:
                    return
                self.condition.wait(.2 if self.queue or self.busy or self.releasing else wait)
