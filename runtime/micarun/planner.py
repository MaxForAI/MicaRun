"""Pure scheduling policy, independent of Metal, HTTP and the GUI."""
from collections import deque
from dataclasses import dataclass, field
import re
import secrets
import threading
import time

from .machine import MIB, GIB
from .fairness import AGE_SECONDS, COOLDOWN, SLICE_SECONDS
from .memory_plan import choose_window, window_fields, input_bound, token_charge, window_charge
from .selection import eligible, member, measured, profile, regression, select
from .engines import RunError
from .capabilities import speech_file
from .precision import WHISPER, reservation, estimate
from .motion_spec import charges, label, stage, validate_motion
from .routing import SYSTEM, VOX, FISH, VOICES, LANGUAGES, VISION, VISION_V2, SPEAKERS, QWEN_TTS

DEFAULT_MODEL = "gemma3-270m-dwq"
PRESETS = {"balanced", "quality", "compact", "speed"}
ID_PATTERN = re.compile(r"[a-zA-Z0-9_-]{1,72}")
IDLE = (0, 30, 120, 300, 900)
VIDEO_RESERVE = 1536*MIB


class BackgroundTurns:
    """Rotate ready background owners within a lane, only on actual starts.

    The controller holds its condition for both calls. Keep foreground and
    other lanes in their existing slots. A blocked head never hides candidates
    the admission checks could run, including work from the same owner.
    """

    def __init__(self):
        self._waiting = {}
        self._last = {}
        self._next_slice = 0

    @staticmethod
    def _owner(task):
        if task.client:
            return ("native", task.client)
        # A keyed HTTP journal already carries an opaque, stable identifier.
        # The console and legacy unkeyed jobs form one local group.
        return ("local", getattr(task.record, "queue_owner", None))

    def started(self, task):
        if task.background:
            self._last[task.kind] = self._owner(task)
            if task.promoted:
                task.protected_until = task.started + SLICE_SECONDS
                self._next_slice = task.started + COOLDOWN

    def order(self, queue, busy, now):
        result = sorted(queue, key=lambda task: task.rank(now))
        slots, lanes = {}, {}
        for index, task in enumerate(result):
            if task.background:
                slots.setdefault(task.kind, []).append(index)
                owners = lanes.setdefault(task.kind, {})
                owners.setdefault(self._owner(task), deque()).append(task)

        # Bounded by outstanding jobs, not the number of historical clients.
        for kind in self._last.keys() - lanes.keys() - busy.keys():
            del self._last[kind]
        for kind in self._waiting.keys() - lanes.keys():
            del self._waiting[kind]
        for kind, groups in lanes.items():
            # New arrivals join behind peers already waiting for a turn.
            # The most recently served owner goes behind all waiting peers.
            ring = {key:None for key in self._waiting.get(kind, ()) if key in groups}
            ring.update(dict.fromkeys(groups))
            last = self._last.get(kind)
            if last in ring:
                del ring[last]
                ring[last] = None
            self._waiting[kind] = tuple(ring)
            turns = deque(ring)
            for index in slots[kind]:
                owner = turns.popleft()
                result[index] = groups[owner].popleft()
                if groups[owner]:
                    turns.append(owner)
        # At most one background task can overtake live chat per cooldown.
        # A blocked candidate cannot occupy the lane or a reservation.
        for task in result:
            task.promoted = False
        if now >= self._next_slice and any(not t.background for t in result):
            aged = [t for t in result if t.background and t.kind not in busy and
                    not (t.probing or t.automatic_copy or t.preparing or t.waits_for) and
                    now - (t.requeued or t.created) >= AGE_SECONDS]
            if aged:
                chosen = min(aged, key=lambda t: t.requeued or t.created)
                chosen.promoted = True
                result.remove(chosen)
                urgent = [t for t in result if not t.background and t.kind in ("asr","tts")]
                result = urgent + [chosen] + [t for t in result if t not in urgent]
        return result


def validate(kind, args):
    if type(args) is not dict:
        raise RunError("任务参数错误。")
    if kind == "chat":
        messages = args.get("messages")
        compact=args.get("overflow")=="compact"
        limit=256 if compact else 80
        if not isinstance(messages, list) or not 1 <= len(messages) <= limit:
            raise RunError("请保留 1 至 256 条对话消息。" if compact else "请保留 1 至 80 条对话消息。")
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
        if chars > (96000 if compact else 48000):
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
        return dict(messages=clean, maxTokens=tokens, temperature=temp, model=model, **window_fields(args,RunError))
    if kind == "tts":
        text = args.get("text")
        voice, rate = args.get("voice", "auto"), args.get("rate", 190)
        model = args.get("model", SYSTEM)
        instructions = args.get("instructions", "")
        stream = args.get("stream", False)
        lightweight = args.get("lightweight", False)
        if type(stream) is not bool:
            raise RunError("流式语音选项无效。")
        if type(lightweight) is not bool or (lightweight and model not in (VOX,FISH)):
            raise RunError("轻量推理仅适用于 VoxCPM2 和 Fish。")
        if model not in (SYSTEM, VOX, FISH, *SPEAKERS):
            raise RunError("该模型不支持语音合成。")
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 5000 or "\0" in text:
            raise RunError("请输入 1 到 5000 个字符。")
        if not isinstance(instructions, str) or len(instructions) > 200 or "\0" in instructions:
            raise RunError("请将声音描述控制在 200 字内。")
        if not isinstance(voice, str) or (model == SYSTEM and voice not in VOICES and not
                                         re.fullmatch(r"apple:[A-Za-z0-9_.-]{3,180}", voice)):
            raise RunError("语音选项无效。")
        if model in SPEAKERS and voice != "auto" and voice not in SPEAKERS[model]:
            raise RunError("请选择该模型提供的音色。")
        if type(rate) is not int or not 100 <= rate <= 310:
            raise RunError("朗读语速超出范围。")
        if model in (SYSTEM,*SPEAKERS) and instructions.strip():
            raise RunError("声音描述仅适用于 VoxCPM2 和 Fish。")
        if model in (VOX,FISH) and voice != "auto":
            raise RunError("此模型不支持 macOS 音色，请改用声音描述。")
        if model == QWEN_TTS and rate != 190:
            raise RunError("此版本的 Qwen3-TTS 使用默认语速。")
        if model == VOX and rate != 190:
            raise RunError("VoxCPM2 请使用默认速度，在声音描述中指明语速。")
        return dict(model=model, text=text.strip(), voice=voice, rate=rate,
                    instructions=instructions.strip(), stream=stream, lightweight=lightweight)
    if kind == "quantize":
        if (type(args.get("bits")) is not int or type(args.get("model")) is not str
                or not ID_PATTERN.fullmatch(args["model"])):
            raise RunError("请指定模型和目标精度。")
        auto = args.get("useAuto", False)
        if type(auto) is not bool:
            raise RunError("自动选择参数无效。")
        return dict(model=args["model"],bits=args["bits"],useAuto=auto)
    if kind == "generate":
        return validate_motion(args)
    if kind == "video":
        path = args.get("path")
        step = args.get("step", 5)
        audio = args.get("audio", True)
        if (not isinstance(path, str) or not path.startswith("/") or "\0" in path
                or type(step) is not int or step not in (1,2,5,10,30) or type(audio) is not bool):
            raise RunError("请检查视频文件和采样间隔。")
        model = args.get("model", VISION)
        asr = args.get("audioModel", WHISPER)
        if model not in (VISION, VISION_V2) or not isinstance(asr, str) or not ID_PATTERN.fullmatch(asr):
            raise RunError("视频分析模型无效。")
        return dict(path=path, step=step, audio=audio, model=model, audioModel=asr)
    if kind == "asr":
        language, path = args.get("language", "auto"), args.get("path")
        model = args.get("model", WHISPER)
        if not isinstance(model, str) or not ID_PATTERN.fullmatch(model):
            raise RunError("请选择有效的语音识别模型。")
        if language not in LANGUAGES:
            raise RunError("转写语言无效。")
        if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
            raise RunError("请先选择音频文件。")
        result=dict(model=model, path=path, language=language, simplified=args.get("simplified", True) is not False)
        title=args.get("noteTitle")
        if isinstance(title,str) and title.strip() and len(title)<=512:
            result["noteTitle"]=title
        return result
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
    wait_code: str = "pending"
    pressure_yields: int = 0
    stable_since: float = 0
    charge: int = 0
    window: dict = field(default_factory=dict)
    # Live KV can move down only once per answer. No original prompt is
    # reconstructed from text: a replay uses the same window and token IDs.
    kv_pending: str = ""
    # Only local tokenizer results may populate this map. Never take counts from an API caller.
    prompt_counts: dict = field(default_factory=dict)
    count_attempts: set = field(default_factory=set)
    counting: bool = False
    count_scope: str = ""
    account: object = None
    ledger: object = field(default=None, repr=False, compare=False)
    protected_until: float = 0
    promoted: bool = False
    kv_change: dict = field(default_factory=dict)
    kv_warning_since: float = 0
    kv_started: float = 0
    prompt_tokens: int = 0
    # Only a fresh, foreground desktop turn may drop its provisional autosave.
    provisional_autosave: bool = False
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
    first_decode: float = 0
    restored_tokens: int = 0
    work_started: float = 0
    checkpoint: object = None
    advancing: bool = False
    final_bits: int = 0
    precision_modes: dict = field(default_factory=dict)
    variants: dict = field(default_factory=dict)
    manual_copies: set = field(default_factory=set)
    bits: int = 0
    percent: int = 0
    fixed_tail: bool = False
    pressure_since: float = 0
    budget_exhausted: bool = False
    on_demand: set = field(default_factory=set)
    waits_for: str = ""
    automatic_copy: bool = False
    next_bits: int = 0
    reloads: list = field(default_factory=list)
    probing: bool = False
    interactive: bool = False
    interrupted: bool = False
    stop_at_boundary: bool = False
    kept_worker: bool = False
    planes: bool = False
    swap_bytes: int = 0
    restore_bytes: int = 0
    calibration: dict = field(default_factory=dict)
    record: object = None
    progress: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict, repr=False)
    batch: list = field(default_factory=list, repr=False)
    batch_reserve: int = 0

    client: str = ""
    preparing: bool = False
    # Opaque per-invocation identity, never the caller's public request ID.
    resume_key: str = field(default_factory=lambda: secrets.token_hex(16), repr=False)
    prefilling: bool = False
    cache_limit: int = 0
    prefix_config: dict = field(default_factory=dict, repr=False)
    saved_tokens: int = 0
    reused_tokens: int = 0
    # Explicit routing hint for read-only model advice, never taken from user messages.
    intent: tuple = ()
    maintenance: bool = False

    def discard(self):
        if self.checkpoint is not None:
            try:
                self.checkpoint.cleanup()
            except OSError:
                pass  # App-level temporary directory remains the final owner.
            self.checkpoint = None

        if self.record:
            try:
                self.record.discard()
            except (OSError,ValueError):
                pass
            self.record=None

    def rank(self, now):
        # Interactive voice > chat > batch, with finite promotion for older work.
        tier = 3 if self.background else {"asr": 0, "tts": 0, "chat": 1, "video": 3, "generate": 3, "quantize": 3}[self.kind]
        return (-1 if self.interactive else max(0, tier - int((now-self.created) // 10)), self.created)

    def view(self):
        info = {"id": self.id, "kind": self.kind, "stage": self.stage, "background": self.background,
                "running": bool(self.started), "charge": self.charge, "choice": self.choice,
                "cursor": self.cursor, "resumed": self.resumed, "target": self.target,
                "adaptive": self.adaptive, "finalBits": self.final_bits,
                "model": self.args.get("model",""), "bits": self.bits, "percent":self.percent,
                "canBackground": self.sink is None and not self.interactive and not self.background
                                 and self.window.get("engine")!="foundation" and self.args.get("model")!="apple-foundation",
                "nextBits": self.next_bits,"recoverable":bool(self.record and not self.record.warned)}
        if self.client:
            info.update(client=self.client, preparing=self.preparing)
        if self.kind == "tts":
            info.update(lightweight=self.args.get("lightweight",False),
                        audioSeconds=getattr(self.checkpoint,"seconds",0))
        return info


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    amount: int = 0
    model: str = ""
    level: int = 0
    bits: int = 0
    window: dict = field(default_factory=dict, hash=False)


def budget(total):
    # Leave at least 3 GiB to the desktop on standard Macs.
    if not total:
        return 2 * GIB
    return max(1 * GIB, min(total*2//3, total-max(3*GIB, total//4)))


# Before a calibrated observation assume zero savings. The controller also
# charges any higher measured process footprint, including allocator overhead.
def chat_charge(models, key, level):
    row=models[key]
    saving=row.get("layerSavings",(0,0,0))[level]
    return max(1, row["estimateMiB"]-saving)*MIB


def guarded(job, row, bits, *, compact=False):
    copy=not compact and bits!=row.get("bits")
    if not row.get("_comparisons") and not (copy and row.get("_probes")):
        return False
    language=job.intent[0] if job.intent else profile(job.args)[0]
    if copy:
        grade=measured(row,bits,language)
        if grade is not None and not grade["eligible"]:
            return True
    return regression(row,bits,language,compact=compact)


def profiles(job, model, pressure):
    """Only use validated, pre-generated copies. Never convert on the request path."""
    key = model["id"]
    source = model["bits"] if type(model["bits"]) is int else 0
    mode = job.precision_modes.get(key)
    if mode is None or not source:
        return [source]
    if mode != "auto":
        return [int(mode)] if mode.isdigit() else [source]
    # Limit a response to one optional full-model change. A severe pressure
    # interruption later must not promote it back to its original size.
    if job.next_bits or job.reloads:
        return [job.next_bits or job.bits]
    cached = sorted((b for k,b in job.variants if k==key and (k,b) not in job.manual_copies
                     and not guarded(job,model,b)),reverse=True)
    if job.kv_pending and job.bits in (source,*cached):
        # A KV rebuild alone must never silently change the weights.
        return [job.bits]
    if pressure != "warning":
        return [source,*cached]
    if job.deep:
        return [*reversed(cached),source]
    # Prefer a small step down. The 4 -> 3 re-quantization showed substantial
    # drift in paired language measurements. Keep it as a last resort.
    return [*(bits for bits in cached if bits >= 4),source,*(bits for bits in cached if bits < 4)]


def variant_cost(job, model, bits):
    return reservation(model, job.variants.get((model["id"], bits)))


def can_rebuild_kv(job, row):
    """Only token-replayable, non-structured Auto turns can change KV format."""
    return bool(job.kind=="chat" and job.prefix and job.window.get("kvBits")==16
                and job.window.get("context") and not job.args.get("kvBits")
                and not (job.batch or job.probing or job.maintenance or job.preparing
                         or job.args.get("embedding") or job.args.get("contract") or job.kv_change)
                and row.get("engine","mlx") in ("mlx","llama.cpp") and row.get("kv8")
                and not guarded(job,row,job.bits,compact=True)
                and token_charge(row,8)<token_charge(row,16))


def kv_relief(job, row, pressure, budget_room, now):
    """Identify a useful, bounded 16 -> 8 replay, without allocating a second KV."""
    if (pressure=="critical" or job.kv_pending or job.next_bits or job.yield_requested.is_set() or job.cancel.is_set()
            or not can_rebuild_kv(job,row) or job.cursor>=job.args.get("maxTokens",512)):
        return ""
    if pressure!="warning":
        job.kv_warning_since=0
    if budget_room>=0 and pressure!="warning":
        return ""
    # Compare *net* reservation relief, including the MLX attention workspace.
    delta=job.window.get("kvReliefBytes",0)
    if delta<=0:
        return ""
    if budget_room<0:
        return "budget" if delta>=-budget_room else ""
    # A transient warning or nearly complete answer rarely justifies replay.
    # MLX grows KV lazily, so price the populated prefix, not the window limit.
    populated=job.prompt_tokens+job.cursor
    if row.get("engine")=="llama.cpp":
        # The native worker rounds prompt + output limit up to a 256-token block.
        populated=((job.prompt_tokens+job.args.get("maxTokens",512)+255)//256)*256
    delta=min(delta,populated*(token_charge(row,16)-token_charge(row,8)))
    if delta<64*MIB or job.args.get("maxTokens",512)-job.cursor<16:
        return ""
    job.kv_warning_since=job.kv_warning_since or now
    return "pressure" if now-job.kv_warning_since>=2 else ""


def lighter_copy(job, row, pressure, free, level, now):
    """Choose a prevalidated same-tokenizer checkpoint after sustained pressure."""
    name = row["id"]
    if (job.kind != "chat" or not job.bits or not job.cursor or job.next_bits or job.reloads
            or job.precision_modes.get(name) != "auto" or job.yield_requested.is_set()):
        return 0
    urgent = free is not None and free < 768*MIB
    if pressure != "warning" and not urgent:
        job.pressure_since = 0
        return 0
    if not urgent:
        # Give the cheap in-process adjustment a chance to work first.
        if job.adaptive and not level:
            return 0
        job.pressure_since = job.pressure_since or now
        if now-job.pressure_since < 3:
            return 0
    # A full change costs a cold start and a replay of the committed IDs.
    # Ignore small savings and avoid promoting a 3-bit copy in balanced mode.
    options = sorted((b for k,b in job.variants if k == name and b < job.bits and (k,b) not in job.manual_copies
                      and (b >= 4 or job.deep)),reverse=not job.deep)
    # Compare identical windows. A long context must not make a nearly
    # identical weight copy look like a worthwhile cold restart.
    context,kv=job.window.get("context"),job.window.get("kvBits")
    for bits in options:
        if guarded(job,row,bits) or (kv==8 and not job.args.get("kvBits") and guarded(job,row,bits,compact=True)):
            continue
        if window_charge(row,variant_cost(job,row,bits),context,kv) + 64*MIB <= job.charge:
            return bits
    return 0


def plan(job, *, models, installed, preference, cap, available, pressure,
         busy, warm, footprints, warm_level=0, warm_bits=0, warm_charge=0, asr_reserve=None, timings=None, restore_warm=False,
         owner_limit=0, owner_room=None):
    if job.kind in busy:
        return Decision("wait", "通道正忙")
    if pressure == "critical":
        return Decision("wait", "内存压力过高")
    if job.batch and (pressure != "normal" or available is None):
        return Decision("wait","等待系统内存恢复")
    resident = {k: max(footprints.get(k, 0), j.charge) for k, j in busy.items()}
    if warm and "chat" not in busy:
        resident["chat"] = max(footprints.get("chat", 0), warm_charge or chat_charge(models, warm, warm_level))
    # Available excludes allocations already materialized. Subtract only pending reservations.
    pending = sum(max(0, j.charge-footprints.get(k, 0)) for k, j in busy.items())
    headroom = cap-sum(resident.values())
    room = headroom if available is None else min(headroom, available-pending-384*MIB)
    system_room = room

    def quota(required):
        # The global speech reserve is not charged to each client's quota.
        if owner_room is not None and required > owner_room:
            if required > owner_limit:
                return Decision("reject", "任务超过当前应用的内存配额。")
            return Decision("wait", "等待当前应用释放内存配额")
        return None

    if owner_room is not None:
        room = min(room, owner_room)

    if asr_reserve is None:
        asr_reserve = models[WHISPER]["estimateMiB"] * MIB

    if job.kind == "quantize":
        if job.args["model"] not in installed:
            return Decision("reject","请先安装源权重。")
        if pressure != "normal" or available is None:
            return Decision("wait","等待系统内存恢复")
        row=models[job.args["model"]]
        if speech_file(row):
            cost=384*MIB
        else:
            # Conversion itself streams blocks. The subsequent offline check
            # loads the candidate and, when affordable, the source in turn.
            cost=max(768*MIB,estimate(row,job.args["bits"])+1024*MIB)
            # Never let a restart drop the source comparison after the
            # first layout failed. Wait until the paired test fits again.
            if job.progress.get("refine") or row["bytes"]+1024*MIB<=room:
                cost=max(cost,row["bytes"]+1024*MIB)
        if denial := quota(cost):
            return denial
        if cost > cap:
            return Decision("reject","本机内存预算过低，无法量化。")
        if cost <= room:
            return Decision("run","本地量化",cost,job.args["model"],bits=job.args["bits"])
        if warm and "chat" not in busy and not job.resumed:
            return Decision("evict","为量化释放闲置对话模型")
        return Decision("wait","等待量化所需的内存")

    if job.kind == "generate":
        model = job.args["model"]
        if job.cursor < 5 and model not in installed:
            return Decision("reject", "请先在模型库下载完整的视频生成模型。")
        if pressure == "warning":
            return Decision("wait", "内存紧张，等待恢复")
        amounts = charges(job.args["profile"], model)
        reserve = asr_reserve
        if max(amounts[stage(job.cursor):]) + reserve > cap:
            return Decision("reject", "预算不足以完成该规格的视频，请选择更小的画面。")
        amount = amounts[stage(job.cursor)]
        if denial := quota(max(amounts[stage(job.cursor):])):
            return denial
        desired = amount + (0 if "asr" in busy else reserve)
        if amount <= room and desired <= system_room:
            return Decision("run", label(job.cursor), amount, model)
        if warm and "chat" not in busy and (not job.resumed or time.monotonic()-job.requeued >= 1):
            return Decision("evict", "为视频生成释放闲置文本模型")
        return Decision("wait", "等待视频生成空间")

    if job.kind == "video":
        if pressure == "warning":
            return Decision("wait", "内存紧张，等待恢复")
        asr = job.args.get("audioModel", WHISPER)
        if job.args.get("audio", True) and (asr not in installed or models[asr]["kind"] != "asr"):
            return Decision("reject", "指定的字幕模型尚未就绪。")
        voice = 0 if "asr" in busy or not job.args.get("audio", True) else models[asr]["estimateMiB"]*MIB
        if denial := quota(VIDEO_RESERVE):
            return denial
        desired = VIDEO_RESERVE + voice
        if desired > cap:
            return Decision("reject", "预算不足以同时容纳视频和转写预留。")
        if VIDEO_RESERVE <= room and desired <= system_room:
            return Decision("run", "从已完成的画面继续" if job.resumed else "后台画面分析",
                            VIDEO_RESERVE, job.args.get("model", VISION))
        # A resumed video may need the exact RAM just granted to a foreground
        # turn. Give a follow-up one second, not the full model idle timeout.
        if warm and "chat" not in busy and (not job.resumed or time.monotonic()-job.requeued >= 1):
            return Decision("evict", "为视频分析释放闲置文本模型")
        return Decision("wait", "等待视频分析空间")

    if job.kind in ("asr", "tts"):
        name = job.args.get("model", WHISPER if job.kind == "asr" else SYSTEM)
        if name == SYSTEM and job.kind == "tts":
            options = [(192*MIB, 0)]
        else:
            if name not in installed or models[name]["kind"] != job.kind:
                return Decision("reject", "指定的语音模型尚未安装、类型不符或已损坏。")
            row = models[name]
            options = [(variant_cost(job, row, b), b) for b in profiles(job, row, pressure)]
        if denial := quota(min(cost for cost, bits in options)):
            return denial
        if min(cost for cost, bits in options) > cap:
            return Decision("reject", "当前预算放不下这个语音模型，请选用更小的模型。")
        if pressure == "warning" and job.kind == "tts" and name != SYSTEM:
            return Decision("wait", "内存紧张，等待语音模型加载空间")
        for cost, bits in options:
            if cost <= room:
                return Decision("run", "离线转写" if job.kind == "asr" else "本地语音合成",
                                cost, name, bits=bits)
        if warm and "chat" not in busy:
            return Decision("evict", "为语音释放闲置文本模型")
        return Decision("wait", "等待可用内存")

    selected = job.args["model"]
    choices = [i for i in installed if models[i]["kind"] == "chat"]
    language = job.intent[0] if job.intent else profile(job.args)[0]
    if selected != "auto":
        if selected not in choices:
            return Decision("reject", "指定模型尚未安装或不完整。")
        choices = [selected]
    else:
        if not choices:
            return Decision("reject", "未找到可用的文本模型。")
        choices = [k for k in choices if member(models[k]) and
                   any(eligible(models[k], b, language) for b in profiles(job, models[k], pressure))]
        if not choices:
            return Decision("reject", "请先选择或安装文本模型。")
        if pressure == "warning":
            preference = "compact"
    # Always leave capacity for foreground transcription. The active ASR slot already counts.
    reserve = 0 if "asr" in busy else asr_reserve
    if pressure == "warning":
        reserve += 384 * MIB
    after_idle = headroom + resident.get("chat", 0)
    occupied = footprints.get("chat", 0) if warm else 0
    physical = None if available is None else available - pending - 384*MIB - reserve
    # Plain-text dispatch may use any enabled backend. Explicit model choices
    # must never fall through to a different engine or a different precision.
    def incompatible(row):
        native=row.get("engine","mlx")!="mlx"
        if native and (job.batch or job.args.get("embedding") or job.args.get("contract")):
            return "此任务需要支持向量、批处理或结构化输出的 MLX 模型。"
        if row.get("system") and ((job.record and not job.provisional_autosave) or job.resumed or
                                  (job.background and not job.probing)):
            return "系统模型不提供可重放的生成记录，请选择 MLX 或 GGUF。"
        if not row.get("kv8") and job.args.get("kvBits")==8:
            return "此模型未验证 8 位 KV 缓存，请使用自动或 16 位。"
        if row.get("system") and job.args.get("kvBits"):
            return "系统模型由 macOS 管理缓存精度。"
        length=job.args.get("contextWindow",0)
        ceiling=row.get("trainedContext") if row.get("kvBytesPerToken") else row.get("context")
        if length and ceiling and length>ceiling:
            return "所选窗口超过模型或后端支持的上下文长度。"
        return None
    violations={k:incompatible(models[k]) for k in choices}
    choices=[k for k in choices if not violations[k]]
    if not choices:
        return Decision("reject",next(iter(violations.values()),"没有匹配的推理后端。"))
    requested=input_bound(job.args)
    def bound(key,bits):
        count=job.prompt_counts.get((key,bits,models[key].get("revision")))
        if count is None:
            return requested
        return count+job.args.get("maxTokens",512)
    room_for_chat=after_idle-reserve
    if owner_room is not None:
        room_for_chat=min(room_for_chat,owner_room)
    if physical is not None:
        room_for_chat=min(room_for_chat,physical+occupied)
    windows={}
    def configurations(key):
        row=models[key]
        for bits in profiles(job,row,pressure):
            if selected == "auto" and not eligible(row, bits, language):
                continue
            native=not bits or bits==row["bits"]
            mode=job.precision_modes.get(key,"auto")
            auto = native and job.adaptive and mode=="auto"
            reuse = warm==key and (not warm_bits or warm_bits==bits)
            # Keep the warm adaptive tier until sufficient headroom persists.
            if job.probing and warm_level:
                # A fixed reference must start with the original weights.
                reuse=False
            level = warm_level if auto and reuse else 0
            if not row.get("planes") and not job.deep:
                level=min(level,1)
            if row.get("planes") and not auto:
                level={"light":1,"compact":2}.get(mode,0)
            last = 2 if row.get("planes") and auto else level
            tiers=list(range(level,last+1))
            if level and auto and reuse and pressure=="normal" and restore_warm:
                # The full tier also pays for its requested context.
                tiers.insert(0,0)
            for tier in tiers:
                cost=chat_charge(models,key,tier) if native else variant_cost(job,row,bits)
                if not job.batch and not job.args.get("embedding") and (row.get("context") or row.get("engine")):
                    args=job.args
                    if job.prefix and job.window:
                        previous=job.window["kvBits"]
                        context=job.window["context"]
                        # Keep the exact excerpt and every committed ID. Refuse to
                        # upcast a live 8-bit prefix, even after memory recovers.
                        if (can_rebuild_kv(job,row) and
                                (job.kv_pending or window_charge(row,cost,context,16)>room_for_chat)
                                and window_charge(row,cost,context,8)<window_charge(row,cost,context,16)):
                            previous=8
                        args=dict(args,contextWindow=context,kvBits=previous)
                    protect=not args.get("kvBits") and guarded(job,row,bits,compact=True)
                    if protect:
                        args=dict(args,kvBits=16)
                    target=bound(key,bits)
                    window=choose_window(row,args,cost,room_for_chat,pressure,bound=target)
                    if protect:
                        window["qualityGuard"]=True
                    if (key,bits,row.get("revision")) in job.prompt_counts:
                        window["countedInput"]=target-job.args.get("maxTokens",512)
                    if window.get("windowError"):
                        continue
                    if window["kvBits"]==16 and window["kv8"] and not args.get("kvBits"):
                        window["kvReliefBytes"]=max(0,window["bytes"]-window_charge(row,cost,window["context"],8))
                    if job.prefix and job.window.get("kvBits")==16 and window["kvBits"]==8:
                        window["kvReliefBytes"]=window_charge(row,cost,window["context"],16)-window["bytes"]
                    windows[key,bits,tier]=window
                    cost=window["bytes"]
                cost += job.batch_reserve
                if job.batch and reuse and warm_level:
                    reuse = False
                yield bits,tier,cost,reuse
    options=[]
    for model in choices:
        for bits,tier,cost,reuse in configurations(model):
            if (owner_room is not None and cost > owner_room) or cost + reserve > after_idle:
                continue
            extra = max(128*MIB if reuse else 0, cost - occupied)
            if physical is not None and extra > physical:
                continue
            options.append((model,bits,tier,cost,reuse))
            break  # respect the model's precision policy before ranking models
    if options:
        if selected=="auto" and len(options)>1:
            # Prefer enough headroom for the conservative input bound. Never
            # reject based only on that bound; the real tokenizer decides.
            covers=[o for o in options if windows.get(o[:3],{}).get("context",0)>=bound(o[0],o[1])]
            if covers:
                options=covers
        # The welcome model is a fallback. A warm first-run probe must never
        # keep Auto on a 270M model once a regular chat model fits.
        if selected == "auto" and len(options) > 1 and preference != "compact":
            options = [o for o in options if o[0] != DEFAULT_MODEL]
        chosen,reason=select(options,job.args,preference,models,timings,intent=job.intent)
        model,bits,tier,cost,reuse=chosen
        window=windows.get((model,bits,tier),{})
        if warm and not reuse:
            return Decision("evict", "切换模型或推理精度", cost, model, tier, bits, window)
        if selected!="auto":
            reason="继续原模型" if job.resumed else "手动指定"
        elif pressure=="warning":
            reason="内存紧张，优先轻量版"
        if bits and bits!=models[model]["bits"]:
            reason+=" · 本地量化副本"
        elif tier:
            reason+=" · 沿用已降档权重" if reuse and tier==warm_level else " · 按预算加载部分专家补偿位"
        return Decision("run",reason,cost,model,tier,bits,window)
    def minimum(key):
        return min((cost for _,_,cost,_ in configurations(key)),default=cap+1)
    if owner_room is not None:
        if denial := quota(min(minimum(key) for key in choices)):
            return denial
    if all(minimum(i) + reserve > cap for i in choices):
        return Decision("reject", "当前预算无法容纳文本模型和语音预留空间。")
    return Decision("wait", "等待可用内存")
