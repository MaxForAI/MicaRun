"""Stream one bounded native video process. A frame is acknowledged only after delivery."""
import json
import os
from pathlib import Path
import select
import subprocess
import time

from .engines import RunError, Yielded, remaining, stop_child


def identify(path):
    if path.suffix.lower() not in (".mov", ".mp4", ".m4v") or not path.is_file():
        raise RunError("请选择本机的 MOV、MP4 或 M4V 文件。")
    info = path.stat()
    if info.st_size > 4 * 1024**3:
        raise RunError("单次视频分析支持最大 4 GiB 文件。")
    with path.open("rb") as source:
        if source.read(8)[4:] not in (b"ftyp",b"wide",b"moov",b"mdat",b"free"):
            raise RunError("视频容器无效。请使用 MP4、MOV 或 M4V 文件。")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def messages(proc, task):
    deadline = time.monotonic()+1800
    buffer = b""
    while True:
        remaining(task.cancel,deadline)
        if task.yield_requested.is_set():
            raise Yielded
        if b"\n" not in buffer:
            if not select.select([proc.stdout], [], [], .06)[0]:
                continue
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                if buffer:
                    raise RunError("视频引擎输出不完整。")
                return
            buffer += chunk
            if len(buffer) > 512*1024:
                raise RunError("单帧数据过大。")
            continue
        line, buffer = buffer.split(b"\n",1)
        yield json.loads(line)


def run_video(engines, task, emit, work):
    path = Path(task.args["path"])
    current = identify(path)
    if task.fingerprint and current != task.fingerprint:
        raise RunError("原视频已发生变化，请重新选择文件。")
    task.fingerprint = current
    audio = work/"audio.m4a"
    cmd = [str(engines.video),str(path),str(task.args["step"]),str(task.cursor),
           str(audio) if task.args["audio"] else "-", str(os.getpid())]
    emit("stage", label="正在读取视频" if not task.resumed else f"从第 {task.cursor+1} 帧继续")
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, bufsize=0)
    with engines._lock:
        engines._children["video"] = proc
    result, total = None, 0
    try:
        engines.changed()
        for event in messages(proc,task):
            kind = event.pop("event")
            if kind == "error":
                raise RunError(event["message"])
            if kind == "videoInfo":
                total = event["total"]
                if not task.cursor <= total <= 120 or not 0 < event["duration"] <= 1800:
                    raise RunError("视频时间信息无效。")
                emit(kind, **event)
                emit("stage", label="本地画面识别")
            elif kind == "frame":
                if event["index"] != task.cursor or event["total"] != total or task.cursor >= total:
                    raise RunError("视频进度不连续，任务已停止。")
                emit(kind, **event)
                task.cursor += 1
                emit("stage",label=f"识别画面 {task.cursor} / {total}")
            elif kind == "extract":
                emit("stage",label="提取本地音轨")
            elif kind == "complete" and task.cursor == total and total:
                result = event
            else:
                raise RunError("视频任务返回了意外结果。")
        if proc.wait(timeout=3) != 0 or result is None:
            raise RunError("视频引擎提前退出，请检查视频或可用内存。")
        if identify(path) != current:
            raise RunError("分析期间原视频已改变，请重新开始。")
        if result["audio"] == "ready":
            output = engines.temp/(task.id+".m4a")
            audio.replace(output)
            result["path"] = str(output)
        result["resumed"] = task.resumed
        return result
    finally:
        stop_child(proc)
        with engines._lock:
            engines._children.pop("video",None)
        engines.changed()
