"""Local neural speech. The process owns MLX. The controller owns verified PCM chunks."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import wave

from .catalog import Cancelled, valid
from .engines import messages, IntegrityError, RunError, TaskInterrupt, pcm_duration, stop_child
from .routing import FISH, VOX


def split_text(text):
    """Keep punctuation and short style cues together. Bound a single codec decode."""
    text = text.strip()
    parts = []
    while text:
        limit = 120 if re.search(r"[\u3000-\u9fff]", text[:220]) else 220
        end = len(text)
        if end > limit:
            window = text[:limit]
            for pattern in (r"[。？！!?\n]+|[.](?=\s)", r"[,，;；、\s]+"):
                breaks = [m.end() for m in re.finditer(pattern, window) if m.end() >= limit//3]
                if breaks:
                    end = breaks[-1]
                    break
            else:
                end = limit
            tag = window.rfind("[", 0, end)
            if tag > 0 and "]" not in window[tag:end] and "]" in text[end:end+50]:
                end = tag
        parts.append(text[:end].strip())
        text = text[end:].lstrip()
    return parts


def render(engines, task, emit, folder, checkpoint, parts):
    command = [str(engines.chat.python), "-I", "-B", "-u", str(engines.root/"speech.py"),
               str(os.getpid())]
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                            stderr=None if os.getenv("MICA_DIAGNOSTICS") == "1" else subprocess.DEVNULL)
    with engines._lock:
        engines._children["tts"] = proc
    try:
        engines.changed()
        # No user text in command arguments or diagnostic logs.
        request = dict(model=task.args["model"], rate=task.args["rate"], parts=parts,
                       instructions=task.args["instructions"], folder=str(folder),
                       checkpoint=str(checkpoint), cursor=task.cursor)
        proc.stdin.write((json.dumps(request, ensure_ascii=False)+"\n").encode())
        proc.stdin.close()
        for event in messages(proc, task):
            name = event["event"]
            if name == "reading" and event["index"] == task.cursor:
                emit("stage", label=f"合成语音 · 第 {task.cursor+1} / {len(parts)} 段",
                     current=task.cursor, total=len(parts))
            elif name == "saved" and event["index"] == task.cursor and task.cursor < len(parts):
                part = checkpoint / f"{task.cursor}.pcm"
                if not part.is_file() or part.is_symlink() or part.stat().st_size != event["samples"]*2:
                    raise RunError("语音片段不完整，请重试。")
                task.cursor += 1
                task.pieces.append((event["rate"], event["peak"]))
            else:
                raise RunError("本地语音模型未能合成，请检查模型文件、内存或缩短文稿。")
        if proc.wait(timeout=5) or task.cursor != len(parts):
            raise RunError("合成引擎提前退出，请检查本机可用内存。")
    finally:
        stop_child(proc)
        with engines._lock:
            engines._children.pop("tts", None)
        engines.changed()


def synthesize(engines, task, emit, work):
    key = task.args["model"]
    if key not in (VOX, FISH):
        raise RunError("没有可用的本地语音引擎。")
    row, folder = engines.weights(key, task.bits)
    parts = split_text(task.args["text"])
    if task.checkpoint is None:
        task.checkpoint = tempfile.TemporaryDirectory(prefix="voice-", dir=engines.temp)
        task.work_started = time.monotonic()
    checkpoint = Path(task.checkpoint.name)
    interrupt = TaskInterrupt(task)
    if task.cursor < len(parts):
        emit("stage", label="校验 " + row["title"])
        if not valid(row, folder, cancel=interrupt):
            raise IntegrityError(key)
        if interrupt.is_set():
            raise Cancelled
        if shutil.disk_usage(work).free < 384*1024**2:
            raise RunError("语音临时文件空间不足。")
        emit("stage", label="加载 " + row["title"])
        render(engines, task, emit, folder, checkpoint, parts)
    rate = task.pieces[0][0]
    if rate not in (24000, 44100, 48000) or any(r != rate for r, _ in task.pieces):
        raise RunError("合成采样率异常。")
    wav = work / "speech.wav"
    with wave.open(str(wav), "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", ""))
        for index in range(len(parts)):
            if interrupt.is_set():
                raise Cancelled
            if index:
                writer.writeframesraw(b"\0\0" * (rate//8))
            with (checkpoint / f"{index}.pcm").open("rb") as f:
                while chunk := f.read(1024**2):
                    writer.writeframesraw(chunk)
    duration = pcm_duration(wav)
    output = engines.temp / (task.id + ".wav")
    wav.replace(output)
    return dict(path=str(output), model=key, bits=row["bits"], voice=row["title"],
                duration=duration, sampleRate=rate, segmentsCount=len(parts), resumed=task.resumed,
                peak=max(n for _,n in task.pieces), elapsedMs=round((time.monotonic()-task.work_started)*1000))
