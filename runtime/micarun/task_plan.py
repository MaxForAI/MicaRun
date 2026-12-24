"""Read-only scheduling advice for SDK, CLI and local HTTP. Never open a client file."""
import json
import shutil

from .api_inputs import AUDIO_LIMIT, JSON_LIMIT, Problem, speech_request
from .api_jobs import CURSOR_UNITS
from .fairness import identity
from .kit_audio import MAX_PCM, speech_params
from .kit_config import RequestError
from .machine import MIB
from .memory_plan import snapshot, window_fields
from .motion_spec import PROFILES, charges
from .routing import DEFAULTS, SYSTEM, WHISPER, available_models

FIELDS = {"kind", "model", "precision", "profile", "audio", "audioModel", "persistent", "inputBytes", "voice",
          "contextWindow", "kvBits"}


def task_plan(control, options, components, *, defaults=None, storage=None, http=False,
              session=None, shelf=None, owner=None, jobs_per_key=None):
    """Snapshot only. Storage is a lower bound for journal admission, not a file-size prediction."""
    if type(options) is not dict or options.keys()-FIELDS:
        raise RequestError("invalidRequest","资源预估参数无效。")
    kind=options.get("kind")
    if not isinstance(kind,str) or kind not in CURSOR_UNITS:
        raise RequestError("invalidRequest","请选择文本、语音或视频任务。")
    model=options.get("model",(defaults or DEFAULTS)[kind])
    persistent=options.get("persistent",False)
    size=options.get("inputBytes",0)
    # Multipart video enables subtitles by default. The native SDK and CLI
    # explicitly opt out unless the caller requests them.
    audio=options.get("audio",http and kind=="video")
    precision=options.get("precision")
    if (not isinstance(model,str) or type(persistent) is not bool or type(audio) is not bool
            or type(size) is not int or not 0<=size<=4*1024**3
            or ({"contextWindow","kvBits"} & options.keys() and kind!="chat")
            or ({"audio","audioModel"} & options.keys() and kind!="video")
            or ("profile" in options and (kind!="generate" or not isinstance(options["profile"],str)
                                         or options["profile"] not in PROFILES))
            or ("audioModel" in options and not isinstance(options["audioModel"],str))
            or ("voice" in options and (kind!="tts" or not isinstance(options["voice"],str)))
            or (precision is not None and (kind not in ("chat","asr") or
                (http and (kind!="chat" or precision not in ("source","desktop"))) or
                (not http and type(precision) is not int and precision not in ("source","saved","auto"))))):
        raise RequestError("invalidRequest","预估选项与任务类型不符。")
    info=dict(kind=kind,model=model,action="reject",bits=0,level=0,bytes=0,supported=False,
              modelReady=False,contextChecked=False,resumeUnit=CURSOR_UNITS[kind],
              persistent=persistent,jobLimitChecked=False,keyJobLimitChecked=False,
              diskRequiredBytes=size+256*MIB if persistent else 0)
    args={"model":model}
    if kind=="chat":
        args.update(messages=[dict(role="user",content="…")],
                    **window_fields(options,lambda msg:RequestError("invalidRequest",msg)))
    elif kind=="asr":
        args.update(path="/estimate.wav")
    elif kind=="tts":
        args.update(text="…")
        if "voice" in options and "tts" in components:
            try:
                if http:
                    body=dict(voice=options["voice"],input="…")
                    if "model" in options:
                        body["model"]=model
                    args=speech_request(json.dumps(body).encode(),model,control.voices,control.installed)
                    model=info["model"]=args["model"]
                elif session is not None:
                    args=speech_params(session,dict(args,voice=options["voice"]))
                    # Only the granted preset qualifies, never the raw model.
                    if model!=SYSTEM:
                        components=set(components) | {"neuralVoice"}
                else:
                    args["voice"]=options["voice"]
            except (Problem,RequestError) as exc:
                if (isinstance(exc,Problem) and exc.code==400) or exc.code=="invalidRequest":
                    raise RequestError("invalidRequest",str(exc)) from None
                # Do not reveal whether another app's private voice exists.
                return dict(info,code="voiceUnavailable",reason="音色未授权或尚未就绪。")
    elif kind=="video":
        args.update(path="/estimate.mp4",audio=audio,audioModel=options.get("audioModel",(defaults or DEFAULTS).get("videoAsr", WHISPER)))
    else:
        args.update(prompt="…",profile=options.get("profile","standard"))
    supported=(kind in components and (kind!="tts" or model==SYSTEM or "neuralVoice" in components)
               and (not audio or "asr" in components))
    info["supported"]=supported
    if not supported:
        return dict(info,code="unsupported",reason="当前组件或连接不支持此能力。")
    if persistent and storage is None:
        return dict(info,code="forbidden",reason="此连接未启用持久作业。")
    if http:
        info["inputLimitBytes"]=AUDIO_LIMIT if kind in ("video","asr") else JSON_LIMIT
    elif kind=="video" and persistent:
        info["inputLimitBytes"]=AUDIO_LIMIT
    elif kind=="asr" and (persistent or session is not None and "manage" not in components):
        info["inputLimitBytes"]=MAX_PCM
        if persistent and size:
            info["diskRequiredBytes"]+=44  # Header of the private PCM WAV file.
    with control.condition:
        installed=available_models(control.engines.models,control.installed)
        ready=model in installed[kind] and (not audio or args["audioModel"] in installed["asr"])
        row=control.engines.models.get(model,{})
        if kind=="chat" and row.get("kind")=="chat":
            # Guests may inspect selected, installed models only. The public
            # download catalog is available to the owner and local API.
            if not ready and not row.get("imported") and (http or "manage" in components):
                guidance=snapshot(row,control.snapshot(),args)
                info.update({k:v for k,v in guidance.items() if v is not None})
                info["bits"]=row.get("bits") or 0
            if persistent and row.get("system"):
                return dict(info,code="unsupported",reason="系统模型不支持持久作业。")
        if not ready:
            return dict(info,code="missingModel",reason="模型或字幕所需的转写模型尚未就绪。")
        info["modelReady"]=True
        if "inputLimitBytes" in info and size>info["inputLimitBytes"]:
            return dict(info,code="inputTooLarge",reason="输入超过此接口的大小上限，请分段处理。")
        if kind=="asr" and not http and "inputLimitBytes" in info and size%2:
            return dict(info,code="invalidInputSize",reason="16 位 PCM 音频需要完整的采样点。")
        if kind=="video" and persistent and not http and 0<size<8:
            return dict(info,code="invalidInputSize",reason="视频文件不完整。")
        if persistent:
            if shelf is not None:
                info["jobLimitChecked"]=True
                info["keyJobLimitChecked"]=owner is not None and jobs_per_key is not None
                limit=shelf.limit_code(owner,jobs_per_key)
                if limit=="jobLimit":
                    return dict(info,code="jobLimit",reason="作业区已满，请先清除旧作业。")
                if limit=="keyJobLimit":
                    return dict(info,code=limit,reason="此作业密钥的保存名额已满，请清理自己的旧作业。")
            try:
                free=shutil.disk_usage(storage).free
            except OSError:
                return dict(info,code="storageUnavailable",reason="无法读取本机存储空间。")
            if free<=info["diskRequiredBytes"]:
                return dict(info,code="insufficientSpace",reason="可用磁盘空间不足以保存输入和进度。")
        if control.paused or control.stopping or control.suspended or control.releasing or control.restart_ticket:
            return dict(info,action="wait",code="paused",reason="正在释放资源或已暂停接单。")
        background=persistent or kind in ("video","generate")
        client=session.label if session is not None else getattr(shelf,"client","")
        account=identity(client,owner or ("anonymous" if http else None))
        if control.accounts.full(account,control.queue):
            return dict(info,action="wait",code="clientQueue",reason="当前应用的排队名额已满，请稍后再提交。")
        if control.queue_full(background=background):
            return dict(info,action="wait",code="queueFull",reason="队列已满，请稍后再提交。")
        if (not persistent and session is not None and len(session.jobs)>=session.MAX_LIVE):
            return dict(info,action="wait",code="clientBusy",reason="当前连接的任务过多，请稍后再提交。")
        # A saved job, video analysis or render always takes a background slot.
        # The same model may still accept a short live request at warning level.
        pressure=control._read()[3]
        policy = "auto" if not http and precision is None else precision
        d=control.forecast(kind,args,precision=policy,http=http,persistent=persistent,
                           account=account,client=client)
        code={"run":"ready","evict":"releaseIdle","wait":"capacity","reject":"budget"}.get(d.action,"unknown")
        if d.reason in ("等待当前应用释放内存配额","任务超过当前应用的内存配额。"):
            code="clientMemory"
        elif d.action=="wait" and kind in control.busy:
            code="busy"
        elif d.action=="wait" and pressure in ("warning","critical"):
            code="memoryPressure"
        info.update(model=d.model or model,bytes=d.amount,bits=d.bits,level=d.level,
                    action=d.action,code=code,reason=d.reason)
        if kind=="chat":
            info.update({k:v for k,v in getattr(d,"window",{}).items() if v is not None})
        if kind=="generate":
            info["peakStageBytes"]=max(charges(args["profile"],model))
        if d.action=="reject":
            return info
        if pressure=="critical" or (background and pressure=="warning"):
            return dict(info,action="wait",code="memoryPressure",reason="等待系统内存压力降低。")
        if background and any(not item.background and item.kind not in control.busy for item in control.queue):
            return dict(info,action="wait",code="foreground",reason="等待前台任务。")
        return info


def describe(kinds):
    flag = {"type":"boolean"}
    count = {"type":"integer","minimum":0}
    fields = {
        "kind":{"enum":list(kinds)}, "model":{"type":"string"},
        "action":{"enum":["run","evict","wait","reject"]},
        "code":{"type":"string","description":"建议按该字段判断能否重试。"},
        "reason":{"type":"string"}, "bits":count, "bytes":count, "level":count,
        "supported":flag, "modelReady":flag, "contextChecked":flag,
        "resumeUnit":{"enum":sorted(set(CURSOR_UNITS.values()))},
        "persistent":flag, "jobLimitChecked":flag, "keyJobLimitChecked":flag, "diskRequiredBytes":count,
    }
    result = {"type":"object","required":list(fields),
              "properties":dict(fields, inputLimitBytes=count, peakStageBytes=count,context=count,
                  maxContext=count,trainedContext=count,engine={"type":"string"},kvBits=count,kvBytes=count,
                  kv8=flag,qualityGuard=flag,roomBytes=count,downloadBytes=count,fit={"type":"string"})}
    return {"post":{"operationId":"estimateTask",
        "parameters":[{"name":"X-MicaRun-Job-Key","in":"header","required":False,
                       "description":"提供本应用的作业密钥，可同时检查该密钥的保存名额。",
                       "schema":{"type":"string","pattern":"^[a-f0-9]{64}$"}}],
        "description":"资源预估，不分词、不加载权重、不预留内存。磁盘需求仅为保存作业的最低空间。",
        "requestBody":{"required":True,"content":{"application/json":{"schema":{
            "type":"object","additionalProperties":False,"required":["kind"],"properties":{
                "kind":fields["kind"],"model":{"type":"string"},
                "precision":{"enum":["desktop","source"]},"persistent":{"type":"boolean"},
                "kvBits":{"enum":[0,8,16]},"contextWindow":{"anyOf":[{"const":0},
                    {"type":"integer","minimum":256,"maximum":32768}]},
                "inputBytes":{"type":"integer","minimum":0,"maximum":4*1024**3},
                "voice":{"type":"string","description":"语音合成可选的音色或已授权预设 ID。"},
                "audio":{"type":"boolean","default":True},
                "audioModel":{"type":"string"},"profile":{"enum":["quick","standard","wide","native"]}}}}}},
        "responses":{"200":{"description":"组件、模型、准入决策、恢复单位及内存和磁盘估算",
                   "content":{"application/json":{"schema":result}}}}}}
