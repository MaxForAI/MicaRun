"""Private application job shelves on the existing validated API journal format."""
import base64
import hashlib
import os
from pathlib import Path
import re
import stat

from .api_inputs import AUDIO_LIMIT, Problem
from .api_jobs import ApiJobs
from .kit_audio import CHUNK, speech_params
from .kit_config import RequestError
from .planner import validate
from .routing import SYSTEM, SYSTEM_MODELS, WHISPER

OPS = {"openJobs", "enqueue", "jobs", "job", "closeJob"}
KINDS = {"chat", "tts", "asr", "video", "generate"}


def movie_payload(path):
    """Copy a bounded, regular local movie. Only the host can supply a path."""
    suffix = Path(path).suffix.lower()
    if suffix not in (".mov", ".mp4", ".m4v"):
        raise RequestError("invalidRequest", "请选择 MOV、MP4 或 M4V 文件。")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or not 8 <= before.st_size <= AUDIO_LIMIT:
            raise RequestError("invalidRequest", "开发包持久作业支持最大 25 MiB 的本机短视频。")
        data = source.read(before.st_size + 1)
        if (len(data) != before.st_size or os.fstat(source.fileno()).st_mtime_ns != before.st_mtime_ns
                or data[4:8] not in (b"ftyp", b"wide", b"moov", b"mdat", b"free")):
            raise RequestError("integrity", "视频容器无效或文件已变更。")
    # Match HTTP and the restart validator's canonical private input name.
    return data, ".mp4"


def open_jobs(session, secret):
    if "jobs" not in session.scopes or not session.hub or not session.hub.data:
        raise RequestError("forbidden", "该连接未授权持久作业。")
    owner = "manage" in session.scopes
    if owner:
        if secret is not None:
            raise RequestError("invalidRequest", "启动方使用自己的资料区。")
        secret = "owner"
    elif not isinstance(secret, str) or not re.fullmatch("[0-9a-f]{64}", secret):
        raise RequestError("forbidden", "受邀应用需提供自己的作业凭据。")
    identity = hashlib.sha256((session.label + ":" + secret).encode()).hexdigest()
    hub = session.hub
    data = hub.data / ("jobs-" + identity)
    if data.is_symlink():
        raise RequestError("unavailable", "作业资料目录不可用。")
    if session.shelf:
        if session.shelf.root.parent != data:
            raise RequestError("forbidden", "每次连接只能使用一个作业区。")
        return
    previous = hub.workspaces.get(identity)
    if previous and any(item.job for item in previous.jobs.values()):
        raise RequestError("busy", "上次任务正在保存，请稍后重试。")
    # A session with an idle shelf can still enqueue work later. The hub keeps
    # weak references to those shelves and the task sink retains draining ones.
    data.mkdir(mode=0o700, exist_ok=True)
    shelf = ApiJobs(session.control, data, lambda _:None, client=session.label, voice_ids=session.voice_ids)
    hub.workspaces[identity] = session.shelf = shelf


def close_reader(session):
    if session.job_reader:
        session.job_reader[1].close()
        session.job_reader = None


def park(session):
    close_reader(session)
    if session.shelf:
        for item in list(session.shelf.jobs.values()):
            if item.job and not item.cancelling:
                session.shelf.pause(item.key)


def enqueue(session, msg):
    kind = msg.get("kind")
    raw = msg.get("args")
    if (not isinstance(kind, str) or kind not in KINDS or kind not in session.scopes or type(raw) is not dict
            or kind in ("video", "generate") and "manage" not in session.scopes):
        raise RequestError("forbidden", "该连接未获此类任务的权限。")
    if msg.get("approved") is not True:
        raise RequestError("forbidden", "请确认允许保存作业输入、进度与结果。")
    payload = preset = None
    if kind == "asr":
        audio = session.upload
        if not audio or audio.key != raw.get("upload") or "path" in raw:
            raise RequestError("invalidRequest", "持久转写仅接受当前连接上传的 PCM。")
        audio.commit()
        try:
            args = validate("asr", dict(model=raw.get("model", WHISPER), path=str(audio.path),
                                         language=raw.get("language","auto")))
            args["precision"] = raw.get("precision", "auto")
            payload = (audio.path.read_bytes(), ".wav")
        finally:
            session._discard_audio()
    elif kind == "video":
        args = validate("video", raw)
        if args["audio"] and ("asr" not in session.scopes or
                args["audioModel"] not in session.control.installed or
                session.control.engines.models[args["audioModel"]]["kind"] != "asr"):
            raise RequestError("unavailable", "请先安装字幕所需的转写模型。")
        payload = movie_payload(args["path"])
    elif kind == "generate":
        args = validate("generate", raw)
    elif kind == "tts":
        args = validate("tts", dict(speech_params(session, raw), stream=False))
        if raw.get("voice", "").startswith("preset_"):
            preset = raw["voice"]
    else:
        args = validate("chat", raw)
        if args["model"]=="apple-foundation":
            raise RequestError("unsupported","系统模型只支持实时请求。")
        args["precision"] = raw.get("precision", "auto")
    if (kind in ("chat","asr") and args["precision"] not in ("auto","saved","source")
            and (type(args["precision"]) is not int or args["precision"] <= 0)):
        raise RequestError("invalidRequest", "请指定有效的精度。")
    if (args["model"] != "auto" and args["model"] not in session.control.installed
            and SYSTEM_MODELS.get(args["model"], (None,))[0] != kind):
        raise RequestError("unavailable", "请先安装此模型。")
    return session.shelf.submit(kind, args, payload, preset)


def target_job(session, msg, *, deleting=False):
    if not session.shelf:
        raise RequestError("forbidden", "请先打开本应用的作业区。")
    target=msg.get("target")
    if not isinstance(target,str) or not re.fullmatch("job_[0-9a-f]{32}",target):
        raise RequestError("invalidRequest", "作业 ID 无效。")
    item=session.shelf.find(target[4:])
    if item.meta["kind"] not in session.scopes and not (
            item.meta["kind"]=="unknown" and "manage" in session.scopes and deleting):
        raise RequestError("forbidden", "未授权访问这类作业。")
    return item


def operate(session, op, msg):
    if op == "openJobs":
        open_jobs(session, msg.get("key"))
        return {}
    shelf = session.shelf
    if not shelf:
        raise RequestError("forbidden", "请先打开本应用的作业区。")
    if op == "enqueue":
        return dict(job=enqueue(session,msg))
    if op == "jobs":
        return dict(jobs=[v for v in shelf.listing() if v["kind"] in session.scopes or
                          (v["kind"] == "unknown" and "manage" in session.scopes)])
    if op == "closeJob":
        close_reader(session)
        return {}
    if op == "job":
        action = msg.get("action")
        item = target_job(session,msg,deleting=action=="delete")
        key = item.key
        if action == "pause":
            return dict(job=shelf.pause(key))
        if (action == "resume" and item.meta["kind"] == "tts" and item.meta["model"] != SYSTEM
                and "neuralVoice" not in session.hub.components):
            raise RequestError("unsupported", "当前组件不含神经语音模型。")
        if action == "delete":
            if session.job_reader and session.job_reader[0] == key:
                close_reader(session)
            shelf.action(key,action)
            return dict(result="deleted")
        return dict(job=shelf.action(key,action))


def read_job(session, request, msg, active):
    offset = msg.get("offset")
    if type(offset) is not int or offset < 0:
        raise RequestError("invalidRequest", "请按顺序获取结果。")
    source = None
    try:
        with session.control.condition:
            if not active():
                return False
            item = target_job(session,msg)
            if offset == 0:
                close_reader(session)
        if offset == 0:
            source, size, _ = item.shelf.output(item.key)
        with session.control.condition:
            if not active():
                return False
            if source is not None:
                session.job_reader = (item.key,source,size)
                source = None
            result = read_chunk(session,item.key,offset)
            session.send(dict(event="done",id=request,**result))
            return True
    except Problem as exc:
        raise RequestError("unavailable" if exc.code==404 else "integrity",str(exc)) from exc
    finally:
        if source is not None:
            source.close()


def read_chunk(session, key, offset):
    current = session.job_reader
    if not current or key != current[0] or offset != current[1].tell():
        raise RequestError("invalidRequest", "请按顺序获取结果。")
    data = current[1].read(min(CHUNK, current[2]-offset))
    if not data:
        close_reader(session)
        raise RequestError("integrity", "作业数据不完整。")
    if offset+len(data) == current[2]:
        close_reader(session)
    return dict(chunk=base64.b64encode(data).decode(), offset=offset, total=current[2])


def handle(session, key, op, msg):
    try:
        result = operate(session, op, msg)
    except Problem as exc:
        code = {404:"unavailable", 429:"busy", 507:"insufficientSpace"}.get(exc.code,"invalidRequest")
        raise RequestError(code, str(exc)) from exc
    session.send(dict(event="done", id=key, **result))
