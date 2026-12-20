"""One offline benchmark. No user prompts or inferred machine facts on disk."""
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
import uuid

from .engines import RunError
from .machine import GIB, MIB
from .planner import DEFAULT_MODEL

PROBE = "从一数到一百，按顺序写出每个整数和对应的中文大写，每行写一组。"
SCHEMA = 2
RECHECK_SECONDS = 600


def provisional(sample, total):
    """A busy GPU can depress a short cold-launch probe for a capable Mac."""
    rate = sample.get("tps", 0)
    return 0 < rate < (48 if total >= 12*GIB else 25)


def rank(models, state, sample, disk):
    """Conservative interactive default + optional capacity-oriented alternatives."""
    speech = state.get("asrReserve", models["whisper-base"]["estimateMiB"] * MIB)
    available = state["available"]
    reserve = speech + 384*MIB
    normal = state["pressure"] == "normal" and available is not None
    installed = set(state["installed"])
    # Capacity measured with the already resident calibration model still counted
    # against available memory. A future load must also pass live admission.
    headroom = min(state["cap"], available or 0) - reserve
    rate = sample.get("tps",0)
    tiers = (
        ("qwen3-4b-instruct", 12, 48),
        ("qwen3-06-8bit", 8, 25),
        (DEFAULT_MODEL, 0, 0),
    )
    def fits(key, minimum, speed):
        if key not in models or not normal:
            return False
        row = models[key]
        return (rate >= speed and state["total"] >= minimum*GIB and
                row["estimateMiB"]*MIB <= headroom and
                (key in installed or row["bytes"]+GIB <= disk))
    pick = next((key for key,ram,minimum in tiers if fits(key,ram,minimum)), DEFAULT_MODEL)
    if not normal:
        reason = "当前内存压力偏高或读数不可用，建议先用内置模型。"
    elif pick == DEFAULT_MODEL:
        reason = "优先保证响应速度和系统余量，先用内置模型即可。"
    elif pick == "qwen3-06-8bit":
        reason = "适合基础对话，给其他应用留出内存。"
    else:
        reason = "适合日常写作和多轮问答，给系统留出内存。"
    provisional_rate = provisional(sample, state["total"])
    if normal and provisional_rate:
        reason = "本次测速偏慢，可能受其他任务影响。建议空闲时重测。"
    extra = [key for key,ram,minimum in (("qwen3-8b-4bit",16,75),("qwen35-9b-8bit",24,100),
                                                ("qwen3-14b-4bit",24,130))
             if fits(key,ram,minimum)]
    return dict(recommended=pick, reason=reason, provisional=provisional_rate,
                alternatives=extra, disk=disk,
                available=available, reserve=reserve, pressure=state["pressure"])


class Profile:
    def __init__(self,control,data):
        self.control = control
        self.path = Path(data) / "profile.json"
        self.current = ""
        self.sample = {}
        self.first = True
        machine = control.machine
        self.identity = {"schema":SCHEMA,"chip":machine.chip,"total":machine.total,
                         "revision":control.engines.models[DEFAULT_MODEL]["revision"]}
        try:
            if self.path.is_symlink() or self.path.stat().st_size > 8192:
                return
            d=json.loads(self.path.read_text())
            if d.get("identity") == self.identity:
                self.first = d.get("first") is not False
                sample = d["sample"]
                if all(type(sample[k]) in (int,float) and math.isfinite(sample[k]) and sample[k] > 0
                       for k in ("tps","tokens","ms","peak","time")):
                    self.sample = {k:sample[k] for k in ("tps","tokens","ms","peak","time")}
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            pass

    def save(self):
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent,delete=False,mode="w") as f:
                json.dump(dict(identity=self.identity,sample=self.sample,first=self.first),f)
            Path(f.name).replace(self.path)
        except OSError:
            self.control.emit({"event":"notice","message":"检测已完成，但本次结果无法保存。"})

    def show(self, message=""):
        c=self.control
        with c.condition:
            state=c.snapshot()
            disk=shutil.disk_usage(self.path.parent).free
            recommendation=rank(c.engines.models,state,self.sample,disk)
            c.emit(dict(event="profile", sample=self.sample, current=self.current, first=self.first,
                        message=message, chip=state["chip"], total=state["total"], **recommendation))

    def finished_first(self):
        with self.control.condition:
            if self.first:
                self.first=False
                self.save()
                self.show()

    def start(self, force=False):
        c=self.control
        with c.condition:
            # Only recheck on the next startup. An idle app must not
            # spontaneously load a model after the user has released it.
            age = time.time() - self.sample.get("time", 0)
            stale = (provisional(self.sample, c.machine.total) and
                     (age < 0 or age >= RECHECK_SECONDS))
            if self.current or (self.sample and not force and not stale):
                self.show()
                return
            state=c.snapshot()
            # A pending journal must not trigger a cold benchmark at restart.
            # Let the user decide whether to continue or explicitly re-test.
            recovery = getattr(c,"recovery",None)
            if ((not force and recovery and recovery.pending) or
                    state["paused"] or state["tasks"] or state["pressure"] in {"warning","critical"} or
                    (state["available"] is not None and state["available"] < 2500*MIB) or
                    (state["warm"] and state["warm"]!=DEFAULT_MODEL)):
                self.show("保留当前任务和内存，空闲时可在模型库重新检测。")
                return
            self.current="probe-"+uuid.uuid4().hex
            self.show()
            try:
                c.submit(self.current,"chat",dict(model=DEFAULT_MODEL,maxTokens=40,temperature=0,
                         messages=[dict(role="user",content=PROBE)]),background=True,sink=self.receive)
            except RunError as exc:
                self.current=""
                self.show(str(exc))

    def receive(self, event):
        # Called under the controller's RLock. Never forward calibration text.
        if event.get("id")!=self.current or event["event"] not in ("done","failed","cancelled"):
            return
        self.current=""
        message=""
        if (event["event"]=="done" and event["tokens"]>=12 and event["tps"]>0 and
                not event.get("resumed") and event.get("visibleMs")):
            self.sample=dict(tps=event["tps"],tokens=event["tokens"],ms=event["visibleMs"],
                             peak=event["peakBytes"],time=int(time.time()))
            self.save()
        else:
            message="检测已跳过。可继续对话，也可稍后在模型库重测。"
        self.show(message)
