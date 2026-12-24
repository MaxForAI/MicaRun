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
from .context import Meter
from .prefix_store import model_key
from .routing import SYSTEM

DEVNULL = subprocess.DEVNULL


class RunError(Exception):
    pass


class QueueFull(RunError):
    """Transient admission failure shared by the native and HTTP adapters."""
    code = "busy"


class InferenceTimeout(RunError):
    pass


class RequestRejected(RunError):
    """A complete terminal reply from a healthy, synchronized worker."""
    def __init__(self, frame):
        super().__init__(frame["message"])
        self.detail = {k: frame[k] for k in ("reason", "promptTokens", "context", "maxOutputTokens")
                       if k in frame}


class Yielded(Exception):
    """The worker has surrendered memory and can resume with its committed prefix."""


class HandedOff(Yielded):
    """The chat worker acknowledged a token boundary and is ready for reuse."""


class Advance(Exception):
    """A successful stage ended and the next needs a new reservation."""


class TaskInterrupt:
    """Allow long model verification to notice both cancellation and preemption."""
    def __init__(self, task):
        self.task = task

    def is_set(self):
        if self.task.cancel.is_set():
            return True
        if self.task.yield_requested.is_set():
            raise Yielded
        return False


class IntegrityError(RunError):
    def __init__(self, model):
        super().__init__("校验未通过。请在模型库修复该版本，内置模型请重新安装应用。")
        self.model = model


def signature(model, folder):
    """Identify every allowed file so verified local weights can be reused safely."""
    files = [folder, *(folder / item["name"] for item in model["files"])]
    try:
        if folder.parent.is_symlink() or any(f.is_symlink() for f in files):
            raise IntegrityError(model["id"])
        return tuple((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
                     for s in (f.stat() for f in files))
    except OSError as ex:
        raise IntegrityError(model["id"]) from ex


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
        raise InferenceTimeout("本地任务超时，请缩短输入后重试。")


def messages(proc, task, *, timeout=1800, first_timeout=None):
    deadline = time.monotonic() + (timeout if first_timeout is None else first_timeout)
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
                    raise RunError("本地引擎输出不完整。")
                return
            buffer += chunk
            if len(buffer) > 512*1024:
                raise RunError("本地引擎返回的数据包过大。")
            continue
        line, buffer = buffer.split(b"\n",1)
        item = json.loads(line)
        if first_timeout is not None:
            first_timeout = None
            deadline = time.monotonic() + timeout
        if task.kind == "tts" and item.get("event") == "saved":
            deadline = time.monotonic()+timeout
        yield item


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
    EXITED = "文本引擎提前退出。请检查模型文件、内存和 Metal 支持。"

    def __init__(self, python, worker, changed):
        self.python = python
        self.worker = worker
        self.p = None
        self.model = ""
        self.bits = self.charge = 0
        self.active_bytes = 0
        self.buffer = b""
        self.last = 0
        self.precision = None
        self.saved_key = ""
        self.device = ""
        self.changed = changed

    @property
    def pid(self):
        proc = self.p
        return proc.pid if proc and proc.poll() is None else None

    def unload(self):
        was_running = self.p is not None
        stop_child(self.p)
        self.saved_key = ""
        self.model = ""
        self.bits = self.charge = 0
        self.active_bytes = 0
        self.p = None
        self.precision = None
        self.buffer = b""
        if was_running:
            self.changed()

    def drop_checkpoint(self):
        # Called only when idle, so a small control packet can never interleave
        # with a larger prompt. A blocked pipe is not worth keeping warm.
        if self.saved_key and self.pid:
            try:
                packet = (json.dumps({"drop": self.saved_key}) + "\n").encode()
                if os.write(self.p.stdin.fileno(), packet) != len(packet):
                    self.unload()
            except OSError:
                self.unload()
        self.saved_key = ""

    def drop_prefix(self):
        if self.pid:
            packet = b'{"drop":"prefix"}\n'
            try:
                if os.write(self.p.stdin.fileno(), packet) != len(packet):
                    self.unload()
            except OSError:
                self.unload()

    def _write(self, packet):
        # The child can exit while the parent is still hashing a weight file,
        # or between select() and a command. Treat both as a dead decoder.
        try:
            written = os.write(self.p.stdin.fileno(), packet)
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise RunError(self.EXITED) from exc
        if not written:
            raise RunError(self.EXITED)
        return written

    def _read(self, task, deadline, *, streaming=False):
        while True:
            remaining(task.cancel, deadline)
            if task.yield_requested.is_set():
                # Only a compatible foreground request retains weights. For
                # pressure, pause and a stalled prefill, use the exit path.
                if (task.window.get("engine","mlx") not in ("mlx","llama.cpp") or not streaming or not task.interrupted or task.next_bits or
                        (self.handoff_at and time.monotonic()-self.handoff_at>
                         (.35 if task.stop_at_boundary else 1.2))):
                    raise Yielded
                if not self.handoff_at:
                    packet = (json.dumps({"id":task.id,"target":task.sent_target,"handoff":True,
                                          "allowance":task.cache_limit,"lowerKV":bool(task.kv_pending)})+"\n").encode()
                    if not select.select([], [self.p.stdin], [], 0)[1]:
                        raise Yielded
                    if self._write(packet)!=len(packet):
                        raise Yielded
                    self.handoff_at = time.monotonic()
            elif streaming and task.adaptive and task.sent_target != task.target:
                level = task.target
                packet = (json.dumps({"id": task.id, "target": level}) + "\n").encode()
                if select.select([], [self.p.stdin], [], 0)[1]:
                    if self._write(packet) != len(packet):
                        raise RunError("无法发送精度变更。")
                    task.sent_target = level
            if b"\n" in self.buffer:
                break
            if not select.select([self.p.stdout], [], [], .025 if streaming else .12)[0]:
                continue
            data = os.read(self.p.stdout.fileno(), 65536)
            if not data or len(self.buffer) > 512 * 1024:
                raise RunError(self.EXITED)
            self.buffer += data
        line, self.buffer = self.buffer.split(b"\n", 1)
        result = json.loads(line)
        if result["event"] in ("fatal", "error"):
            raise RunError(result["message"])
        return result

    def count_idle(self, task, messages):
        """Exclusive idle-lane lease. A timed-out packet must never reach the next caller."""
        deadline=time.monotonic()+2
        try:
            packet=memoryview((json.dumps(dict(countOnly=messages),ensure_ascii=False)+"\n").encode())
            while packet:
                remaining(task.cancel,deadline)
                if select.select([], [self.p.stdin], [], .05)[1]:
                    packet=packet[self._write(packet):]
            reply=self._read(task,deadline)
            if reply.get("event")!="counted":
                raise RunError(self.EXITED)
            return reply.get("tokens")
        except Exception:
            self.unload()
            raise

    def run(self, model, path, task, emit):
        self.handoff_at = 0
        cold = self.pid is None or self.model != model["id"] or self.bits != task.bits
        started = time.monotonic()
        task.work_started = task.work_started or started
        if task.maintenance and cold:
            raise Cancelled  # never load a model solely to calibrate
        verified = started
        if cold:
            self.unload()
            loading = (f"切换至 {task.bits} 位，正在校验并加载" if task.reloads else "校验并加载模型")
            emit("stage", label=loading)
            # Import the packaged MLX runtime concurrently with hashing. The
            # child waits for our private acknowledgement before touching any
            # weights, tokenizer or model configuration.
            if model.get("engine","mlx")!="mlx":
                from .native_chat import native_command
                command=native_command(self.worker.parent,model,path,"--serve")
            else:
                command=[str(self.python), "-I", "-B", "-u", str(self.worker), str(path),
                         str(model["context"]), str(os.getpid()), str(task.target),
                         "planes" if model.get("planes") else "text", "--await-verified"]
            self.p = subprocess.Popen(
                command,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                stderr=None if os.getenv("MICA_DIAGNOSTICS") == "1" else DEVNULL,
            )
            os.set_blocking(self.p.stdin.fileno(), False)
            self.changed()
            if not valid(model, path, cancel=TaskInterrupt(task)):
                if model.get("derived"):
                    raise RunError("本地量化副本校验失败。请切换到原始精度或移除后重新生成。")
                raise IntegrityError(model["id"])
            verified = time.monotonic()
            remaining(task.cancel, started + 90)
            if self._write(b"verified\n") != 9:
                raise RunError("文本引擎未就绪。")
            ready = self._read(task, started + 90)
            if ready["event"] != "ready":
                raise RunError("文本引擎未就绪。")
            self.model, self.active_bytes = model["id"], ready["activeBytes"]
            self.device = ready["device"]
            self.bits = task.bits
            if ready.get("initial"):
                self.precision = dict(ready["initial"],level=task.target)
        timing = dict(verifyMs=round((verified-started)*1000),
                      loadMs=round((time.monotonic()-verified)*1000) if cold else 0)
        if task.preparing:
            # Load and validate weights only. No dummy conversation, sampling, or timing record.
            self.last, self.charge = time.monotonic(), task.charge
            return dict(model=self.model, bits=self.bits, cold=cold, activeBytes=self.active_bytes,
                        elapsedMs=round((self.last-started)*1000), **timing)
        rebuilding = bool(task.prefix)
        emit("stage", label="正在恢复上下文" if rebuilding else "生成中", model=self.model, cold=cold, **timing)
        request = {k: task.args[k] for k in ("messages", "maxTokens", "temperature")}
        window=task.window
        backend=window.get("engine",model.get("engine","mlx"))
        request.update(context=window.get("context",model["context"]),kvBits=window.get("kvBits",16))
        if task.kv_change:
            request["kvBoundary"]=task.kv_change["kvChangeToken"]
        if task.batch:
            request["batch"] = task.batch
        if (task.prefix_config.get("budget") and not task.resumed and not task.maintenance
                and not task.probing and not task.args.get("embedding") and not task.target):
            stamp = model_key(model, task.bits)
            if stamp:
                request["cache"] = dict(task.prefix_config, model=stamp)
        vectors=[]
        if task.args.get("embedding"):
            request["embedding"]=True
        if task.args.get("contract"):
            from .chat_contract import guidance
            request["grammar"] = guidance(task.args["contract"])
        task.sent_target = task.target
        if self.saved_key == task.resume_key:
            self.saved_key = ""
        request.update(id=task.id, prefix=task.prefix, target=task.sent_target, adaptive=task.adaptive,
                       resumeKey=task.resume_key, interruptible=not task.maintenance,
                       calibration=task.calibration, maintenance=task.maintenance)
        def transmit():
            packet = memoryview((json.dumps(request, ensure_ascii=False) + "\n").encode())
            while packet:
                remaining(task.cancel, started + 95)
                if task.yield_requested.is_set() and not task.maintenance:
                    raise Yielded
                if not select.select([], [self.p.stdin], [], .12)[1]:
                    continue
                try:
                    packet = packet[self._write(packet):]
                except BlockingIOError:
                    continue
        transmit()
        from .history_compact import candidates
        summaries=candidates(task.args["messages"],request["context"],request["maxTokens"])
        compacted={}
        while True:
            event = self._read(task, started + 300, streaming=True)
            if (event["event"]=="rejected" and event.get("reason")=="context_length"
                    and task.args.get("overflow")=="compact" and not task.args.get("contract")
                    and not task.args.get("embedding") and not task.batch):
                summary=next(summaries,None)
                if summary:
                    request["messages"],turns=summary
                    compacted.setdefault("originalPromptTokens",event["promptTokens"])
                    compacted.update(compacted=True,compactedTurns=turns)
                    emit("stage",label=f"已摘录较早的 {turns} 轮对话",**compacted)
                    transmit()
                    continue
            if event["event"] == "rejected" and event.get("reason") in (
                    "context_length", "template", "no_visible_output", "batch_layout"):
                self.last = time.monotonic()
                self.charge = task.charge - task.batch_reserve
                raise RequestRejected(event)
            if event["event"] == "maintenanceDone" and task.maintenance:
                return {}  # keep the user's original idle deadline
            if event["event"] == "prefill":
                task.prefilling = True
                task.prompt_tokens = event.get("promptTokens",0)
                self.changed()
            elif event["event"] == "calibrating":
                emit("stage", label=f'本机校准 · {event["index"]} / {event["total"]}')
            elif event["event"] == "calibration":
                emit("stage", label="正在恢复上下文" if rebuilding else "生成中",
                     calibration=event["report"])
            elif event["event"]=="vector" and request.get("embedding"):
                if event["index"]!=len(vectors) or len(vectors)>=len(request["messages"]):
                    raise RunError("文本向量顺序无效。")
                vectors.append(event["data"])
            elif event["event"]=="embedded" and request.get("embedding"):
                if len(vectors)!=len(request["messages"]):
                    raise RunError("文本向量不完整。")
                self.last=time.monotonic()
                self.charge=task.charge
                self.active_bytes=event["activeBytes"]
                return dict(model=self.model,bits=self.bits,promptTokens=event["promptTokens"],vectors=vectors)
            elif event["event"] == "piece":
                if not task.first_decode:
                    task.first_decode = time.monotonic()
                    task.restored_tokens = len(task.prefix)
                task.prefix.append(event["token"])
                task.cursor = len(task.prefix)
                if event["text"]:
                    if rebuilding:
                        emit("stage", label="生成中", model=self.model)
                        rebuilding = False
                    task.first = task.first or time.monotonic()
                    task.pieces.append(event["text"])
                    emit("delta", text=event["text"])
            elif event["event"] == "yielded":
                if not self.handoff_at or event.get("id")!=task.id or event.get("cursor")!=len(task.prefix):
                    raise RunError("后台生成进度不一致。")
                self.last = time.monotonic()
                self.charge = task.charge - task.batch_reserve
                task.kept_worker = True
                task.saved_tokens = event.get("cachedTokens", 0)
                if task.saved_tokens:
                    self.saved_key = task.resume_key
                elif task.cache_limit:
                    self.saved_key = ""
                raise HandedOff
            elif event["event"] == "precision":
                event.pop("event")
                self.active_bytes = event["after"]
                self.precision = event
                task.transitions.append(event)
                rebuilding = True
                emit("stage", label="已按内存调整精度，重建上下文", precision=event)
            elif event["event"] == "batchDone" and task.batch:
                if [r["index"] for r in event["batchResults"]] != list(range(len(task.batch))):
                    raise RunError("批量结果数量或顺序异常。")
                self.last = time.monotonic()
                self.charge = task.charge-task.batch_reserve
                self.active_bytes = event["activeBytes"]
                event.pop("event")
                return dict(event,model=self.model,bits=self.bits,cold=cold,resumed=task.resumed,
                            elapsedMs=round((self.last-task.work_started)*1000),**timing)
            elif event["event"] == "done":
                task.reused_tokens += event.get("reusedTokens", 0)
                event["reusedTokens"] = task.reused_tokens
                tail = event.pop("tail")
                if tail:
                    task.first = task.first or time.monotonic()
                    task.pieces.append(tail)
                    emit("delta", text=tail)
                self.last = time.monotonic()
                self.charge = task.charge
                self.active_bytes = event["activeBytes"]
                event.pop("event")
                if task.resumed and task.first_decode:
                    # Tokens restored from another process were generated before
                    # this clock started. Do not credit them to this session.
                    emitted = event["tokens"] - task.restored_tokens
                    event["tps"] = round(max(0, emitted-1) / max(.001, self.last-task.first_decode), 2)
                event.update(engine=backend,kvBits=request["kvBits"],context=request["context"],**compacted)
                return dict(event, text="".join(task.pieces), model=self.model, cold=cold, bits=self.bits, **timing,
                            transitions=task.transitions, resumed=task.resumed, device=self.device,
                            elapsedMs=round((self.last-task.work_started)*1000),
                            visibleMs=round((task.first-task.work_started)*1000) if task.first else None)
            else:
                raise RunError("模型返回未知事件。")


class Engines:
    def __init__(self, root, temp, models, paths, *, python=sys.executable):
        self.root, self.bank = root, None
        self.temp, self.models, self.paths = temp, models, paths
        self.changed = lambda: None
        self.chat = Chat(python, root / "worker.py", lambda: self.changed())
        self.meter = Meter(python, root)
        self.whisper = root / "bin" / "whisper-cli"
        self.video = root / "bin" / "video-worker"
        self.motion = root / "motion.py"
        self.writer = root / "bin" / "movie-writer"
        self.motion_verified = None
        self._children = {}
        self._lock = threading.Lock()
        from .speech import VoiceProcess
        self.voice = VoiceProcess(self)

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
                if task.yield_requested.is_set():
                    raise Yielded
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

    def weights(self, name, bits):
        original = self.models[name]
        if not bits or bits == original["bits"]:
            return original, self.paths[name]
        if self.bank is None or (name, bits) not in self.bank.versions:
            raise RunError("请求的量化副本不存在，请重新选择精度。")
        saved = self.bank.versions[name, bits]
        if self.bank.read(name, bits) != saved:
            raise RunError("量化副本已改变，请重新生成。")
        return dict(saved, derived=True), self.bank.path(name, bits)

    def _asr(self, task, emit, work):
        src = Path(task.args["path"])
        if not src.is_absolute() or not src.is_file() or src.stat().st_size > 250 * 1024**2:
            raise RunError("找不到音频或文件超过 250 MiB。")
        info = src.stat()
        fingerprint = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if task.fingerprint and fingerprint != task.fingerprint:
            raise RunError("暂停后原音频已改变，请重新提交。")
        task.fingerprint = fingerprint
        emit("stage", label="读取音频")
        wav = work / "mono.wav"
        duration = self._convert(task, src, wav, 16000)
        if duration > (1800 if task.sink is not None else 7200):
            raise RunError("单次最多转写 30 分钟，请分段处理。" if task.sink is not None else "音频超过两小时，请分段处理。")
        name = task.args["model"]
        weights, folder = self.weights(name, task.bits)
        if not valid(weights, folder, cancel=TaskInterrupt(task)):
            if weights.get("derived"):
                raise RunError("本地语音副本校验失败，请切换到原始精度或移除后重新生成。")
            raise IntegrityError(name)
        emit("stage", label="离线转写中")
        model = folder / weights["files"][0]["name"]
        from .audio_segments import transcribe
        segments = transcribe(self,task,emit,work,wav,model,duration)
        stat=src.stat()
        if fingerprint!=(stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns):
            raise RunError("原始媒体文件已移动或更改，无法继续。")
        text = "\n".join(segment["text"] for segment in segments)
        if not text:
            raise RunError("未识别到语音，请换一段更清晰的音频。")
        return {"text": text, "segments": segments, "duration": duration, "model": name, "bits": weights["bits"], "resumed":task.resumed}

    def _tts(self, task, emit, work):
        if task.args["model"] != SYSTEM:
            from .speech import synthesize
            return synthesize(self, task, emit, work)
        from .audio_segments import system_speech
        return system_speech(self,task,emit,work,SYSTEM)

    def run(self, task, emit):
        if task.kind == "quantize":
            from .prepare import run
            return run(self, task, emit)
        if task.kind == "chat":
            try:
                model, folder = self.weights(task.args["model"], task.bits)
                return self.chat.run(model, folder, task, emit)
            except (HandedOff, RequestRejected):
                raise
            except Exception:
                self.chat.unload()
                raise
        if task.kind == "generate":
            from .generation import run_motion
            return run_motion(self, task, emit)
        with tempfile.TemporaryDirectory(dir=self.temp) as path:
            if task.kind == "video":
                from .video import run_video
                return run_video(self, task, emit, Path(path))
            if task.kind == "tts":
                return self._tts(task, emit, Path(path))
            if task.kind == "asr":
                return self._asr(task, emit, Path(path))
            raise RunError("不支持的任务。")
