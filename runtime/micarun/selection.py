"""Request-time model selection from already admissible configurations only."""
import json
import math
from pathlib import Path
import re
import statistics
import tempfile

from . import VERSION

# M3 Pro 36 GB, fixed prompts in tools/route_bench.py. These are starting
# estimates, not a portable measure of quality or a guarantee of latency.
# Language: cold ms, warm ms, tokens/s, passing small task probes.
BASE = {
    "qwen3-06-4bit": {
        "zh": (1781, 20, 249.48, set()),
        "en": (1760, 19, 248.08, {"follow"}),
    },
    "qwen3-06-8bit": {
        "zh": (1918, 24, 164.06, {"instruction", "follow"}),
        "en": (2110, 23, 166.71, {"instruction", "follow"}),
    },
    "qwen3-4b-instruct": {
        "zh": (2788, 87, 52.44, {"instruction", "code", "follow"}),
        "en": (2807, 84, 52.08, {"instruction", "writing", "follow"}),
    },
}
# A fallback for open-ended requests with no task-specific calibration.
GENERAL = {"qwen3-4b-instruct":2, "qwen3-06-8bit":1, "qwen3-06-4bit":0}


def profile(args):
    messages = args.get("messages") or []
    text = messages[-1]["content"] if messages else ""
    zh = bool(re.search(r"[\u3400-\u9fff]",text))
    kind = ("code" if re.search(r"代码|编程|程序|函数|python|javascript|\bcode\b|\bsql\b",text,re.I)
            else "instruction" if re.search(r"仅输出|格式|只输出|json|csv|return only",text,re.I)
            else "writing" if re.search(r"写一|写作|文案|写.{0,6}通知|\b(write|essay|notice)\b",text,re.I)
            else "follow" if len(messages)>1 else "general")
    long = kind=="code" or len(text)>450 or re.search(r"长文|详细|报告|写一篇|文章|essay|article|detail|long answer",text,re.I)
    length = min(args.get("maxTokens",512), 1024 if long else 128)
    size = sum(len(m["content"]) for m in messages)
    return "zh" if zh else "en", kind, length, ("s" if size<=512 else "m" if size<=3000 else "l")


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
                    if (re.fullmatch(r"[a-z0-9:._-]{1,160}",k) and isinstance(rows,list)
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
        if (model not in BASE or job.resumed or job.transitions or result.get("tokens",0)<12
                or not ms or not tps or not 0<ms<300000 or not 1<tps<10000):
            return
        language,_,_,size=profile(job.args)
        key=self.key(model,job.bits,language,size,not result.get("cold"))
        self.samples[key]=(self.samples.get(key,[])+[[ms,tps]])[-5:]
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


def select(options, args, preference, models, timings=None):
    # option = (model, bits, adaptive tier, charge, already resident)
    language,kind,length,size=profile(args)
    label={"instruction":"格式指令","follow":"多轮","code":"代码","writing":"写作","general":"通用"}[kind]
    def evidence(o):
        model,bits,_,_,warm=o
        ref=BASE.get(model,{}).get(language)
        known=ref and bits==models[model]["bits"]
        passed=bool(known and kind in ref[3])
        return (passed, GENERAL.get(model,-1) if bits>=4 else -1, warm)
    def latency(o):
        model,bits,_,_,warm=o
        observed=timings.read(model,bits,language,size,warm) if timings else None
        ref=BASE.get(model,{}).get(language)
        if not observed and not ref:
            return float("inf"),False
        first,speed=observed or (ref[int(warm)],ref[2])
        return first/1000+max(0,length-1)/speed, bool(observed)
    if len(options)==1:
        return options[0],"仅一个版本符合当前条件"
    if preference=="compact":
        return min(options,key=lambda o:(o[3],not o[4])),"节省内存 · 优先小占用"
    if preference=="speed":
        winner=min(options,key=lambda o:(latency(o)[0],not o[4]))
        seconds,measured=latency(winner)
        if math.isfinite(seconds):
            source="本机记录" if measured else "参考估算"
            return winner,f"性能优先 · {source} · {'复用' if winner[4] else '加载'}与生成约 {seconds:.1f} 秒"
        return winner,"性能数据不足 · 优先复用"
    best=max(options,key=evidence)
    if preference=="balanced":
        for o in options:
            if o[4] and (kind=="general" or evidence(o)[0]==evidence(best)[0]):
                return o,"均衡 · 复用已加载的模型"
    prefix="智能优先" if preference=="quality" else "均衡"
    basis=label+"样例通过" if evidence(best)[0] else "按通用能力参考选择"
    return best,prefix+" · "+basis
