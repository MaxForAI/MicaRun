"""Orchestrate verified local video stages, yielding at any point."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from .catalog import Cancelled, valid
from .engines import messages, Advance, IntegrityError, RunError, Yielded, stop_child, TaskInterrupt
from .motion_spec import FPS, PROFILES, label, stage


class Checkpoint:
    def __init__(self, temp):
        self.owner = tempfile.TemporaryDirectory(prefix="motion-", dir=temp)
        self.path = Path(self.owner.name)
        self.peaks = [0,0,0]
        self.hashes = {}
        self.times = [0,0,0,0]

    def cleanup(self):
        self.owner.cleanup()


def signature(model, folder):
    files = [folder, *(folder / item["name"] for item in model["files"])]
    try:
        if folder.parent.is_symlink() or any(f.is_symlink() for f in files):
            raise IntegrityError(model["id"])
        return tuple((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
                     for s in (f.stat() for f in files))
    except OSError as ex:
        raise IntegrityError(model["id"]) from ex


def verify(engines, task, emit):
    key = task.args["model"]
    model, folder = engines.models[key], engines.paths[key]
    current = signature(model, folder)
    if task.fingerprint and task.fingerprint != current:
        raise RunError("视频权重在运行期间发生了变化，请检查模型后重新开始。")
    if engines.motion_verified != current:
        emit("stage", label="校验本地视频模型")
        if not valid(model, folder, cancel=TaskInterrupt(task)) or signature(model, folder) != current:
            raise IntegrityError(model["id"])
        engines.motion_verified = current
    task.fingerprint = current


def packet(task, phase, data, emit):
    cp = task.checkpoint
    if data["event"] == "progress" and data["cursor"] == task.cursor:
        n, total = data["current"], data["total"]
        if not 0 < n <= total <= 81:
            raise RunError("视频进度无效。")
        emit("stage", label=label(task.cursor), cursor=task.cursor, current=n, total=total)
    elif data["event"] == "saved" and data["cursor"] == task.cursor+1 and stage(task.cursor) == phase:
        next_id = data["cursor"]
        file = cp.path / (f"state-{next_id}.safetensors" if next_id < 5 else "frames.rgb")
        if not file.is_file() or file.is_symlink() or not file.stat().st_size:
            raise RunError("无法读取视频进度。")
        if next_id < 5:
            cp.hashes[next_id] = data["digest"]
        cp.peaks[phase] = max(cp.peaks[phase], data["peak"])
        task.cursor = next_id
        emit("stage", label=label(task.cursor), cursor=task.cursor, saved=True, peak=data["peak"])
    else:
        raise RunError("未能完成视频模型计算，请检查可用内存和 Metal 支持。")


def calculate(engines, task, emit, phase):
    command = [str(engines.chat.python), "-I", "-B", "-u", str(engines.motion), str(os.getpid())]
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=None if os.getenv("MICA_DIAGNOSTICS") == "1" else subprocess.DEVNULL,
                            bufsize=0)
    with engines._lock:
        engines._children["generate"] = proc
    try:
        engines.changed()
        request = dict(args=task.args, folder=str(engines.paths[task.args["model"]]),
                       checkpoint=str(task.checkpoint.path), cursor=task.cursor)
        proc.stdin.write((json.dumps(request,ensure_ascii=False)+"\n").encode())
        selected = False
        for data in messages(proc, task):
            if data["event"] == "select" and phase == 1 and task.cursor == 3 and not selected:
                bits = emit("selectMotion")
                proc.stdin.write((json.dumps({"bits":bits})+"\n").encode())
                selected = True
            elif data["event"] == "precision" and selected and task.final_bits == 6:
                change = data["change"]
                task.transitions.append(change)
                emit("stage",label="最后一步 · 16 层前馈权重降至 6 位",cursor=3,precision=change)
            else:
                packet(task, phase, data, emit)
        if proc.wait(timeout=5) or stage(task.cursor) != phase+1:
            raise RunError("视频生成引擎提前结束，请检查内存和磁盘空间。")
    finally:
        stop_child(proc)
        with engines._lock:
            engines._children.pop("generate",None)
        engines.changed()


def run_motion(engines, task, emit):
    if task.checkpoint is None:
        task.checkpoint = Checkpoint(engines.temp)
        task.work_started = time.monotonic()
    cp = task.checkpoint
    folder = cp.path
    width, height, frames, _, _ = PROFILES[task.args["profile"]]
    phase = stage(task.cursor)
    if shutil.disk_usage(folder).free < 100*1024**2 + (width*height*frames*3 if phase < 3 else 0):
        raise RunError("视频临时目录的磁盘空间不足。")
    if phase < 3:
        verify(engines, task, emit)
    if task.cancel.is_set():
        raise Cancelled
    if task.yield_requested.is_set():
        raise Yielded
    emit("stage", label=label(task.cursor), cursor=task.cursor)
    start = time.monotonic()
    try:
        if phase < 3:
            calculate(engines, task, emit, phase)
            # Release this reservation and re-enter admission for the next phase.
            raise Advance
        clip, preview = folder/"clip.mp4", folder/"preview.jpg"
        for path in (clip,preview):
            path.unlink(missing_ok=True)
        engines._call(task, [str(engines.writer), str(folder), str(width), str(height),
                            str(frames), str(FPS), str(os.getpid())], 120, "视频编码失败。")
        if not clip.is_file() or not 0 < preview.stat().st_size < 512*1024:
            raise RunError("未能生成视频预览。")
        cover = base64.b64encode(preview.read_bytes()).decode("ascii")
        output = engines.temp / (task.id+".mp4")
        clip.replace(output)
    finally:
        cp.times[phase] += round((time.monotonic()-start)*1000)
    return dict(model=task.args["model"], path=str(output), preview=cover, width=width, height=height,
                frames=frames, fps=FPS, seed=task.args["seed"], resumed=task.resumed,
                duration=frames/FPS, elapsedMs=round((time.monotonic()-task.work_started)*1000),
                stageMs=cp.times, peaks=cp.peaks, latentDigest=cp.hashes[4],
                finalBits=task.final_bits, transitions=task.transitions)
