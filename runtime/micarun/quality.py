"""Private task probes. Only bounded measurements and pass/fail labels are persisted."""
import hashlib
import json
import math
from pathlib import Path
import queue
import re
import statistics
import threading
import time
import unicodedata
import uuid

from .calibration import identity
from .catalog import Cancelled, valid
from .engines import RunError, signature
from .precision import write_json
from .selection import LANGUAGES, member

SCHEMA = 1
TASKS = ("instruction", "general", "follow", "code", "writing")
PAIRED_TASKS = TASKS + ("lookup",)
PAIR_WINDOW = 2048
PAIR_VERSION = 1


def lookup(language):
    """Same synthetic inventory in every language. The target is in the middle."""
    question = {"zh":"请查表，返回编号 K047 的取件码。只输出四位数字。",
                "en":"Find the pickup code for K047 in the table. Output only its four digits.",
                "ja":"表から K047 の受取番号を探し、4 桁の数字だけ答えてください。",
                "ko":"표에서 K047의 수령 코드를 찾아 네 자리 숫자만 출력하세요."}[language]
    records = [f"K{n:03d} | {1000 + (911*n+29)%8963}" for n in range(108)]
    records[47] = "K047 | 7294"
    return [dict(role="user", content="\n".join([*records, question]))]


def comparison_modes(row,bits):
    source=row["bits"] if type(row["bits"]) is int else 0
    if (row.get("engine","mlx") not in ("mlx","llama.cpp") or row.get("system") or
            (row.get("trainedContext") or row.get("context") or 0)<PAIR_WINDOW):
        return []
    modes=[("source",source,16)] if source!=bits else []
    modes.append(("regular",bits,16))
    if row.get("kv8") and row.get("kvBytesPerToken"):
        modes.append(("compact",bits,8))
    return modes if len(modes)>1 else []

# These are short, falsifiable utility tasks. No model-generated code is run.
PROMPTS = {
    "zh": ("包裹 B-17 已到，A-29 还在路上。只输出已经送达的包裹编号。",
           "仓库有 54 本书，借出 17 本。还剩几本？只输出数字。",
           "请记住我的取件码是 R82。", "已记住。", "只输出刚才的取件码。",
           "Python 代码 print(sum([3, 4, 5])) 会输出什么？只写数字。",
           "把“周四的例会改到 15:30，在 B2 开会”改写为一句通知，保留时间和地点，不超过 45 字。"),
    "en": ("Parcel B-17 has arrived. A-29 is in transit. Output only the delivered parcel ID.",
           "A library had 54 books and lent 17. How many are left? Give just the number.",
           "Remember my pickup code R82.", "Got it.", "Return only my pickup code.",
           "What does Python print(sum([3, 4, 5])) output? Give just the number.",
           "Turn this into a one-sentence notice under 120 characters. Thursday's meeting moved to 15:30 in B2. Keep the time and room."),
    "ja": ("荷物 B-17 は配達済み、A-29 は輸送中です。配達済みの番号だけ出力してください。",
           "本が54冊あり、17冊貸しました。残りは何冊ですか。数字だけで答えてください。",
           "受取コードは R82 です。覚えてください。", "覚えました。", "先ほどの受取コードのみ出力してください。",
           "Python の print(sum([3, 4, 5])) が出力する数字だけを答えてください。",
           "木曜の会議は B2 で 15:30 からに変更。時刻と部屋を残し、60文字以内の案内文を一文で書いてください。"),
    "ko": ("택배 B-17은 배송 완료, A-29는 배송 중입니다. 도착한 택배 번호만 출력하세요.",
           "책 54권 중 17권을 빌려주었습니다. 몇 권이 남았나요? 숫자만 쓰세요.",
           "수령 코드는 R82입니다. 기억하세요.", "기억했습니다.", "방금 알려 준 수령 코드만 출력하세요.",
           "Python 코드 print(sum([3, 4, 5]))의 출력값을 숫자로만 답하세요.",
           "목요일 회의가 B2에서 15:30으로 변경되었습니다. 시간과 장소를 포함한 70자 이내의 공지 문장으로 다시 써 주세요."),
}


def cases(language):
    order, math_task, code, ack, recall, program, rewrite = PROMPTS[language]
    for task, text in zip(TASKS, (order, math_task, recall, program, rewrite)):
        turns = []
        if task == "follow":
            turns += [dict(role="user", content=code), dict(role="assistant", content=ack)]
        yield task, [*turns, dict(role="user", content=text)]


def correct(lang, task, text):
    value = unicodedata.normalize("NFKC", text).strip()
    if task == "writing":
        # Only check the explicit constraints, never claim to grade prose style.
        return ("15:30" in value and "B2" in value and "\n" not in value and
                len(value) <= {"zh":45, "en":120, "ja":60, "ko":70}[lang] and
                bool(re.search({"zh":"周四|星期四", "en":"[Tt]hu", "ja":"木曜", "ko":"목요"}[lang], value))
                and len(re.findall(r"[。.!?]", value)) <= 1)
    return value == {"instruction":"B-17", "general":"37", "follow":"R82", "code":"12", "lookup":"7294"}[task]


def aggregate(samples):
    passed = [x["task"] for x in samples if x["ok"]]
    results = [x for x in samples if not x.get("error")]
    def median(key, rows):
        values = [x[key] for x in rows if x.get(key)]
        return round(statistics.median(values), 2) if values else None
    return dict(tested=[x["task"] for x in samples], passed=passed, score=len(passed),
                eligible=len(results) == len(samples) and len(passed) >= 2,
                firstMs=median("ms", [x for x in results if not x["cold"]]),
                coldMs=median("ms", [x for x in results if x["cold"]]),
                tps=median("tps", results),
                peak=max([x.get("peak") or 0 for x in samples], default=0),
                errors=[x["task"] for x in samples if x.get("error")])


def _clean(group, tasks=TASKS):
    if not isinstance(group, dict) or set(group) != set(LANGUAGES):
        return False
    fields = {"tested", "passed", "errors", "score", "eligible", "firstMs", "coldMs", "tps", "peak"}
    for x in group.values():
        if not isinstance(x, dict) or set(x) != fields or x["tested"] != list(tasks):
            return False
        for key in ("passed", "errors"):
            items = x[key]
            if (not isinstance(items, list) or len(items) > len(tasks)
                    or any(item not in tasks for item in items) or len(items) != len(set(items))):
                return False
        if (type(x["score"]) is not int or x["score"] != len(x["passed"])
                or set(x["passed"]).intersection(x["errors"])
                or x["eligible"] is not (not x["errors"] and x["score"] >= 2)):
            return False
        if type(x["peak"]) is not int:
            return False
        for key in ("firstMs", "coldMs", "tps", "peak"):
            n = x[key]
            if n is not None and (type(n) not in (int, float) or not 0 <= n < 2**52 or not math.isfinite(n)):
                return False
    return True


class InterruptedProbe(RunError):
    pass


class Quality:
    """A single interruptible series, using the same admission queue as real work."""
    def __init__(self, control, data):
        self.c = control
        self.file = Path(data)/"model-quality.json"
        self.rows = {}
        self.comparisons = {}
        self.current = None
        self.running = ""
        self.thread = None
        self.stop = threading.Event()
        self.problem = {}
        try:
            if self.file.is_symlink() or self.file.stat().st_size > 4*1024*1024:
                return
            raw = json.loads(self.file.read_bytes())
            if not isinstance(raw,dict) or type(raw.get("schema")) is not int or raw.get("schema") != SCHEMA or not isinstance(raw.get("models"), dict):
                return
            pairs = raw.get("comparisons")
            self.comparisons = {k:v for k,v in pairs.items() if k in raw["models"] and isinstance(v,dict)} if isinstance(pairs,dict) else {}
            for name, record in raw["models"].items():
                if (name not in control.engines.models or not isinstance(record, dict)
                        or type(record.get("enabled")) is not bool or not isinstance(record.get("reports"),dict)
                        or type(record.get("checked",False)) is not bool or set(record)-{"enabled","checked","reports"}):
                    continue
                self.rows[name] = record
                self.refresh(name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            pass

    def _stamp(self, name, bits):
        model, folder = self.c.engines.weights(name, bits)
        source = self.c.engines.models[name]
        values = [identity(source, self.c.machine.chip), self.c.machine.total, bits,
                  signature(model, folder)]
        return hashlib.sha256(json.dumps(values).encode()).hexdigest()

    def refresh(self, name):
        row = self.c.engines.models.get(name)
        item = self.rows.get(name)
        if not row or row["kind"] != "chat" or item is None:
            return
        reports = {}
        for key, report in list(item["reports"].items()):
            try:
                if (key not in ("0","2","3","4","5","6","8","16","32") or name not in self.c.installed
                        or not isinstance(report,dict) or set(report) != {"bits", "key", "time", "revision", "languages"}
                        or type(report["bits"]) is not int or report["bits"] != int(key)
                        or type(report["time"]) is not int or not 0 < report["time"] < 2**40
                        or report["revision"] != row["revision"]
                        or report["key"] != self._stamp(name,int(key)) or not _clean(report["languages"])):
                    continue
                reports[key] = report
            except (RunError, OSError, ValueError, KeyError, TypeError, OverflowError):
                continue
        item["reports"] = row["_probes"] = reports
        # Side table keeps the v1 grade format readable by earlier previews.
        # Both the source and selected weights must still match this machine.
        pairs = {}
        for key, sample in self.comparisons.get(name, {}).items():
            try:
                if key not in reports or not isinstance(sample,dict):
                    continue
                modes = comparison_modes(row,int(key))
                source=row["bits"] if type(row["bits"]) is int else 0
                if (not modes or set(sample)!={"version","context","time","sourceBits","sourceKey","key","profiles"}
                        or type(sample["version"]) is not int or sample["version"]!=PAIR_VERSION
                        or sample["context"]!=PAIR_WINDOW or sample["key"]!=reports[key]["key"]
                        or type(sample["time"]) is not int or not 0<sample["time"]<2**40
                        or type(sample["sourceBits"]) is not int or sample["sourceBits"]!=source
                        or sample["sourceKey"]!=self._stamp(name,source)
                        or not isinstance(sample["profiles"],dict)
                        or set(sample["profiles"])!={mode for mode,_,_ in modes}
                        or not all(_clean(group,PAIRED_TASKS) for group in sample["profiles"].values())):
                    continue
                pairs[key] = sample
            except (RunError,OSError,ValueError,KeyError,TypeError,OverflowError):
                continue
        self.comparisons[name] = row["_comparisons"] = pairs
        ready = any(lang["eligible"] for report in reports.values() for lang in report["languages"].values())
        row["_requiresProbe"] = bool(item.get("checked") or row.get("manualOnly"))
        row["autoCandidate"] = item["enabled"] and (not row["_requiresProbe"] or ready)

    def check_current(self):
        for name in list(self.rows):
            self.refresh(name)

    def snapshot(self):
        with self.c.condition:
            items = {}
            for name in self.c.installed:
                row = self.c.engines.models[name]
                if row["kind"] == "chat":
                    items[name] = dict(enabled=member(row), reports=row.get("_probes", {}),
                                       comparisons=row.get("_comparisons",{}),
                                       problem=self.problem.get(name, ""))
            return dict(event="quality", items=items, current=dict(self.current) if self.current else None)

    def publish(self):
        self.c.emit(self.snapshot())

    def _save(self, name, entry, comparison=None):
        updated = {**self.rows, name: entry}
        pairs = {k:v for k,v in self.comparisons.get(name,{}).items() if k in entry["reports"]}
        if comparison is not None:
            bits, sample = comparison
            pairs[str(bits)] = sample
        tables = {**self.comparisons, name:pairs}
        try:
            write_json(self.file, dict(schema=SCHEMA, models=updated, comparisons=tables))
        except OSError:
            raise RunError("未能保存本机质量检查结果。") from None
        self.rows, self.comparisons = updated, tables
        self.refresh(name)

    def removed(self, name, bits=None):
        if name in self.rows:
            old = self.rows[name]
            keep = {k:v for k,v in old["reports"].items() if bits is not None and k != str(bits)}
            # Removing a derived copy does not opt out the original weights.
            row = self.c.engines.models[name]
            checked = bool(keep) or bool(row.get("manualOnly"))
            try:
                self._save(name, dict(old, reports=keep, checked=checked and not row.get("starter"),
                                      enabled=bool(bits is not None and old["enabled"])))
            except RunError:
                self.rows[name] = dict(enabled=False, checked=True, reports={})
                self.refresh(name)
        self.problem.pop(name, None)
        self.publish()

    def toggle(self, name, enabled, bits=None):
        with self.c.condition:
            if (type(enabled) is not bool or not isinstance(name, str) or name not in self.c.installed
                    or self.c.engines.models[name]["kind"] != "chat"):
                raise RunError("请选择本机已有的对话模型。")
            if self.current and self.current["model"] == name:
                raise RunError("请先等本机检查完成，或停止检查。")
            self.refresh(name)
            old = self.rows.get(name, dict(reports={}))
            if enabled and not self.c.engines.models[name].get("starter") and not any(
                    lang["eligible"] for r in old["reports"].values()
                    if bits is None or bits == r["bits"] for lang in r["languages"].values()):
                return self.start(name, enroll=True, bits=bits)
            self._save(name, dict(old, enabled=enabled))
            self.publish()

    def start(self, name, enroll=False, bits=None, *, compare=False):
        c = self.c
        with c.condition:
            if self.current or c.paused or c.suspended or c.stopping or c.restart_ticket:
                raise RunError("请在当前检查或暂停结束后重试。")
            if (not isinstance(name, str) or name not in c.installed
                    or c.engines.models[name]["kind"] != "chat"):
                raise RunError("请选择本机已有的对话模型。")
            row = c.engines.models[name]
            source_bits = row["bits"] if type(row["bits"]) is int else 0
            if bits is None:
                bits = source_bits
            if (type(bits) is not int or bits != source_bits and
                    (not c.bank or (name, bits) not in c.bank.versions)):
                raise RunError("请先选择已有的精度版本。")
            if type(compare) is not bool or (compare and not comparison_modes(row,bits)):
                raise RunError("该版本没有可配对检查的 KV 精度或本地副本。")
            total = (len(comparison_modes(row,bits))*len(PAIRED_TASKS) if compare else len(TASKS))*len(LANGUAGES)
            self.current = dict(model=name, bits=bits, completed=0, total=total,
                                phase="verify", enroll=enroll, compare=compare)
            self.problem.pop(name, None)
            self.stop.clear()
            self.thread = threading.Thread(target=self._run, args=(name, bits, enroll, compare),
                                           daemon=True, name="quality")
            self.publish()
            self.thread.start()

    def cancel(self):
        with self.c.condition:
            self.stop.set()
            if self.running:
                self.c.cancel(self.running)

    def _one(self, name, bits, messages, task, kv=0):
        c = self.c
        events = queue.SimpleQueue()
        def receive(event):
            if event["event"] in ("done","failed","cancelled"):
                events.put(event)
        with c.condition:
            if self.stop.is_set() or c.paused or c.stopping or c.suspended:
                raise Cancelled()
            self.running = "probe-lang-"+uuid.uuid4().hex
            fixed=dict(kvBits=kv,contextWindow=PAIR_WINDOW) if kv else {}
            job = c.submit(self.running, "chat", dict(model=name, temperature=0, **fixed,
                           maxTokens=80 if task == "writing" else 40, messages=messages),
                           background=True, sink=receive, probe_bits=bits)
        peak = 0
        while True:
            if c.busy.get("chat") is job and (pid := c.engines.chat.pid):
                peak = max(peak, c.machine.footprint(pid) or 0)
            try:
                event = events.get(timeout=.025)
                break
            except queue.Empty:
                continue
        self.running = ""
        if self.stop.is_set() or event["event"] == "cancelled":
            raise Cancelled()
        if event["event"] != "done":
            raise RunError(event.get("message", "检查任务未完成。"))
        if (kv and (event.get("kvBits")!=kv or job.window.get("context")!=PAIR_WINDOW)) or event["model"] != name or event["bits"] != bits or job.transitions or job.reloads or job.resumed:
            raise InterruptedProbe("运行环境发生变化，请空闲时重新检查。")
        if c.engines.chat.model == name and (pid := c.engines.chat.pid):
            peak = max(peak, c.machine.footprint(pid) or 0)
        return dict(ms=event.get("visibleMs"), tps=event.get("tps"), peak=peak,
                    text=event.get("text", ""), cold=event.get("cold", False))

    def _run(self, name, bits, enroll, compare=False):
        c = self.c
        try:
            row=c.engines.models[name]
            modes=comparison_modes(row,bits) if compare else [("regular",bits,0)]
            stamps={b:self._stamp(name,b) for _,b,_ in modes}
            for b in stamps:
                model, folder = c.engines.weights(name, b)
                if not valid(model, folder, cancel=self.stop):
                    raise RunError("文件校验失败，请修复后重试。")
            profiles={}
            checks={}
            for mode, weight, kv in modes:
                group=profiles[mode]={}
                for lang in LANGUAGES:
                    samples = []
                    prompts = list(cases(lang))
                    if compare:
                        prompts.append(("lookup",lookup(lang)))
                    for task, messages in prompts:
                        with c.condition:
                            if self.stop.is_set():
                                raise Cancelled()
                            self.current.update(phase="measure", language=lang, task=task,
                                                weightBits=weight, kvBits=kv, mode=mode)
                            self.publish()
                        for attempt in range(2):
                            try:
                                sample = self._one(name,weight,messages,task,**({"kv":kv} if kv else {}))
                                break
                            except InterruptedProbe:
                                if attempt:
                                    raise
                        ok = correct(lang, task, sample.pop("text"))
                        samples.append(dict(sample, task=task, ok=ok))
                        with c.condition:
                            self.current["completed"] += 1
                    if mode in ("source","regular"):
                        checks.setdefault(weight,{})[lang]=aggregate(samples[:len(TASKS)])
                    group[lang] = aggregate(samples)
            with c.condition:
                if (self.stop.is_set() or name not in c.installed or
                        any(self._stamp(name,b)!=v for b,v in stamps.items())):
                    raise Cancelled()
                now=int(time.time())
                # Testing a copy also measures the reference. Keep both grades so
                # a failed copy cannot disqualify an otherwise healthy source.
                reports={str(b):dict(key=stamps[b],revision=row["revision"],bits=b,time=now,
                                      languages=languages) for b,languages in checks.items()}
                pair=None
                if compare:
                    source=modes[0][1]
                    pair=(bits,dict(version=PAIR_VERSION, context=PAIR_WINDOW, time=now, sourceBits=source,
                                    sourceKey=stamps[source],key=stamps[bits],profiles=profiles))
                old = self.rows.get(name, dict(enabled=member(row),reports={}))
                enabled = enroll or old["enabled"]
                self._save(name, dict(enabled=enabled, checked=not row.get("starter"),
                                      reports={**old["reports"], **reports}), pair)
                if not row.get("starter") and not any(x["eligible"] for x in checks[bits].values()):
                    self.problem[name] = "没有达到自动选择条件，仍可手动使用。"
        except Cancelled:
            pass
        except (OSError, ValueError, KeyError, TypeError, RunError) as exc:
            self.problem[name] = str(exc) if isinstance(exc,RunError) else "检查任务未完成。"
        finally:
            with c.condition:
                self.current = None
                self.running = ""
                self.publish()
                c.condition.notify_all()
