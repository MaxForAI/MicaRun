"""Strict, small OpenAI-style request subset. No paths, URLs, code or plugins."""
from email import message_from_bytes
from email.message import Message
import json
import math
import re

from .engines import RunError
from .planner import validate

JSON_LIMIT = 512 * 1024
AUDIO_LIMIT = 25 * 1024 * 1024
MODELS = b"/v1/models"
CHAT = b"/v1/chat/completions"
SPEECH = b"/v1/audio/speech"
ASR = b"/v1/audio/transcriptions"


class Problem(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def need(ok, message="参数无效。", code=400):
    if not ok:
        raise Problem(code, message)


def object_from(raw, allowed):
    try:
        data = json.loads(raw.decode("utf-8"))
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


def chat_request(raw):
    p = object_from(raw, {"model", "messages", "stream", "temperature", "max_tokens",
                          "max_completion_tokens", "stream_options", "n"})
    need("max_tokens" not in p or "max_completion_tokens" not in p, "请只指定一个输出上限。")
    need(type(p.get("n", 1)) is int and p.get("n", 1) == 1, "一次只能生成一个回答。")
    stream = p.get("stream", False)
    options = p.get("stream_options") or {}
    need(type(stream) is bool and isinstance(options, dict) and options.keys() <= {"include_usage"})
    usage = options.get("include_usage", False)
    need(type(usage) is bool and (not usage or stream))
    messages = p.get("messages")
    need(isinstance(messages, list) and all(isinstance(m, dict) and m.keys() <= {"role","content","name"}
                                           for m in messages), "仅支持纯文本对话。")
    args = safe_data("chat", messages=messages, model=p.get("model", "auto"),
                     maxTokens=p.get("max_completion_tokens", p.get("max_tokens", 512)),
                     temperature=p.get("temperature", .4))
    return args, stream, usage


def speech_request(raw):
    p = object_from(raw, {"model", "input", "voice", "speed", "response_format"})
    need(p.get("model", "macos-speech") == "macos-speech", "请使用 macos-speech 模型。", 404)
    need(p.get("response_format", "wav") == "wav", "仅支持 WAV。")
    speed = p.get("speed", 1)
    need(type(speed) in (float, int) and .55 <= speed <= 1.63 and math.isfinite(speed),
         "speed 范围为 0.55 至 1.63。")
    return safe_data("tts", text=p.get("input"), voice=p.get("voice", "auto"), rate=round(190*speed))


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


def audio_request(content_type, raw):
    meta = Message()
    meta["content-type"] = content_type
    boundary = meta.get_boundary() or ""
    need(meta.get_content_type() == "multipart/form-data"
         and re.fullmatch(r"[a-zA-Z0-9'()+_,./:=?-]{1,70}", boundary), "需要 multipart/form-data。")
    parts = raw.split(b"--" + boundary.encode("ascii"), 7)
    need(3 <= len(parts) <= 6 and not parts[0] and parts[-1] in (b"--", b"--\r\n"))
    fields = {}
    for part in parts[1:-1]:
        need(part.startswith(b"\r\n") and part.endswith(b"\r\n"))
        header, sep, data = part[2:-2].partition(b"\r\n\r\n")
        need(sep and len(header) <= 4096)
        info = message_from_bytes(header)
        name = info.get_param("name", header="content-disposition")
        need(info.get_content_disposition() == "form-data" and not info.defects and
             name in ("model", "file", "language", "response_format") and name not in fields)
        if name == "file":
            need(data, "空音频文件。")
            fields[name] = data
        else:
            need(len(data) < 100 and data.isascii())
            fields[name] = data.decode("ascii")
    need(fields.get("model", "whisper-base") == "whisper-base", "请使用 whisper-base。", 404)
    need(fields.get("response_format", "json") == "json", "仅支持 JSON 转写结果。")
    need("file" in fields, "缺少 file 字段。")
    return fields["file"], audio_ext(fields["file"]), fields.get("language", "auto")
