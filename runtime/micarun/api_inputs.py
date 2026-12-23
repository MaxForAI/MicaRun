"""Strict, small OpenAI-style request subset. No paths, URLs, code or plugins."""
from email import message_from_bytes
from email.message import Message
import json
import math
import re

from .engines import RunError
from .chat_contract import prepare
from .json_contract import parse, ContractError
from .planner import validate
from .routing import DEFAULTS, FISH, SYSTEM, VOX, WHISPER, SPEAKERS, QWEN_TTS

JSON_LIMIT = 512 * 1024
AUDIO_LIMIT = 25 * 1024 * 1024
MODELS = b"/v1/models"
CHAT = b"/v1/chat/completions"
SPEECH = b"/v1/audio/speech"
ASR = b"/v1/audio/transcriptions"
ANALYSIS = b"/v1/videos/analysis"
GENERATE = b"/v1/videos/generations"
SCHEMA = b"/v1/openapi.json"
VOICE_LIST = b"/v1/audio/voices"
READ_ONLY = (MODELS, SCHEMA, VOICE_LIST)
UPLOADS = (ASR, ANALYSIS)
ENDPOINTS = {CHAT:"chat", SPEECH:"tts", ASR:"asr", ANALYSIS:"video", GENERATE:"generate"}


class Problem(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def need(ok, message="参数无效。", code=400):
    if not ok:
        raise Problem(code, message)


def object_from(raw, allowed):
    try:
        data = parse(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise Problem(400, "请求需使用有效的 UTF-8 JSON。") from None
    need(isinstance(data, dict) and data.keys() <= allowed, "请求包含不支持的参数。")
    return data


def safe_data(kind, **params):
    try:
        data = validate(kind, params)
        json.dumps(data, ensure_ascii=False).encode("utf-8")
        return data
    except RunError as e:
        raise Problem(400, str(e)) from None
    except UnicodeError:
        raise Problem(400, "请使用有效的 Unicode 字符。") from None


def chat_request(raw, default="auto"):
    p = object_from(raw, {"model", "messages", "stream", "temperature", "max_tokens",
                          "max_completion_tokens", "stream_options", "n", "precision", "kv_bits", "context_window", "overflow",
                          "tools", "tool_choice", "parallel_tool_calls", "response_format"})
    need("max_tokens" not in p or "max_completion_tokens" not in p, "请只指定一个输出上限。")
    need(type(p.get("n", 1)) is int and p.get("n", 1) == 1, "一次只能生成一个回答。")
    stream = p.get("stream", False)
    options = p.get("stream_options", {})
    need(type(stream) is bool and isinstance(options, dict) and options.keys() <= {"include_usage"})
    usage = options.get("include_usage", False)
    need(type(usage) is bool and (not usage or stream))
    try:
        messages, contract = prepare(p)
    except ContractError as e:
        raise Problem(400,str(e)) from None
    args = safe_data("chat", messages=messages, model=p.get("model", default),
                     maxTokens=p.get("max_completion_tokens", p.get("max_tokens", 512)),
                     temperature=p.get("temperature", .4),
                     **{target:p[field] for field,target in (("kv_bits","kvBits"),("context_window","contextWindow"),
                        ("overflow","overflow")) if field in p})
    if args.get("overflow")=="compact":
        need(not contract and all(m.get("role") in ("system","user","assistant")
             and not m.get("tool_calls") for m in p["messages"]),"工具与结构化请求须由调用方整理上下文。")
    if contract:
        args["contract"] = contract
    if "precision" in p:
        need(p["precision"] in ("source","desktop"),"precision 需为 source 或 desktop。")
        args["precision"]=p["precision"]
    return args, stream, usage


def voices_filter(query):
    if not query:
        return ""
    match = re.fullmatch(rb"model=([a-z0-9-]{1,72})",query)
    need(match, "请只传一个语音模型 ID。")
    return match[1].decode()


def speech_request(raw, default=SYSTEM, voices=None, installed=()):
    p = object_from(raw, {"model", "input", "voice", "speed", "response_format", "instructions",
                          "stream", "lightweight"})
    voice = p.get("voice","auto")
    need(isinstance(voice,str) and not voice.startswith("apple:"), "系统新音色请先在桌面保存并授权。")
    record = None
    if voice.startswith("preset_"):
        record = voices.resolve(voice,installed) if voices else None
        need(record is not None,"找不到音色。",404)
        need(record is not False,"该音色或模型未就绪。",409)
        need("model" not in p or p["model"]==record["model"],"模型与音色预设不匹配。")
        need(not {"speed","instructions","lightweight"} & p.keys(),"使用音色 ID 时不能覆盖音色参数。")
    model = record["model"] if record else p.get("model",default)
    need(model in (SYSTEM, VOX, FISH, *SPEAKERS), "该模型不支持语音合成。", 404)
    stream = p.get("stream", p.get("response_format") == "pcm")
    need(type(stream) is bool, "stream 须为布尔值。")
    fmt = p.get("response_format", "pcm" if stream else "wav")
    need(fmt in ("wav", "pcm"), "语音格式仅支持 wav 或 pcm。")
    need(stream == (fmt == "pcm"), "流式输出请用 pcm，完整文件请用 wav。")
    if record:
        return safe_data("tts",text=p.get("input"), stream=stream, **record)
    speed = p.get("speed", 1)
    need(type(speed) in (float, int) and .55 <= speed <= 1.63 and math.isfinite(speed),
         "speed 范围为 0.55 至 1.63。")
    need(model != QWEN_TTS or speed == 1, "此版本的 Qwen3-TTS 使用默认语速。")
    need(model != VOX or speed == 1, "VoxCPM2 请通过声音描述调整语速。")
    return safe_data("tts", model=model, text=p.get("input"), voice=p.get("voice", "auto"),
                     instructions=p.get("instructions", ""), rate=round(190*speed), stream=stream,
                     lightweight=p.get("lightweight", False))


def audio_ext(data):
    if data[:4] in (b"RIFF", b"RF64") and data[8:12] == b"WAVE":
        return ".wav"
    if data[:4] == b"FORM" and data[8:12] in (b"AIFF", b"AIFC"):
        return ".aiff"
    if data[4:8] == b"ftyp":
        return ".m4a"
    if data.startswith(b"ID3") or (len(data) > 2 and data[0] == 255 and data[1] & 224 == 224):
        return ".mp3"
    raise Problem(415, "请上传 WAV、AIFF、MP3 或 M4A 音频。")


def multipart(content_type, raw, allowed):
    meta = Message()
    meta["content-type"] = content_type
    boundary = meta.get_boundary() or ""
    need(meta.get_content_type() == "multipart/form-data"
         and re.fullmatch(r"[a-zA-Z0-9'()+_,./:=?-]{1,70}", boundary), "需要 multipart/form-data。")
    parts = raw.split(b"--" + boundary.encode("ascii"), len(allowed)+3)
    need(3 <= len(parts) <= len(allowed)+2 and not parts[0] and parts[-1] in (b"--", b"--\r\n"))
    fields = {}
    for part in parts[1:-1]:
        need(part.startswith(b"\r\n") and part.endswith(b"\r\n"))
        header, sep, data = part[2:-2].partition(b"\r\n\r\n")
        need(sep and len(header) <= 4096)
        info = message_from_bytes(header)
        name = info.get_param("name", header="content-disposition")
        need(info.get_content_disposition() == "form-data" and not info.defects and
             name in allowed and name not in fields)
        if name == "file":
            need(data, "上传文件为空。")
            fields[name] = data
        else:
            need(len(data) < 100 and data.isascii())
            fields[name] = data.decode("ascii")
    need("file" in fields, "缺少 file 字段。")
    return fields


def audio_request(content_type, raw, default=WHISPER):
    fields = multipart(content_type, raw, {"model", "file", "language", "response_format"})
    need(fields.get("response_format", "json") == "json", "仅支持 JSON 转写结果。")
    return (fields["file"], audio_ext(fields["file"]), fields.get("language", "auto"),
            fields.get("model", default))


def generation_request(raw, default, available):
    args = object_from(raw, {"model", "prompt", "profile", "seed", "adaptive"})
    args.setdefault("model", default)
    need(args["model"] in available, "视频生成模型尚未就绪。", 404)
    return safe_data("generate", **args)


def video_request(content_type, raw, defaults=DEFAULTS):
    fields = multipart(content_type, raw, {"model", "file", "step", "audio", "audio_model"})
    video = fields["file"]
    need(video[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free"), "请上传 MP4 或 MOV 视频。", 415)
    step = fields.get("step", "5")
    audio = fields.get("audio", "true")
    need(step in ("1","2","5","10","30") and audio in ("true","false"), "视频分析参数无效。")
    return video, dict(model=fields.get("model", defaults["video"]), step=int(step),
                       audio=audio == "true", audioModel=fields.get("audio_model", defaults["videoAsr"]))
