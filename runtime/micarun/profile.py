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
from .selection import LANGUAGES, member, measured, eligible, strength, regression

PROBE = "从一数到一百，按顺序写出每个整数和对应的中文大写，每行写一组。"
SCHEMA = 2
RECHECK_SECONDS = 600


def provisional(sample, total):
    """A busy GPU can depress a short cold-launch probe for a capable Mac."""
    rate = sample.get("tps", 0)
    return 0 < rate < (48 if total >= 12*GIB else 25)


def rank(models, state, sample, disk, language="zh", purpose="all", *, capacity_only=False, model_room=None):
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
    def size(row):
        return row.get("sizeB") or (row["bytes"] / 1e9) * 8 / (row["bits"] or 4)

    def versions(key):
        # Do not recommend a grade from another precision. A locked copy
        # follows the same constraint as the scheduler for the next request.
        source = models[key]["bits"]
        source = source if type(source) is int else 0
        info = state.get("precisionLibrary",{}).get(key,{})
        mode = info.get("mode")
        if mode and mode.isdigit():
            return [int(mode)] if int(mode)==source or mode in info.get("versions",{}) else []
        manual = info.get("manualCopies", [])
        extras = [int(k) for k in info.get("versions",{}) if k not in manual
                  and not regression(models[key],int(k),language)]
        return [source, *extras] if state.get("adaptive",True) or mode in ("auto","auto4") else [source]

    def fits(key,bits):
        row = models[key]
        bank = state.get("precisionLibrary",{}).get(key,{})
        charge = bank.get("reservations",{}).get(str(bits),row["estimateMiB"]*MIB)
        return (normal and charge <= headroom
                and (key in installed or not row.get("localOnly") and not row.get("imported")
                     and row["bytes"] + GIB <= disk and (model_room is None or row["bytes"] <= model_room)))

    def ranking(choice):
        key,bits = choice
        row = models[key]
        result = measured(row,bits,language) if key in installed else None
        match = purpose in result["passed"] if result else False
        return (match, result["score"] if result else 0, strength(row,bits), key in installed)

    choices = {key:[b for b in versions(key) if fits(key,b)] for key,row in models.items()
               if row["kind"]=="chat" and not row.get("starter")}
    # A special-purpose download can be suggested explicitly, but does
    # not join Auto. Never suggest a removed, failed or disabled candidate.
    ceiling = 4.5 if rate >= 48 and state["total"] >= 12*GIB else 1 if rate >= 25 else 0
    if capacity_only and not sample:
        # No invented benchmark. Offer a conservative option based on physical
        # memory, disk and the live budget even before a user requests a probe.
        ceiling = 4.5 if state["total"] >= 12*GIB and headroom >= 6*GIB else 1
    candidates = [(key,b) for key,bits in choices.items() for b in bits
                  if eligible(models[key],b,language)
                  and (size(models[key]) <= ceiling or key in installed and
                       measured(models[key],b,language) and rate >= 48)]
    pick, bits = max(candidates, key=ranking, default=(DEFAULT_MODEL, models[DEFAULT_MODEL]["bits"]))
    result = measured(models[pick],bits,language) if pick in installed and pick!=DEFAULT_MODEL else None
    specialty = [(k,b) for k,versions_here in choices.items() for b in versions_here
                 if k not in installed and "autoCandidate" not in models[k]
                 and purpose=="code" and models[k].get("specialty")=="code" and size(models[k])<=ceiling]
    if specialty and (not result or purpose not in result["passed"]):
        pick,bits = max(specialty,key=ranking)
        result = None
    if not normal:
        reason = "当前内存压力偏高或读数不可用，建议先用内置模型。"
    elif pick == DEFAULT_MODEL:
        reason = "优先保证响应速度和系统余量，先用内置模型即可。"
    elif result and purpose=="all":
        reason = "优先推荐该语言本机检查得分较高、符合内存预算的版本。"
    elif result and purpose in result["passed"]:
        reason = "这个精度通过了所选语言的对应样例，当前内存也足够。"
    elif result:
        reason = "这个精度满足所选语言的总分要求，对应用途样例未通过。"
    elif not member(models[pick]):
        reason = "目录中的代码专用模型。下载后可以手选，也可以检查后加入自动候选。"
    elif size(models[pick]) <= 1:
        reason = "适合基础对话，给其他应用留出内存。"
    else:
        reason = "适合日常写作和多轮问答，给系统留出内存。"
    provisional_rate = provisional(sample, state["total"])
    if normal and provisional_rate:
        reason = "本次测速偏慢，可能受其他任务影响。建议空闲时重测。"
    def scale(key):
        row = models[key]
        n = size(row)
        minimum, speed = (16,75) if n <= 8 else (24,100) if n <= 10 else (24,130)
        return (7.5 <= n <= 16 and rate >= speed and state["total"] >= minimum * GIB
                and row.get("specialty") not in ("code", "reasoning"))
    # Prefer models with known local conversion sizes or an installed copy.
    extra = sorted((key for key in choices if choices[key] and key != pick and scale(key)
                    and (key not in installed or any(eligible(models[key],b,language) for b in choices[key]))),
                   key=lambda k:(k not in installed, not models[k].get("precisionBytes"),
                                 size(models[k]), models[k]["bytes"]))[:3]
    return dict(recommended=pick, recommendedBits=bits, reason=reason, provisional=provisional_rate,
                language=language, purpose=purpose, passed=result["score"] if result else None,
                alternatives=extra, disk=disk,
                available=available, reserve=reserve, pressure=state["pressure"])


class Profile:
    def __init__(self,control,data):
        self.control = control
        self.path = Path(data) / "profile.json"
        self.current = ""
        self.sample = {}
        self.language, self.purpose = "zh", "all"
        self.first = True
        machine = control.machine
        self.identity = {"schema":SCHEMA,"chip":machine.chip,"total":machine.total,
                         "revision":control.engines.models[DEFAULT_MODEL]["revision"]}
        try:
            if self.path.is_symlink() or self.path.stat().st_size > 8192:
                return
            d=json.loads(self.path.read_text())
            identity = d.get("identity")
            if isinstance(identity, dict) and all(identity.get(k) == self.identity[k]
                                                  for k in ("chip", "total")):
                # Do not repeat onboarding after a bundled model change.
                self.first = d.get("first") is not False
            if identity == self.identity:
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

    def intent(self, msg):
        # These are session-only filters for the device sheet. They never
        # infer preferences from chat history or modify a pinned route.
        with self.control.condition:
            if msg.get("language") in LANGUAGES:
                self.language=msg["language"]
            if msg.get("purpose") in ("all","general","writing","code","follow","instruction"):
                self.purpose=msg["purpose"]

    def show(self, message=""):
        c=self.control
        with c.condition:
            state=c.snapshot()
            disk=shutil.disk_usage(self.path.parent).free
            room=c.storage.remaining() if getattr(c,"storage",None) else None
            recommendation=rank(c.engines.models,state,self.sample,disk,self.language,self.purpose,model_room=room)
            recommendation["modelRoom"]=None if room is None else max(0,room)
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
