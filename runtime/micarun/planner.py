"""Pure scheduling policy, independent of Metal, HTTP and the GUI."""
from dataclasses import dataclass, field
import re
import threading
import time

from .machine import MIB, GIB
from .engines import RunError
from .elastic import ELASTIC_ID
from .motion_spec import charges, label, stage, validate_motion

DEFAULT_MODEL = "qwen3-06-4bit"
PRESETS = {"balanced", "quality", "compact"}
ID_PATTERN = re.compile(r"[a-zA-Z0-9_-]{1,72}")
IDLE = (0, 30, 120, 300, 900)
VIDEO_RESERVE = 1536*MIB


def validate(kind, args):
    if type(args) is not dict:
        raise RunError("任务参数错误。")
    if kind == "chat":
        messages = args.get("messages")
        if not isinstance(messages, list) or not 1 <= len(messages) <= 80:
            raise RunError("请保留 1 至 80 条对话消息。")
        chars = 0
        clean = []
        for message in messages:
            if (not isinstance(message, dict)
                    or message.get("role") not in ("system", "user", "assistant")
                    or not isinstance(message.get("content"), str)
                    or not message["content"].strip()):
                raise RunError("对话内容或角色无效。")
            chars += len(message["content"])
            clean.append({"role": message["role"], "content": message["content"]})
        if chars > 48000:
            raise RunError("内容过长，请新建对话或缩短输入。")
        tokens = args.get("maxTokens", 512)
        temp = args.get("temperature", .4)
        if type(tokens) is not int or not 1 <= tokens <= 2048:
            raise RunError("输出上限需在 1 到 2048 之间。")
        if type(temp) not in (float, int) or not 0 <= temp <= 2:
            raise RunError("温度参数超出范围。")
        model = args.get("model", "auto")
        if not isinstance(model, str) or not ID_PATTERN.fullmatch(model):
            raise RunError("模型名称错误。")
        return dict(messages=clean, maxTokens=tokens, temperature=temp, model=model)
    if kind == "tts":
        text = args.get("text")
        voice, rate = args.get("voice", "auto"), args.get("rate", 190)
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 5000:
            raise RunError("请输入 1 到 5000 个字符。")
        if voice not in ("Tingting", "Samantha", "auto", "Meijia", "Daniel", "Karen"):
            raise RunError("语音选项无效。")
        if type(rate) is not int or not 100 <= rate <= 310:
            raise RunError("朗读语速超出范围。")
        return dict(text=text.strip(), voice=voice, rate=rate)
    if kind == "generate":
        return validate_motion(args)
    if kind == "video":
        path = args.get("path")
        step = args.get("step", 5)
        audio = args.get("audio", True)
        if (not isinstance(path, str) or not path.startswith("/") or "\0" in path
                or type(step) is not int or step not in (1,2,5,10,30) or type(audio) is not bool):
            raise RunError("请检查视频文件和采样间隔。")
        return dict(path=path, step=step, audio=audio)
    if kind == "asr":
        language, path = args.get("language", "auto"), args.get("path")
        if language not in ("auto", "zh", "en", "ja", "ko", "fr", "de", "es"):
            raise RunError("转写语言无效。")
        if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
            raise RunError("请先选择音频文件。")
        return dict(path=path, language=language, simplified=args.get("simplified", True) is not False)
    raise RunError("未知任务类型。")


@dataclass
class Task:
    id: str
    kind: str
    args: dict
    background: bool = False
    sink: object = None
    created: float = field(default_factory=time.monotonic)
    cancel: threading.Event = field(default_factory=threading.Event)
    yield_requested: threading.Event = field(default_factory=threading.Event)
    cursor: int = 0
    fingerprint: tuple = ()
    resumed: int = 0
    requeued: float = 0
    stage: str = "等待调度"
    charge: int = 0
    started: float = 0
    choice: str = ""
    adaptive: bool = False
    deep: bool = False
    target: int = 0
    sent_target: int = 0
    relaxed_since: float = 0
    prefix: list = field(default_factory=list)
    pieces: list = field(default_factory=list)
    transitions: list = field(default_factory=list)
    first: float = 0
    work_started: float = 0
    checkpoint: object = None
    advancing: bool = False
    final_bits: int = 0

    def discard(self):
        if self.checkpoint is not None:
            try:
                self.checkpoint.cleanup()
            except OSError:
                pass  # App-level temporary directory remains the final owner.
            self.checkpoint = None

    def rank(self, now):
        # Interactive voice > chat > batch, with finite promotion for older work.
        tier = 3 if self.background else {"asr": 0, "tts": 0, "chat": 1, "video": 3, "generate": 3}[self.kind]
        return (max(0, tier - int((now-self.created) // 10)), self.created)

    def view(self):
        return {"id": self.id, "kind": self.kind, "stage": self.stage, "background": self.background,
                "running": bool(self.started), "charge": self.charge, "choice": self.choice,
                "cursor": self.cursor, "resumed": self.resumed, "target": self.target,
                "adaptive": self.adaptive, "finalBits": self.final_bits}


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    amount: int = 0
    model: str = ""
    level: int = 0


def budget(total):
    # Leave at least 3 GiB to the desktop on standard Macs.
    if not total:
        return 2 * GIB
    return max(1 * GIB, min(total*2//3, total-max(3*GIB, total//4)))


# Conservative savings per tier for these *exact* signed-off weight layouts.
# Rounded down from the MLX byte deltas. A resident process can still cost
# more, so arbitration always takes the greater of its charge and footprint.
SAVINGS_MIB = {
    ELASTIC_ID: (0, 650, 1300),
    "qwen3-4b-instruct": (0, 53, 160),
    "qwen3-06-4bit": (0, 4, 9),
    "qwen3-06-8bit": (0, 36, 63),
}


def chat_charge(models, key, level):
    saving = SAVINGS_MIB.get(key, (0, 0, 0))[level]
    return (models[key]["estimateMiB"] - saving) * MIB


def plan(job, *, models, installed, preference, cap, available, pressure,
         busy, warm, footprints, warm_level=0):
    if job.kind in busy:
        return Decision("wait", "通道正忙")
    if pressure == "critical":
        return Decision("wait", "内存压力过高")
    resident = {k: max(footprints.get(k, 0), j.charge) for k, j in busy.items()}
    if warm and "chat" not in busy:
        resident["chat"] = max(footprints.get("chat", 0), chat_charge(models, warm, warm_level))
    # Available excludes allocations already materialized. Subtract only pending reservations.
    pending = sum(max(0, j.charge-footprints.get(k, 0)) for k, j in busy.items())
    headroom = cap-sum(resident.values())
    room = headroom if available is None else min(headroom, available-pending-384*MIB)

    if job.kind == "generate":
        model = job.args["model"]
        if model not in installed:
            return Decision("reject", "请先在模型库下载完整的视频生成模型。")
        if pressure == "warning":
            return Decision("wait", "内存紧张，等待恢复")
        amounts = charges(job.args["profile"])
        reserve = models["whisper-base"]["estimateMiB"]*MIB
        if max(amounts) + reserve > cap:
            return Decision("reject", "预算不足以完成该规格的视频，请选择更小的画面。")
        amount = amounts[stage(job.cursor)]
        desired = amount + (0 if "asr" in busy else reserve)
        if desired <= room:
            return Decision("run", label(job.cursor), amount, model)
        if warm and "chat" not in busy and not job.resumed:
            return Decision("evict", "为视频生成释放闲置文本模型")
        return Decision("wait", "等待视频生成空间")

    if job.kind == "video":
        if pressure == "warning":
            return Decision("wait", "内存紧张，等待恢复")
        voice = 0 if "asr" in busy else models["whisper-base"]["estimateMiB"]*MIB
        desired = VIDEO_RESERVE + voice
        if desired > cap:
            return Decision("reject", "预算不足以同时容纳视频和转写预留。")
        if desired <= room:
            return Decision("run", "从已完成的画面继续" if job.resumed else "后台画面分析",
                            VIDEO_RESERVE)
        if warm and "chat" not in busy and not job.resumed:
            return Decision("evict", "为视频分析释放闲置文本模型")
        return Decision("wait", "等待视频分析空间")

    if job.kind != "chat":
        if job.kind == "asr" and "whisper-base" not in installed:
            return Decision("reject", "语音识别模型缺失或损坏，请重新安装应用。")
        cost = (models["whisper-base"]["estimateMiB"] if job.kind == "asr" else 192)*MIB
        if cost <= room:
            return Decision("run", "独立语音通道", cost)
        if warm and "chat" not in busy:
            return Decision("evict", "为语音释放闲置文本模型")
        return Decision("wait", "等待可用内存")

    selected = job.args["model"]
    choices = [i for i in installed if models[i]["kind"] == "chat"]
    if selected != "auto":
        if selected not in choices:
            return Decision("reject", "指定模型尚未安装或不完整。")
        choices = [selected]
    else:
        if not choices:
            return Decision("reject", "未找到可用的文本模型。")
        choices = [k for k in choices if not models[k].get("manualOnly")]
        if not choices:
            return Decision("reject", "请先选择或安装文本模型。")
        compact = preference == "compact" or pressure == "warning"
        choices.sort(key=lambda k: models[k]["bytes"], reverse=not compact)
        if not compact and preference == "balanced" and warm in choices:
            choices.remove(warm)
            choices.insert(0, warm)
    # Always leave capacity for foreground transcription. The active ASR slot already counts.
    reserve = 0 if "asr" in busy else models["whisper-base"]["estimateMiB"] * MIB
    if pressure == "warning":
        reserve += 384 * MIB
    after_idle = headroom + resident.get("chat", 0)
    occupied = footprints.get("chat", 0) if warm else 0
    physical = None if available is None else available - pending - 384*MIB - reserve
    for model in choices:
        # A new prompt must not silently reload the upper planes of a warm
        # worker. Only the sustained headroom policy may raise its precision.
        reuse = warm == model
        level = warm_level if reuse and job.adaptive else 0
        if model == DEFAULT_MODEL and not job.deep:
            level = 0
        elif model != ELASTIC_ID and not job.deep:
            level = min(level, 1)
        # P14 can choose partial shards *before* a cold load. Dense models
        # need their original projections before reducing them in memory.
        last = 2 if model == ELASTIC_ID and job.adaptive else level
        for tier in range(level, last+1):
            cost = chat_charge(models, model, tier)
            if cost + reserve > after_idle:
                continue
            extra = max(128*MIB if reuse else 0, cost - occupied)
            if physical is not None and extra > physical:
                continue
            if warm and not reuse:
                return Decision("evict", "切换文本模型")
            reason = ("沿用已降档权重" if tier and reuse and tier == warm_level else
                      "按预算加载部分专家补偿位" if tier and model == ELASTIC_ID else
                      "手动指定" if selected != "auto" else
                      "内存紧张，优先轻量版" if pressure == "warning" else
                      "复用热模型" if warm else "节省内存" if preference == "compact" else "按可用内存选择")
            return Decision("run", reason, cost, model, tier)
    def minimum(key):
        return chat_charge(models, key, 2 if key == ELASTIC_ID and job.adaptive else 0)
    if all(minimum(i) + reserve > cap for i in choices):
        return Decision("reject", "当前预算无法容纳文本模型和语音预留空间。")
    return Decision("wait", "等待可用内存")
