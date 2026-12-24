"""Request-time model selection from already admissible configurations only."""
import json
import math
from pathlib import Path
import re
import statistics
import tempfile

from . import VERSION

LANGUAGES = ("zh", "en", "ja", "ko")


def detect_language(text):
    """Kana and Hangul are more specific than shared CJK ideographs."""
    if re.search(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[\u3040-\u30ff\uff66-\uff9f]", text):
        return "ja"
    if re.search(r"[\u3400-\u9fff\U00020000-\U0002a6df]", text):
        return "zh"
    if re.search("[a-z]", text, re.I):
        return "en"
    return None


def member(row):
    """Legacy opt-in defaults are manifest properties, never a list of model names."""
    return row.get("autoCandidate", not row.get("manualOnly"))


def regression(row, bits, language, *, compact=False):
    """Only a task that passed in the matched reference can be a regression."""
    pairs=row.get("_comparisons",{}).get(str(bits),{}).get("profiles",{})
    before,after=("regular","compact") if compact else ("source","regular")
    base=pairs.get(before,{}).get(language)
    trial=pairs.get(after,{}).get(language)
    if not base or not trial:
        return False
    return bool(set(base["passed"]) - set(trial["passed"]))


def measured(row, bits, language):
    return row.get("_probes", {}).get(str(bits), {}).get("languages", {}).get(language)


def eligible(row, bits, language):
    if not member(row) or (row.get("system") and language not in row.get("languages",())):
        return False
    result = measured(row, bits, language)
    if result:
        return result["eligible"] or bool(row.get("starter") and not row.get("manualOnly"))
    # An explicit opt-in for a previously manual model covers only tested
    # revisions, bit widths and languages. Manual routing remains independent.
    return not row.get("manualOnly") and not row.get("_requiresProbe")


def strength(row, bits):
    size = row.get("sizeB") or row.get("bytes", 0) * 8 / (max(bits, 1) * 1e9)
    return size * (min(8, bits or 4) / 8) ** .35


def profile(args):
    messages = args.get("messages") or []
    text = messages[-1]["content"] if messages else ""
    language = next((lang for m in reversed(messages) if m.get("role") == "user"
                     and (lang := detect_language(m["content"]))), "en")
    kind = ("code" if re.search(r"代码|编程|程序|函数|コード|関数|プログラム|코드|함수|프로그래밍|python|javascript|\b(code|sql|function)\b", text, re.I)
            else "instruction" if re.search(r"仅输出|格式|只输出|json|csv|return only|output only|形式|のみ出力|だけ出力|형식|만 출력",text,re.I)
            else "writing" if re.search(r"写一|写作|文案|写.{0,6}通知|書い|執筆|文章|作成|작성|써 주|글을|\b(write|essay|notice)\b",text,re.I)
            else "follow" if sum(m.get("role") == "user" for m in messages)>1 else "general")
    long = kind=="code" or len(text)>450 or re.search(r"长文|详细|报告|写一篇|文章|詳しく|レポート|자세히|보고서|essay|article|detail|long answer",text,re.I)
    length = min(args.get("maxTokens",512), 1024 if long else 128)
    size = sum(len(m["content"]) for m in messages)
    return language, kind, length, ("s" if size<=512 else "m" if size<=3000 else "l")


class Timings:
    """At most five recent observations per device/revision/precision/bucket.
    No messages, prompt hashes, job IDs, app names or generated content."""
    def __init__(self, folder, machine, models):
        self.path = folder / "timings.json"
        self.models = models
        self.device = [machine.chip,machine.total,VERSION]
        self.samples = {}
        try:
            if self.path.is_symlink() or self.path.stat().st_size>512*1024:
                return
            obj = json.loads(self.path.read_text())
            if obj["device"]==self.device:
                for k,rows in obj["samples"].items():
                    if (re.fullmatch(r"[a-z0-9:._-]{1,200}",k) and isinstance(rows,list)
                            and len(rows)<=5 and all(isinstance(row,list) and len(row)==2 and
                                all(type(x) in (float,int) and math.isfinite(x) and 0<x<300000 for x in row)
                                for row in rows)):
                        self.samples[k]=rows
        except (ValueError,OSError,KeyError,TypeError,AttributeError,OverflowError):
            self.samples.clear()

    def key(self, model, bits, language, size, warm):
        return f"{model}:{self.models[model]['revision']}:{bits}:{language}:{size}:{int(warm)}"

    def record(self,job,result):
        model=result.get("model")
        ms,tps=result.get("visibleMs"),result.get("tps")
        if (model not in self.models or getattr(job, "probing", False) or job.resumed or job.transitions or result.get("tokens",0)<12
                or not ms or not tps or not 0<ms<300000 or not 1<tps<10000):
            return
        language,_,_,size=profile(job.args)
        key=self.key(model,job.bits,language,size,not result.get("cold"))
        self.samples[key]=(self.samples.get(key,[])+[[ms,tps]])[-5:]
        while len(self.samples)>768:
            self.samples.pop(next(iter(self.samples)))
        try:
            with tempfile.NamedTemporaryFile(mode="w",dir=self.path.parent,delete=False) as f:
                json.dump(dict(device=self.device,samples=self.samples),f)
            Path(f.name).replace(self.path)
        except OSError:
            pass  # A full disk must not turn a completed answer into an error.

    def read(self,model,bits,language,size,warm):
        data=self.samples.get(self.key(model,bits,language,size,warm))
        if data:
            return tuple(statistics.median(x) for x in zip(*data))


def select(options, args, preference, models, timings=None, *, intent=None):
    # option = (model, bits, adaptive tier, charge, already resident)
    if intent:
        language, kind = intent
        length, size = 128, "s"
    else:
        language,kind,length,size=profile(args)
    label={"all":"综合","instruction":"格式指令","follow":"多轮","code":"代码","writing":"写作","general":"通用"}[kind]
    def evidence(o):
        model,bits,_,_,warm=o
        row=models[model]
        local=measured(row,bits,language)
        # Prefer evidence for the actual request. Do not generalize a code
        # result to a writing task or a test in one language to another.
        score = 0
        if local:
            score = 2 if kind in local["passed"] else -1 if kind in local["tested"] else 0
        prior = strength(row, bits)
        if kind == "code" and row.get("specialty") == "code":
            prior *= 1.25
        return (score, local["score"] if local else 0, prior, warm)
    def latency(o):
        model,bits,_,cost,warm=o
        observed=timings.read(model,bits,language,size,warm) if timings else None
        local = measured(models[model],bits,language)
        if observed:
            first,speed=observed
            return first/1000+max(0,length-1)/speed,True
        if local and local.get("tps") and local.get("firstMs") and (warm or local.get("coldMs")):
            first=local["firstMs"] if warm else local["coldMs"]
            return first/1000+max(0,length-1)/local["tps"],True
        return float("inf"),False
    if len(options)==1:
        return options[0],"仅一个版本符合当前条件"
    if preference=="compact":
        return min(options,key=lambda o:(o[3],not o[4])),"节省内存 · 优先小占用"
    if preference=="speed":
        winner=min(options,key=lambda o:(latency(o)[0],not o[4],o[3]))
        seconds,local_measurement=latency(winner)
        if math.isfinite(seconds):
            source="本机记录" if local_measurement else "参考估算"
            return winner,f"性能优先 · {source} · {'复用' if winner[4] else '加载'}与生成约 {seconds:.1f} 秒"
        return winner,"性能数据不足 · 优先复用"
    best=max(options,key=evidence)
    if preference=="balanced":
        for o in options:
            if (o[4] and evidence(o)[0] == evidence(best)[0] and
                    (kind=="general" or evidence(o)[0]>0 or evidence(o)[2] >= evidence(best)[2]*.75)):
                return o,"均衡 · 复用已加载的模型"
    prefix="智能优先" if preference=="quality" else "均衡"
    basis=label+"样例通过" if evidence(best)[0]>0 else "按通用能力参考选择"
    return best,prefix+" · "+basis
