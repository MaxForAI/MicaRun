"""Private child processes only. The scheduling controller never imports MLX."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import time
import wave

from .catalog import Cancelled, valid
from .language import has_han

DEVNULL = subprocess.DEVNULL


class RunError(Exception):
    pass


class Yielded(Exception):
    """The background engine exited after saving its last acknowledged frame."""


class IntegrityError(RunError):
    def __init__(self, model):
        super().__init__("校验未通过。请在模型库修复该版本，内置模型请重新安装应用。")
        self.model = model


def stop_child(p):
    """Reap before reporting a stop. Never kill by name or reuse a numeric pid."""
    if p is None:
        return
    try:
        if p.poll() is None:
            p.terminate()
        p.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait(timeout=4)
    finally:
        for stream in (p.stdin, p.stdout, p.stderr):
            if stream is not None:
                stream.close()


def remaining(cancel, deadline):
    if cancel.is_set():
        raise Cancelled
    if time.monotonic() > deadline:
        raise RunError("本地任务超时，请缩短输入后重试。")


def pcm_duration(audio):
    try:
        with wave.open(str(audio), "rb") as w:
            rate, frames = w.getframerate(), w.getnframes()
            if not rate or frames < rate * .03 or not w.readframes(1):
                raise RunError("没有可处理的音频。请检查文件或系统语音。")
            return round(frames / rate, 3)
    except (EOFError, wave.Error, OSError) as e:
        raise RunError("无法读取音频，请换用 WAV、M4A 或 MP3。") from e


class Chat:
    def __init__(self, python, worker, changed):
        self.python = python
        self.worker = worker
        self.p = None
        self.model = ""
        self.active_bytes = 0
        self.buffer = b""
        self.last = 0
        self.changed = changed

    @property
    def pid(self):
        proc = self.p
        return proc.pid if proc and proc.poll() is None else None

    def unload(self):
        was_running = self.p is not None
        stop_child(self.p)
        self.model = ""
        self.active_bytes = 0
        self.p = None
        self.buffer = b""
        if was_running:
            self.changed()

    def _read(self, cancel, deadline):
        while b"\n" not in self.buffer:
            remaining(cancel, deadline)
            if not select.select([self.p.stdout], [], [], .12)[0]:
                continue
            data = os.read(self.p.stdout.fileno(), 65536)
            if not data or len(self.buffer) > 512 * 1024:
                raise RunError("文本引擎提前退出。请检查模型文件、内存和 Metal 支持。")
            self.buffer += data
        line, self.buffer = self.buffer.split(b"\n", 1)
        result = json.loads(line)
        if result["event"] in ("fatal", "error"):
            raise RunError(result["message"])
        return result

    def run(self, model, path, task, emit):
        cold = self.pid is None or self.model != model["id"]
        started = time.monotonic()
        if cold:
            self.unload()
            emit("stage", label="校验并加载模型")
            if not valid(model, path, cancel=task.cancel):
                raise IntegrityError(model["id"])
            remaining(task.cancel, started + 90)
            self.p = subprocess.Popen(
                [str(self.python), "-I", "-B", "-u", str(self.worker), str(path),
                 str(model["context"]), str(os.getpid())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                stderr=None if os.getenv("MICA_DIAGNOSTICS") == "1" else DEVNULL,
            )
            os.set_blocking(self.p.stdin.fileno(), False)
            self.changed()
            ready = self._read(task.cancel, started + 90)
            if ready["event"] != "ready":
                raise RunError("文本引擎未就绪。")
            self.model, self.active_bytes = model["id"], ready["activeBytes"]
        emit("stage", label="生成中", model=self.model)
        request = {k: task.args[k] for k in ("messages", "maxTokens", "temperature")}
        packet = memoryview((json.dumps(request, ensure_ascii=False) + "\n").encode())
        while packet:
            remaining(task.cancel, started + 95)
            if not select.select([], [self.p.stdin], [], .12)[1]:
                continue
            try:
                packet = packet[os.write(self.p.stdin.fileno(), packet):]
            except BlockingIOError:
                continue
        chunks = []
        first = None
        while True:
            event = self._read(task.cancel, started + 300)
            if event["event"] == "delta":
                first = first or time.monotonic()
                chunks.append(event["text"])
                emit("delta", text=event["text"])
            elif event["event"] == "done":
                self.last = time.monotonic()
                self.active_bytes = event["activeBytes"]
                event.pop("event")
                return dict(event, text="".join(chunks), model=self.model, cold=cold,
                            elapsedMs=round((self.last-started)*1000),
                            visibleMs=round((first-started)*1000) if first else None)
            else:
                raise RunError("模型返回未知事件。")


class Engines:
    def __init__(self, root, temp, models, paths, *, python=sys.executable):
        self.temp, self.models, self.paths = temp, models, paths
        self.changed = lambda: None
        self.chat = Chat(python, root / "worker.py", lambda: self.changed())
        self.whisper = root / "bin" / "whisper-cli"
        self.video = root / "bin" / "video-worker"
        self._children = {}
        self._lock = threading.Lock()

    def pids(self):
        pid = self.chat.pid
        with self._lock:
            pids = {k: p.pid for k, p in self._children.items() if p.poll() is None}
        if pid:
            pids["chat"] = pid
        return pids

    def _call(self, task, cmd, timeout, error):
        deadline = time.monotonic() + timeout
        remaining(task.cancel, deadline)
        p = subprocess.Popen(cmd, stdin=DEVNULL, stdout=subprocess.PIPE, stderr=DEVNULL)
        with self._lock:
            self._children[task.kind] = p
        try:
            self.changed()
            while True:
                remaining(task.cancel, deadline)
                try:
                    output, _ = p.communicate(timeout=.12)
                    if p.returncode:
                        raise RunError(error)
                    return output.decode("utf-8", "replace").strip()
                except subprocess.TimeoutExpired:
                    continue
        finally:
            stop_child(p)
            with self._lock:
                self._children.pop(task.kind, None)
            self.changed()

    def _convert(self, task, src, dst, rate):
        self._call(task, ["/usr/bin/afconvert", "-f", "WAVE", "-d", f"LEI16@{rate}",
                          "-c", "1", str(src), str(dst)], 60, "无法转换音频，请检查文件格式。")
        return pcm_duration(dst)

    def _asr(self, task, emit, work):
        src = Path(task.args["path"])
        if not src.is_absolute() or not src.is_file() or src.stat().st_size > 250 * 1024**2:
            raise RunError("找不到音频或文件超过 250 MiB。")
        emit("stage", label="读取音频")
        wav = work / "mono.wav"
        duration = self._convert(task, src, wav, 16000)
        if duration > 1800:
            raise RunError("单次最多转写 30 分钟，请分段处理。")
        if not valid(self.models["whisper-base"], self.paths["whisper-base"], cancel=task.cancel):
            raise IntegrityError("whisper-base")
        emit("stage", label="离线转写中")
        model = self.paths["whisper-base"] / "ggml-base.bin"
        self._call(task, [str(self.whisper), "-m", str(model), "-l", task.args["language"],
                          "-t", "4", "-ng", "-np", "-oj", "-of", str(work/"captions"), "-f", str(wav)],
                   max(60, duration*2), "语音转写失败，请检查本地模型和文件。")
        from .subtitles import read_segments
        segments = read_segments(work/"captions.json", duration, task.args["simplified"])
        text = "\n".join(segment["text"] for segment in segments)
        if not text:
            raise RunError("未识别到语音，请换一段更清晰的音频。")
        return {"text": text, "segments": segments, "duration": duration, "model": "whisper-base"}

    def _tts(self, task, emit, work):
        emit("stage", label="合成语音")
        text = task.args["text"]
        voice = task.args["voice"]
        if voice == "auto":
            voice = "Tingting" if has_han(text) else "Samantha"
        source, aiff = work / "input.txt", work / "sound.aiff"
        source.write_text(text.replace("[[", "［［"), encoding="utf-8")
        self._call(task, ["/usr/bin/say", "-v", voice, "-r", str(task.args["rate"]),
                          "-f", str(source), "-o", str(aiff)], 100,
                   "系统语音不可用，请在 macOS 辅助功能中检查对应的本地声音。")
        wav = work / "speech.wav"
        duration = self._convert(task, aiff, wav, 24000)
        output = self.temp / (task.id + ".wav")
        wav.replace(output)
        return {"path": str(output), "duration": duration, "voice": voice}

    def run(self, task, emit):
        if task.kind == "chat":
            model = self.models[task.args["model"]]
            try:
                return self.chat.run(model, self.paths[model["id"]], task, emit)
            except Exception:
                self.chat.unload()
                raise
        with tempfile.TemporaryDirectory(dir=self.temp) as path:
            if task.kind == "video":
                from .video import run_video
                return run_video(self, task, emit, Path(path))
            if task.kind == "tts":
                return self._tts(task, emit, Path(path))
            if task.kind == "asr":
                return self._asr(task, emit, Path(path))
            raise RunError("不支持的任务。")
