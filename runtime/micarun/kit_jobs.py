"""Private application job shelves on the existing validated API journal format."""
import base64
import hashlib
import re

from .api_inputs import Problem
from .api_jobs import ApiJobs
from .kit_audio import CHUNK
from .kit_config import RequestError
from .planner import validate
from .routing import SYSTEM, VOICES, WHISPER

OPS = {"openJobs", "enqueue", "jobs", "job", "readJob", "closeJob"}
KINDS = {"chat", "tts", "asr"}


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
    # Keep only shelves with work still draining. An old session never gains
    # authority over a new session that happens to reuse the same display name.
    hub.workspaces = {k:v for k,v in hub.workspaces.items() if any(i.job for i in v.jobs.values())}
    data.mkdir(mode=0o700, exist_ok=True)
    shelf = ApiJobs(session.control, data, lambda _:None, client=session.label)
    hub.workspaces[identity] = session.shelf = shelf


def close_reader(session):
    if session.job_reader:
        session.job_reader[1].close()
        session.job_reader = None


def park(session):
    close_reader(session)
    if session.shelf:
        for item in list(session.shelf.jobs.values()):
            if item.job:
                session.shelf.pause(item.key)


def enqueue(session, msg):
    kind = msg.get("kind")
    raw = msg.get("args")
    if kind not in KINDS or kind not in session.scopes or type(raw) is not dict:
        raise RequestError("forbidden", "该连接未获此类任务的权限。")
    if msg.get("approved") is not True:
        raise RequestError("forbidden", "请确认允许保存作业输入、进度与结果。")
    payload = None
    if kind == "asr":
        audio = session.upload
        if not audio or audio.key != raw.get("upload") or "path" in raw:
            raise RequestError("invalidRequest", "持久转写仅接受当前连接上传的 PCM。")
        audio.commit()
        try:
            args = validate("asr", dict(model=raw.get("model", WHISPER), path=str(audio.path),
                                         language=raw.get("language","auto")))
            payload = (audio.path.read_bytes(), ".wav")
        finally:
            session._discard_audio()
    elif kind == "tts":
        args = validate("tts", dict(raw, stream=False))
        if ("manage" not in session.scopes and
                (args["model"] != SYSTEM or args["voice"] not in VOICES)):
            raise RequestError("forbidden", "受邀应用只能使用标准系统声音。")
        if args["model"] != SYSTEM and "neuralVoice" not in session.hub.components:
            raise RequestError("unsupported", "当前组件不含神经语音模型。")
    else:
        args = validate("chat", raw)
        args["precision"] = raw.get("precision", "auto")
    if args["model"] not in ("auto", SYSTEM) and args["model"] not in session.control.installed:
        raise RequestError("unavailable", "请先安装此模型。")
    return session.shelf.submit(kind, args, payload)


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
    target = msg.get("target")
    if not isinstance(target,str) or not re.fullmatch("job_[0-9a-f]{32}", target):
        raise RequestError("invalidRequest", "作业 ID 无效。")
    key = target[4:]
    item = shelf.find(key)
    if item.meta["kind"] not in session.scopes and not (
            item.meta["kind"]=="unknown" and "manage" in session.scopes and msg.get("action")=="delete"):
        raise RequestError("forbidden", "未授权访问这类作业。")
    if op == "job":
        action = msg.get("action")
        if action == "pause":
            return dict(job=shelf.pause(key))
        if action == "delete":
            if session.job_reader and session.job_reader[0] == key:
                close_reader(session)
            shelf.action(key,action)
            return dict(result="deleted")
        return dict(job=shelf.action(key,action))

    offset = msg.get("offset")
    if type(offset) is not int or offset < 0:
        raise RequestError("invalidRequest", "请按顺序获取结果。")
    if offset == 0:
        close_reader(session)
        file, size, _ = shelf.output(key)
        session.job_reader = (key,file,size)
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
