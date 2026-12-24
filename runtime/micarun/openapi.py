"""Generate an authenticated OpenAPI view of this running instance, without secrets."""
from . import VERSION
from .api_inputs import ENDPOINTS, MODELS, UPLOADS, VOICE_LIST
from .motion_spec import PROFILES
from .routing import FASTWAN, LANGUAGES, SYSTEM, VOICES, VOX, SPEAKERS, QWEN_TTS

PRESET = {"type":"string","pattern":"^preset_[0-9a-f]{16}$"}


def selection_rules(body, kind, available, defaults):
    """Describe constraints for both an explicit model and an omitted default."""
    for model in available[kind]:
        limits = {}
        if kind == "tts":
            if model in (SYSTEM,*SPEAKERS):
                limits["instructions"] = {"pattern": r"^\s*$"}
                limits["lightweight"] = {"const":False}
                limits["voice"] = {"enum":list(VOICES) if model==SYSTEM else ["auto",*SPEAKERS[model]]}
            else:
                limits["voice"] = {"const":"auto"}
            if model in (VOX,QWEN_TTS):
                limits["speed"] = {"const":1}
        if model == FASTWAN:
            limits["adaptive"] = {"const":False}
        if limits:
            match = {"properties":{"model":{"const":model}}}
            if kind=="tts":
                match["not"]={"required":["voice"],"properties":{"voice":PRESET}}
            if model != defaults[kind]:
                match["required"] = ["model"]
            body.setdefault("allOf", []).append({"if":match,"then":{"properties":limits}})
    if kind == "video" and defaults["videoAsr"] not in available["asr"]:
        # A removed subtitle default must not block image-only analysis.
        body["anyOf"] = [{"required":["audio"], "properties":{"audio":{"const":False}}}]
        if available["asr"]:
            body["anyOf"].append({"required":["audio_model"]})


def job_routes(paths, error, components=None):
    """Derive durable requests from the live routes so model availability stays consistent."""
    from copy import deepcopy
    from .api_jobs import JOBS,JOB_MEDIA,KINDS
    kinds=[k for k in KINDS if components is None or k in components]
    key={"type":"string","pattern":"^job_[a-f0-9]{32}$"}
    job={"type":"object","required":["id","status","kind","created_at","expires_at"],
         "properties":{"id":key,"object":{"const":"local.job"},"model":{"type":"string"},
                       "status":{"enum":["queued","running","paused","completed","failed","cancelled"]},
                       "kind":{"enum":[*KINDS,"unknown"]},"phase":{"enum":list(KINDS)},
                       "phase_model":{"type":"string","description":"当前阶段使用的模型 ID"},
                       "bits":{"type":"integer","minimum":0,"maximum":32,
                               "description":"当前阶段选用的权重位宽，0 表示尚未选择或不适用"},
                       "cursor":{"type":"integer","minimum":0},"total":{"type":"integer","minimum":1},
                       "cursor_unit":{"enum":["tokens","milliseconds","frames","segments","steps"]},
                       "wait_code":{"type":"string","description":"排队、释放或等待显式恢复的原因"},
                       "size":{"type":"integer","minimum":1},"content_type":{"type":"string"},
                       "updated_at":{"type":"integer"},"attempt":{"type":"integer","minimum":0},
                       "created_at":{"type":"integer"},"expires_at":{"type":"integer"},"error":{"type":"string"}}}
    job_id={"name":"job_id","in":"path","required":True,"schema":key}
    def response(spec):
        return {"description":"本机作业", "content":{"application/json":{"schema":spec}}}
    def operation(name,method="get",payload=None):
        success="202" if payload else "200"
        result={"operationId":name,"responses":{success:response(job),"default":error}}
        if payload or name=="resumeJob":
            result["responses"]["429"]=dict(error,description="作业数量或排队名额已达上限。重试恢复时仍保留原有断点。")
        if payload:
            result["requestBody"]=payload
        else:
            result["parameters"]=[job_id]
        return {method:result}
    listing={"type":"object","properties":{"object":{"const":"list"},"data":{"type":"array","items":job}}}
    choices=[]
    for endpoint,kind in ENDPOINTS.items():
        if kind not in kinds:
            continue
        original=deepcopy(paths[endpoint.decode()]["post"]["requestBody"])
        if endpoint in UPLOADS:
            url=next(k.decode() for k,v in JOB_MEDIA.items() if v==kind)
            paths[url]=operation("submit"+kind.title()+"Job","post",original)
        else:
            body=original["content"]["application/json"]["schema"]
            if "stream" in body["properties"]:
                body["properties"]["stream"]={"const":False}
            if kind=="tts":
                body["properties"]["response_format"]={"const":"wav"}
            choices.append({"type":"object","additionalProperties":False,"required":["kind","request"],
                            "properties":{"kind":{"const":kind},"request":body}})
    base=JOBS.decode()
    paths[base]={"get":{"operationId":"listJobs","responses":{"200":response(listing),"default":error}},
                 **operation("submitJob","post",{"required":True,
                             "content":{"application/json":{"schema":{"oneOf":choices}}}})}
    paths[base]["post"]["description"]="仅显式提交的作业在本机保存。重启后手动继续，结束后保留 7 天。"
    item=base+"/{job_id}"
    paths[item]={**operation("getJob"),**operation("deleteJob","delete")}
    paths[item]["delete"]["responses"]["200"]=response({"type":"object",
        "properties":{"id":key,"deleted":{"const":True}}})
    for action in ("pause","cancel","resume"):
        paths[item+"/"+action]=operation(action+"Job","post")
    paths[item+"/result"]=operation("getJobResult")
    body=paths[item+"/result"]["get"]["responses"]["200"]["content"]
    body.update({"application/json":{"schema":{"type":"object"}},
                 **{m:{"schema":{"type":"string","format":"binary"}} for m in ("audio/wav","video/mp4")}})
    for url,operations in paths.items():
        if url==base or url.startswith(base+"/"):
            for op in operations.values():
                op.setdefault("parameters",[]).append({
                    "name":"X-MicaRun-Job-Key","in":"header","required":components is not None,
                    "description":"每个应用独立随机生成并妥善保留。重启后用同一作业密钥重新接入。",
                    "schema":{"type":"string","pattern":"^[a-f0-9]{64}$"}})


def schema(available, defaults, port, shared=False, *, embedding_auto=None, components=None):
    def selector(kind, slot=None):
        ids, choice = available[kind], defaults[slot or kind]
        item = {"type":"string", "description":"传入已安装模型 ID。省略时使用本地 API 的独立默认值。"}
        if ids:
            item["enum"] = ids
        else:
            item["description"] = "本机尚未安装此类型的模型。请先在应用中下载。"
        if choice in ids:
            item["default"] = choice
        elif ids:
            item["description"] = "上次设置的默认模型不可用。请明确指定已安装的模型 ID。"
        return item

    def text(limit):
        return {"type":"string", "minLength":1, "maxLength":limit}

    def enum(values):
        return {"type":"string", "enum":list(values)}

    file = {"type":"string", "format":"binary", "description":"本机媒体文件。含表单最多 25 MiB。"}
    boolean = {"type":"boolean"}
    tokens = {"type":"integer","minimum":1,"maximum":2048}
    name = {"type":"string","pattern":"^[A-Za-z0-9_-]{1,64}$"}
    ident = {"type":"string","pattern":"^[A-Za-z0-9_-]{1,160}$"}
    function = {"type":"object","required":["name"],"additionalProperties":False,
                "properties":{"name":name,"description":{"type":"string","maxLength":2048},
                              "strict":boolean,"parameters":{"type":"object"}}}
    tool = {"type":"object","required":["type","function"],"additionalProperties":False,
            "properties":{"type":{"const":"function"},"function":function}}
    call = dict(tool,required=["id","type","function"],properties={
        "type":{"const":"function"},"id":ident,
        "function":{"type":"object","required":["name","arguments"],"additionalProperties":False,
                    "properties":{"name":name,"arguments":{"type":"string"}}}})
    part = {"type":"object","required":["type","text"],"additionalProperties":False,
            "properties":{"type":{"const":"text"},"text":{"type":"string"}}}
    body_text = {"oneOf":[text(96000),{"type":"array","items":part,"minItems":1,"maxItems":128}]}
    plain = {"type":"object", "required":["role","content"], "additionalProperties":False,
             "properties":{"role":enum(("system","developer","user","assistant")),
                           "content":body_text,"name":name}}
    message = {"oneOf":[plain, dict(plain,required=["role","tool_call_id","content"],
        properties={"role":{"const":"tool"},"tool_call_id":ident,"name":name,"content":body_text}),
        dict(plain,required=["role","tool_calls"],properties={"role":{"const":"assistant"},
             "content":{"anyOf":[body_text,{"type":"null"}]},"name":name,
             "tool_calls":{"type":"array","items":call,"minItems":1,"maxItems":16}})]}
    output_format = {"oneOf":[
        {"type":"object","required":["type"],"additionalProperties":False,
         "properties":{"type":enum(["text","json_object"])}},
        {"type":"object","required":["type","json_schema"],"additionalProperties":False,
         "properties":{"type":{"const":"json_schema"},"json_schema":{"type":"object",
             "required":["name","schema"],"additionalProperties":False,
             "properties":{"name":name,"strict":boolean,"description":{"type":"string"},
                           "schema":{"type":"object","description":"对象根节点。支持本地 $defs、anyOf、数组、枚举及基础数值与长度限制。"}}}}}]}
    speakers = [key for m in available["tts"] for key in SPEAKERS.get(m,{})]
    properties = {
        "chat": {"messages":{"type":"array","items":message,"minItems":1,"maxItems":256,
                            "description":"常规最多 80 条共 48000 字符，compact 最多 256 条共 96000 字符。"},
                 "kv_bits":{"enum":[0,8,16],"default":0,"description":"0 为自动，独立于权重精度。"},
                 "context_window":{"anyOf":[{"const":0},{"type":"integer","minimum":256,"maximum":32768}],"default":0},
                 "overflow":{"enum":["reject","compact"],"default":"reject",
                             "description":"compact 仅对普通对话摘录早期完整轮次，可能丢失细节。"},
                 "precision":dict(enum(["source","desktop"]),description="source 使用原始精度，desktop 跟随桌面已安装的副本和精度设置，不触发量化。"),
                 "tools":{"type":"array","items":tool,"maxItems":16,
                          "description":"每轮返回至多一次函数调用。由客户端校验并执行，流式参数需拼接并等待结束标志。"},
                 "tool_choice":{"oneOf":[enum(["none","auto","required"]),dict(tool,
                     properties={"type":{"const":"function"},"function":{"type":"object","required":["name"],
                         "properties":{"name":name},"additionalProperties":False}})]},
                 "parallel_tool_calls":{"const":False},"response_format":output_format,
                 "stream":boolean, "temperature":{"type":"number","minimum":0,"maximum":2},
                 "max_tokens":tokens,"max_completion_tokens":tokens,
                 "stream_options":{"type":"object","properties":{"include_usage":boolean}},
                 "n":{"type":"integer","enum":[1]}},
        "asr": {"file":file, "language":enum(LANGUAGES), "response_format":enum(["json"])},
        "tts": {"input":text(5000), "voice":{"oneOf":[enum([*VOICES,*speakers]),PRESET],
                         "description":"用 GET /v1/audio/voices 查询获准的预设 ID，省略模型可自动使用绑定的模型。"},
                "instructions":{"type":"string","maxLength":200,"description":"仅 VoxCPM2 和 Fish 支持声音描述。"},
                "lightweight":dict(boolean, default=False, description="轻量推理。VoxCPM2 用 6 步，Fish 在内存中使用混合 4 位。音色可能变化。"),
                "speed":{"type":"number","minimum":.55,"maximum":1.63,"default":1,
                         "description":"VoxCPM2 与 Qwen3-TTS 仅支持 1。"},
                "response_format":dict(enum(["wav","pcm"]),
                    description="默认返回完整 WAV。pcm 为流式单声道有符号 16 位小端音频，采样率见响应头。"),
                "stream":dict(boolean, description="设为 true 时使用 pcm。只指定 pcm 也会开启流式输出。")},
        "video": {"file":file, "step":{"type":"integer","enum":[1,2,5,10,30],"default":5},
                  "audio":{"type":"boolean","default":True},
                  "audio_model":selector("asr","videoAsr")},
        "generate": {"prompt":text(1200), "seed":{"type":"integer","minimum":0,"maximum":4294967295},
                     "profile":dict(enum(PROFILES),default="standard"),
                     "adaptive":{"type":"boolean","description":"仅 FastMetal 支持末步降位。"}},
    }
    required = dict(chat="messages", asr="file", tts="input", video="file", generate="prompt")
    names = dict(chat="对话", asr="语音转写", tts="语音合成", video="视频分析", generate="视频生成")
    binary = {"tts":"audio/wav", "generate":"video/mp4"}
    json_type = "application/json"
    string = {"type":"string"}
    number = {"type":"number"}
    integer = {"type":"integer"}

    def fields(**items):
        return {"type":"object", "properties":items, "required":list(items)}

    def array(item):
        return {"type":"array","items":item}

    model_row = fields(id=string, object=string, kind=enum(names), default=boolean,
                       owned_by=string, created=integer)
    model_row["properties"].update(engine=string,kv8=boolean,context=integer,trainedContext=integer,
                                   quantization=string)
    registry = fields(object=string, data=array(model_row),
                      defaults=fields(**{k:string for k in defaults}))
    frame = fields(index=integer, timeMs=integer, text=string, tags=array(string))
    cue = fields(**{"from":integer,"to":integer,"text":string})
    video = fields(model=string, duration=number, interval=number, frames=array(frame),
                   audio=enum(["ready","skipped","silent","failed"]))
    video["properties"].update(audio_model=string, text=string, segments=array(cue))
    assistant = fields(role={"const":"assistant"},content={"type":["string","null"]})
    assistant["properties"]["tool_calls"] = array(call)
    choice = fields(index=integer, message=assistant, finish_reason=enum(["stop","tool_calls","length"]))
    chat = fields(id=string, created=integer, model=string, object=string, choices=array(choice),
                  usage=fields(prompt_tokens=integer, completion_tokens=integer, total_tokens=integer))
    chat["properties"]["micarun"]={"type":"object","properties":{
        "engine":string,"kvBits":integer,"context":integer,"compacted":boolean,
        "compactedTurns":integer,"originalPromptTokens":integer,"diagnostics":{"type":"object","properties":{
            "kvBits":integer,"kvBeforeBits":integer,"kvChangeToken":integer,
            "kvChangeReason":{"type":"string","enum":["budget","pressure","resume"]},
            "kvReservationDelta":{"type":"integer","description":"同一窗口下减少的调度预留字节数，非实测占用。"},
            "kvResumeMs":{"type":"integer","description":"从调度器决定切换到下一个可见文本片段的毫秒数。"},
            "mlpBaseBits":integer,"mlpLowBits":integer,"mlpAdjustedLayers":integer,
            "mlpTotalLayers":integer,"mlpRestored":boolean}}}}
    responses = {"chat":chat, "asr":fields(model=string,text=string), "video":video}
    error = {"description":"请求或推理失败。",
             "content":{json_type:{"schema":fields(error=fields(message=string,type=string,code=string))}}}
    paths = {MODELS.decode():{"get":{"operationId":"listModels",
            "responses":{"200":{"description":"本机可用模型和 API 默认值。",
                        "content":{json_type:{"schema":registry}}}, "default":error}}}}
    public_voice = fields(id=PRESET,name=string,model=string,available=boolean)
    paths[VOICE_LIST.decode()]={"get":{"operationId":"listVoices",
        "summary":"列出用户授权的本机音色",
        "parameters":[{"name":"model","in":"query","schema":{"type":"string","pattern":"^[a-z0-9-]{1,72}$"}}],
        "responses":{"200":{"description":"仅返回已授权的预设，不包含声音描述。",
                            "content":{json_type:{"schema":fields(object={"const":"list"},data=array(public_voice))}}},
                     "default":error}}}
    for path, kind in ENDPOINTS.items():
        mime = "multipart/form-data" if path in UPLOADS else json_type
        body = {"type":"object", "additionalProperties":False, "required":[required[kind]],
                "properties":{"model":selector(kind), **properties[kind]}}
        if defaults[kind] not in available[kind]:
            if kind=="tts" and shared:
                body["anyOf"] = [{"required":["model"]},
                                 {"required":["voice"], "properties":{"voice":PRESET}}]
            else:
                body["required"].append("model")
        selection_rules(body, kind, available, defaults)
        if kind == "chat":
            body["not"] = {"required":["max_tokens","max_completion_tokens"]}
        response = responses.get(kind, {"type":"string","format":"binary"})
        content = {binary.get(kind, json_type): {"schema": response}}
        if kind == "chat":
            content["text/event-stream"] = {"schema":{"type":"string"}}
        if kind == "tts":
            body["if"]={"required":["voice"],"properties":{"voice":PRESET}}
            body["then"]={"not":{"anyOf":[{"required":[k]} for k in ("instructions","speed","lightweight")]}}
            body["not"] = {"required":["stream","response_format"],
                           "anyOf":[{"properties":{"stream":{"const":value}, "response_format":{"const":fmt}}}
                                    for value,fmt in ((False,"pcm"),(True,"wav"))]}
            content["audio/pcm"] = {"schema":response}
        paths[path.decode()] = {"post":{"operationId":kind, "summary":names[kind],
            "x-micarun-ready":bool(available[kind]),
            "requestBody":{"required":True,"content":{mime:{"schema":body}}},
            "responses":{"200":{"description":"推理完成", "content":content,
                         "headers":{"X-MicaRun-Model":{"schema":{"type":"string"}},
                                    "Server-Timing":{"description":"各任务首次排队的总毫秒数，不含中途让出。",
                                                     "schema":{"type":"string","example":"queue;dur=12"}}}},
                         "404":{"description":"模型未就绪或与接口不匹配。"},
                         "503":{"description":"暂停、排队超时或服务暂时不可用。"},
                         "default":error}}}
        if kind == "chat":
            paths[path.decode()]["post"]["responses"]["422"]={"description":"本机推理或输出校验未通过。流式响应通过 error 帧报告错误。"}
            paths[path.decode()]["post"]["responses"]["200"]["headers"]["X-MicaRun-Initial-Bits"]={
                "description":"启动时权重位宽。混合精度不以单一值表示。","schema":{"type":"integer"}}
        if kind == "tts":
            paths[path.decode()]["post"]["responses"]["409"]={"description":"已授权的音色资源未就绪。"}
            ok = paths[path.decode()]["post"]["responses"]["200"]
            ok["description"] = "完整 WAV 或流式 PCM。系统声音在文件生成后分块返回。"
            ok["headers"]["X-MicaRun-Sample-Rate"] = {
                "description":"仅流式 PCM 返回，单位为 Hz。",
                "schema":{"type":"integer","enum":[24000,44100,48000]}}
    from .openapi_text import text_routes
    from .planner import DEFAULT_MODEL
    text_routes(paths,DEFAULT_MODEL in available["chat"] if embedding_auto is None else embedding_auto)
    job_routes(paths,error,components)
    return {"openapi":"3.1.0", "info":{"title":"MicaRun","version":VERSION},
            "servers":[{"url":f"http://127.0.0.1:{port}"}],
            "components":{"securitySchemes":{"session":{"type":"http","scheme":"bearer"}}},
            "security":[{"session":[]}], "paths":paths}
