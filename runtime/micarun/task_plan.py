"""Read-only scheduling advice for SDK, CLI and local HTTP. Never open a client file."""
import shutil

from .api_jobs import CURSOR_UNITS
from .kit_config import RequestError
from .machine import MIB
from .motion_spec import PROFILES, charges
from .routing import DEFAULTS, SYSTEM, WHISPER, available_models

FIELDS = {"kind", "model", "precision", "profile", "audio", "audioModel", "persistent", "inputBytes"}


def task_plan(control, options, components, *, defaults=None, storage=None, http=False):
    """Snapshot only. Storage is a lower bound for journal admission, not a file-size prediction."""
    if type(options) is not dict or options.keys()-FIELDS:
        raise RequestError("invalidRequest","资源预估参数无效。")
    kind=options.get("kind")
    if not isinstance(kind,str) or kind not in CURSOR_UNITS:
        raise RequestError("invalidRequest","请选择文本、语音或视频任务。")
    model=options.get("model",(defaults or DEFAULTS)[kind])
    persistent=options.get("persistent",False)
    size=options.get("inputBytes",0)
    audio=options.get("audio",False)
    precision=options.get("precision")
    if (not isinstance(model,str) or type(persistent) is not bool or type(audio) is not bool
            or type(size) is not int or not 0<=size<=4*1024**3
            or ({"audio","audioModel"} & options.keys() and kind!="video")
            or ("profile" in options and (kind!="generate" or not isinstance(options["profile"],str)
                                         or options["profile"] not in PROFILES))
            or ("audioModel" in options and not isinstance(options["audioModel"],str))
            or (precision is not None and (kind not in ("chat","asr") or
                (http and (kind!="chat" or precision not in ("source","desktop"))) or
                (not http and type(precision) is not int and precision not in ("source","saved","auto"))))):
        raise RequestError("invalidRequest","预估选项与任务类型不符。")
    args={"model":model}
    if kind=="chat":
        args.update(messages=[dict(role="user",content="…")])
    elif kind=="asr":
        args.update(path="/estimate.wav")
    elif kind=="tts":
        args.update(text="…")
    elif kind=="video":
        args.update(path="/estimate.mp4",audio=audio,audioModel=options.get("audioModel",(defaults or DEFAULTS).get("videoAsr", WHISPER)))
    else:
        args.update(prompt="…",profile=options.get("profile","standard"))
    supported=(kind in components and (kind!="tts" or model==SYSTEM or "neuralVoice" in components)
               and (not audio or "asr" in components))
    info=dict(kind=kind,model=model,action="reject",bits=0,level=0,bytes=0,supported=supported,
              modelReady=False,contextChecked=False,resumeUnit=CURSOR_UNITS[kind],
              persistent=persistent,diskRequiredBytes=size+256*MIB if persistent else 0)
    if not supported:
        return dict(info,code="unsupported",reason="当前组件或连接不支持此能力。")
    if persistent and storage is None:
        return dict(info,code="forbidden",reason="此连接未启用持久作业。")
    with control.condition:
        installed=available_models(control.engines.models,control.installed)
        ready=model in installed[kind] and (not audio or args["audioModel"] in installed["asr"])
        if not ready:
            return dict(info,code="missingModel",reason="模型或字幕所需的转写模型尚未就绪。")
        info["modelReady"]=True
        if persistent:
            try:
                free=shutil.disk_usage(storage).free
            except OSError:
                return dict(info,code="storageUnavailable",reason="无法读取本机存储空间。")
            if free<=info["diskRequiredBytes"]:
                return dict(info,code="insufficientSpace",reason="可用磁盘空间不足以保存输入和进度。")
        if control.paused or control.stopping or control.suspended or control.releasing or control.restart_ticket:
            return dict(info,action="wait",code="paused",reason="正在释放资源或已暂停接单。")
        # A saved job, video analysis or render always takes a background slot.
        # The same model may still accept a short live request at warning level.
        background=persistent or kind in ("video","generate")
        pressure=control._read()[3]
        policy = "auto" if not http and precision is None else precision
        d=control.forecast(kind,args,precision=policy,http=http)
        code={"run":"ready","evict":"releaseIdle","wait":"capacity","reject":"budget"}.get(d.action,"unknown")
        if d.action=="wait" and kind in control.busy:
            code="busy"
        elif d.action=="wait" and pressure in ("warning","critical"):
            code="memoryPressure"
        info.update(model=d.model or model,bytes=d.amount,bits=d.bits,level=d.level,
                    action=d.action,code=code,reason=d.reason)
        if kind=="generate":
            info["peakStageBytes"]=max(charges(args["profile"],model))
        if pressure=="critical" or (background and pressure=="warning"):
            return dict(info,action="wait",code="memoryPressure",reason="等待系统内存压力降低。")
        if background and any(not item.background and item.kind not in control.busy for item in control.queue):
            return dict(info,action="wait",code="foreground",reason="等待前台任务。")
        return info


def describe(kinds):
    return {"post":{"operationId":"estimateTask",
        "description":"资源预估，不分词、不加载权重、不预留内存。磁盘需求仅为保存作业的最低空间。",
        "requestBody":{"required":True,"content":{"application/json":{"schema":{
            "type":"object","additionalProperties":False,"required":["kind"],"properties":{
                "kind":{"enum":list(kinds)},"model":{"type":"string"},
                "precision":{"enum":["desktop","source"]},"persistent":{"type":"boolean"},
                "inputBytes":{"type":"integer","minimum":0},"audio":{"type":"boolean"},
                "audioModel":{"type":"string"},"profile":{"enum":["quick","standard","wide","native"]}}}}}},
        "responses":{"200":{"description":"组件、模型、准入决策、恢复单位及内存和磁盘估算",
                   "content":{"application/json":{"schema":{"type":"object","required":[
                       "supported","modelReady","action","reason","bytes","bits","resumeUnit"]}}}}}}}
