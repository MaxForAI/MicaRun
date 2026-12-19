"""Generate an authenticated OpenAPI view of this running instance, without secrets."""
from . import VERSION
from .api_inputs import ENDPOINTS, MODELS, UPLOADS
from .motion_spec import PROFILES
from .routing import FASTWAN, LANGUAGES, SYSTEM, VOICES, VOX


def selection_rules(body, kind, available, defaults):
    """Describe constraints for both an explicit model and an omitted default."""
    for model in available[kind]:
        limits = {}
        if kind == "tts":
            if model == SYSTEM:
                limits["instructions"] = {"pattern": r"^\s*$"}
                limits["lightweight"] = {"const":False}
            else:
                limits["voice"] = {"const":"auto"}
            if model == VOX:
                limits["speed"] = {"const":1}
        if model == FASTWAN:
            limits["adaptive"] = {"const":False}
        if limits:
            match = {"properties":{"model":{"const":model}}}
            if model != defaults[kind]:
                match["required"] = ["model"]
            body.setdefault("allOf", []).append({"if":match,"then":{"properties":limits}})
    if kind == "video" and defaults["videoAsr"] not in available["asr"]:
        # A removed subtitle default must not block image-only analysis.
        body["anyOf"] = [{"required":["audio"], "properties":{"audio":{"const":False}}}]
        if available["asr"]:
            body["anyOf"].append({"required":["audio_model"]})


def schema(available, defaults, port):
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
    message = {"type":"object", "required":["role","content"], "additionalProperties":False,
               "properties":{"role":enum(("system","user","assistant")), "content":text(48000),
                             "name":{"type":"string"}}}
    properties = {
        "chat": {"messages":{"type":"array","items":message,"minItems":1,"maxItems":80},
                 "stream":boolean, "temperature":{"type":"number","minimum":0,"maximum":2},
                 "max_tokens":tokens,"max_completion_tokens":tokens,
                 "stream_options":{"type":"object","properties":{"include_usage":boolean}},
                 "n":{"type":"integer","enum":[1]}},
        "asr": {"file":file, "language":enum(LANGUAGES), "response_format":enum(["json"])},
        "tts": {"input":text(5000), "voice":dict(enum(VOICES), default="auto",
                         description="本地神经语音请用 auto。其他选项仅适用于 macOS 系统声音。"),
                "instructions":{"type":"string","maxLength":200,"description":"仅 VoxCPM2 和 Fish 支持声音描述。"},
                "lightweight":dict(boolean, default=False, description="轻量推理。VoxCPM2 用 6 步，Fish 在内存中使用混合 4 位。音色可能变化。"),
                "speed":{"type":"number","minimum":.55,"maximum":1.63,"default":1,
                         "description":"VoxCPM2 仅支持 1，可在声音描述中指定语速。"},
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
    registry = fields(object=string, data=array(model_row),
                      defaults=fields(**{k:string for k in defaults}))
    frame = fields(index=integer, timeMs=integer, text=string, tags=array(string))
    cue = fields(**{"from":integer,"to":integer,"text":string})
    video = fields(model=string, duration=number, interval=number, frames=array(frame),
                   audio=enum(["ready","skipped","silent","failed"]))
    video["properties"].update(audio_model=string, text=string, segments=array(cue))
    choice = fields(index=integer, message=fields(role=string,content=string), finish_reason=string)
    chat = fields(id=string, created=integer, model=string, object=string, choices=array(choice),
                  usage=fields(prompt_tokens=integer, completion_tokens=integer, total_tokens=integer))
    responses = {"chat":chat, "asr":fields(model=string,text=string), "video":video}
    error = {"description":"请求或推理失败。",
             "content":{json_type:{"schema":fields(error=fields(message=string,type=string,code=string))}}}
    paths = {MODELS.decode():{"get":{"operationId":"listModels",
            "responses":{"200":{"description":"本机可用模型和 API 默认值。",
                        "content":{json_type:{"schema":registry}}}, "default":error}}}}
    for path, kind in ENDPOINTS.items():
        mime = "multipart/form-data" if path in UPLOADS else json_type
        body = {"type":"object", "additionalProperties":False, "required":[required[kind]],
                "properties":{"model":selector(kind), **properties[kind]}}
        if defaults[kind] not in available[kind]:
            body["required"].append("model")
        selection_rules(body, kind, available, defaults)
        if kind == "chat":
            body["not"] = {"required":["max_tokens","max_completion_tokens"]}
        response = responses.get(kind, {"type":"string","format":"binary"})
        content = {binary.get(kind, json_type): {"schema": response}}
        if kind == "chat":
            content["text/event-stream"] = {"schema":{"type":"string"}}
        if kind == "tts":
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
        if kind == "tts":
            ok = paths[path.decode()]["post"]["responses"]["200"]
            ok["description"] = "完整 WAV 或流式 PCM。系统声音在文件生成后分块返回。"
            ok["headers"]["X-MicaRun-Sample-Rate"] = {
                "description":"仅流式 PCM 返回，单位为 Hz。",
                "schema":{"type":"integer","enum":[24000,44100,48000]}}
    return {"openapi":"3.1.0", "info":{"title":"MicaRun","version":VERSION},
            "servers":[{"url":f"http://127.0.0.1:{port}"}],
            "components":{"securitySchemes":{"session":{"type":"http","scheme":"bearer"}}},
            "security":[{"session":[]}], "paths":paths}
