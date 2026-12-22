"""Local neural speech. The process owns MLX. The controller owns verified PCM chunks."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import tempfile
import time
import wave

from .catalog import Cancelled, expected_files, valid
from .engines import messages, IntegrityError, RunError, TaskInterrupt, pcm_duration, signature, stop_child
from .routing import FISH, VOX, KOKORO, QWEN_TTS, SYSTEM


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


def ms(since):
    return round((time.monotonic()-since)*1000)


def audio_packets(emit, raw, rate, offset):
    # Keep JSON lines short on the native bridge. The WebView never sees PCM.
    for i in range(0, len(raw), 49152):
        block = raw[i:i+49152]
        emit("audio", pcm=base64.b64encode(block).decode("ascii"), rate=rate, offset=offset)
        offset += len(block)//2
    return offset


class VoiceCheckpoint:
    """One task's committed segments and live playback position, even after preemption."""
    def __init__(self, parent, task=None):
        from .recovery import workspace
        self.directory = workspace(task,parent,"voice-")
        self.name = self.directory.name
        self.offset = 0
        self.seconds = 0
        self.delivered = 0
        self.digest = hashlib.sha256()
        self.timing = {}
        self.interrupted_at = None
        self.stable_since = None
        self.stable_seconds = 0
        self.generating = None
        self.generation_ms = 0
        self.preparation_ms = 0

    def deferred(self, cursor):
        # A busy GPU can alternate between pressure and a few seconds of
        # apparent headroom. Retry promptly after progress. On repeated
        # evictions at the same prefix, require a stable admission window.
        marker = (cursor, self.offset)
        if self.interrupted_at == marker:
            self.stable_seconds = min(15, max(2, self.stable_seconds * 2))
        else:
            self.stable_seconds = 0
        self.interrupted_at = marker
        self.stable_since = None

    def may_resume(self, now, enough):
        if not enough:
            self.stable_since = None
            return False
        if self.stable_since is None:
            self.stable_since = now
        return now - self.stable_since >= self.stable_seconds

    def cleanup(self):
        self.directory.cleanup()

    def publish(self, task, emit, path, samples, rate, replay):
        # A resumed worker regenerates only the last unfinished segment. Its
        # already heard prefix must match, and must never be sent twice.
        if samples < self.delivered:
            return
        with path.open("rb") as src:
            if replay and self.delivered:
                prefix = src.read(self.delivered*2)
                if hashlib.sha256(prefix).digest() != self.digest.digest():
                    raise RunError("恢复生成的语音与已播放部分不一致，请重新合成。")
            else:
                src.seek(self.delivered*2)
            raw = src.read(2*(samples-self.delivered))
        if len(raw) != 2*(samples-self.delivered):
            raise RunError("语音流片段不完整。")
        self.publish_block(task, emit, raw, rate)

    def publish_block(self, task, emit, raw, rate):
        if not raw:
            return
        if task.cursor and not self.delivered:
            self.offset = audio_packets(emit, bytes(2*(rate//8)), rate, self.offset)
        self.timing.setdefault("firstAudioMs", ms(task.created))
        self.offset = audio_packets(emit, raw, rate, self.offset)
        self.seconds = round(self.offset/rate, 3)
        self.delivered += len(raw)//2
        self.digest.update(raw)

    def commit(self):
        self.delivered = 0
        self.digest = hashlib.sha256()


class VoiceProcess:
    """At most one reusable child for streamed speech. Access is serialized by the TTS lane."""
    def __init__(self, engines):
        self.engines = engines
        self.proc = None
        self.model = ""
        self.lightweight = False
        self.loaded = None
        self.verified = {}
        self.last = 0
        self.charge = 0

    @property
    def pid(self):
        return self.proc.pid if self.proc and self.proc.poll() is None else None

    def installed(self, row, folder, checked):
        """Reuse the installer's full checks only for the exact files it published."""
        self.verified.pop(row["id"], None)
        try:
            stamp = signature(row, folder)
        except IntegrityError:
            return
        # Adding the owner marker and publishing the directory can change its
        # timestamps. The directory identity and every file must be unchanged.
        if (stamp[0][:2] == checked[0][:2] and stamp[1:] == checked[1:]
                and expected_files(row, folder)):
            self.verified[row["id"]] = stamp

    def unload(self):
        if self.proc is None:
            return
        stop_child(self.proc)
        with self.engines._lock:
            self.engines._children.pop("tts", None)
        self.proc = self.loaded = None
        self.model = ""
        self.lightweight = False
        self.charge = 0
        self.engines.changed()

    def start(self, model):
        engine = self.engines
        command = [str(engine.chat.python), "-I", "-B", "-u", str(engine.root/"speech.py"),
                   str(os.getpid()), model]
        if model == SYSTEM:
            command = [str(engine.root/"bin/voice-worker"), "--stream"]
        self.proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
            env=dict(os.environ, HF_HOME=str(engine.temp/"speech-cache")),
            stderr=None if os.getenv("MICA_DIAGNOSTICS") == "1" else subprocess.DEVNULL)
        with engine._lock:
            engine._children["tts"] = self.proc
        os.set_blocking(self.proc.stdin.fileno(), False)
        engine.changed()

    def write(self, task, request):
        interrupt = TaskInterrupt(task)
        data = memoryview((json.dumps(request, ensure_ascii=False)+"\n").encode())
        started = time.monotonic()
        while data:
            if interrupt.is_set():
                raise Cancelled
            if ms(started)>90000:
                raise RunError("语音引擎启动超时。")
            if select.select([], [self.proc.stdin], [], .08)[1]:
                sent = self.proc.stdin.write(data)
                if sent:
                    data = data[sent:]

    def render(self, task, emit, row, folder, parts):
        model, cp = row["id"], task.checkpoint
        interrupt = TaskInterrupt(task)
        stamp = signature(row, folder)
        if task.fingerprint and task.fingerprint != stamp:
            raise RunError("语音权重在运行期间已变化，请重新合成。")
        task.fingerprint = stamp
        lite = task.args["lightweight"]
        # Vox changes the step count per utterance. Only Fish changes weights.
        warm = bool(self.pid and self.model == model and self.loaded == stamp
                    and (model != FISH or lite == self.lightweight))
        started = time.monotonic()
        if not warm:
            self.unload()
            self.start(model)
        cached = self.verified.get(model) == stamp
        verifying = time.monotonic()
        if not cached:
            emit("stage", label="校验 " + row["title"])
            if (not valid(row, folder, cancel=interrupt, parallel=model in (FISH,QWEN_TTS))
                    or signature(row, folder) != stamp):
                raise IntegrityError(model)
            self.verified[model] = stamp
        cp.timing.update(verifiedCache=cached, verifyMs=ms(verifying), lightweight=lite)
        if interrupt.is_set():
            raise Cancelled
        emit("stage", label=("复用 " if warm else "加载 ") + row["title"])
        live = task.args.get("stream", False)
        self.write(task, dict(model=model, rate=task.args["rate"], parts=parts, stream=live, lightweight=lite,
                              instructions=task.args["instructions"], voice=task.args.get("voice","auto"), folder=str(folder),
                              checkpoint=cp.name, cursor=task.cursor))
        replay = bool(cp.delivered)
        current = 0
        generating = None
        rate = {VOX:48000, FISH:44100, KOKORO:24000, QWEN_TTS:24000}[model]
        for event in messages(self.proc, task):
            name = event["event"]
            if name == "converting" and not warm and generating is None and lite and model==FISH:
                emit("stage", label="正在内存中转换为混合 4 位")
            elif name == "ready" and generating is None and event["warm"] == warm:
                generating = time.monotonic()
                cp.generating = generating
                self.loaded, self.model, self.charge = stamp, model, task.charge
                self.lightweight = lite
                cp.timing.update(warm=warm, beforeGenerateMs=ms(task.created),
                                 setupMs=ms(started), importsMs=event["importsMs"],
                                 weightsMs=event["weightsMs"], conversionMs=event.get("conversionMs",0),
                                 processMs=0 if warm else max(0,round((event["started"]-started)*1000)))
            elif name == "complete" and generating is not None and task.cursor == len(parts):
                self.last = time.monotonic()
                return
            elif (generating is not None and event.get("index")==task.cursor
                  and task.cursor<len(parts) and name in ("reading","chunk","saved")):
                if name == "reading":
                    emit("stage", label=f"合成语音 · 第 {task.cursor+1} / {len(parts)} 段",
                         current=task.cursor, total=len(parts), timing=dict(cp.timing))
                    continue
                path = Path(cp.name)/f"{task.cursor}.pcm"
                n = event["samples"]
                if (type(n) is not int or event["rate"]!=rate or not 0 < n <= 120*rate
                        or n<current or path.is_symlink() or not path.is_file()):
                    raise RunError("语音引擎返回的片段无效。")
                if name=="chunk" and live:
                    if n<=current:
                        raise RunError("语音流片段重复。")
                    current = n
                    if n>=cp.delivered:
                        cp.publish(task,emit,path,n,rate,replay)
                        replay = False
                elif name=="saved" and path.stat().st_size==n*2 and (not live or cp.delivered==n):
                    cp.commit()
                    if live and task.sink is not None:
                        # The HTTP client consumes raw samples and never needs
                        # the desktop export. Keep only the in-flight segment.
                        path.unlink()
                    current = 0
                    if task.record:
                        task.record.seal(path.name)
                    task.cursor += 1
                    task.pieces.append((rate,event["peak"]))
                    if task.record:
                        emit("stage",label=f"已合成 {task.cursor} / {len(parts)} 段",committed=True)
                else:
                    raise RunError("语音片段不完整，请重试。")
            else:
                raise RunError("本地语音模型未能合成，请检查模型文件、内存或缩短文稿。")
        raise RunError("合成引擎提前退出，请检查本机可用内存。")


def export_wav(task, checkpoint, rate, work, output):
    interrupt = TaskInterrupt(task)
    wav = work / "speech.wav"
    with wave.open(str(wav), "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", ""))
        for index in range(len(task.pieces)):
            if interrupt.is_set():
                raise Cancelled
            if index:
                writer.writeframesraw(b"\0\0" * (rate//8))
            with (checkpoint / f"{index}.pcm").open("rb") as f:
                while chunk := f.read(1024**2):
                    writer.writeframesraw(chunk)
    duration = pcm_duration(wav)
    wav.replace(output)
    return dict(path=str(output), duration=duration)


def synthesize(engines, task, emit, work):
    key = task.args["model"]
    if key not in (VOX, FISH, KOKORO, QWEN_TTS):
        raise RunError("没有可用的本地语音引擎。")
    row, folder = engines.weights(key, task.bits)
    parts = split_text(task.args["text"])
    if key == QWEN_TTS and task.args["voice"]=="auto":
        text = task.args["text"]
        task.args["voice"] = ("ono_anna" if re.search(r"[\u3040-\u30ff]",text) else
                              "sohee" if re.search(r"[\uac00-\ud7af]",text) else
                              "vivian" if re.search(r"[\u3400-\u9fff]",text) else "ryan")
    if key == KOKORO and task.args["voice"]=="auto":
        task.args["voice"]="zf_xiaobei" if re.search(r"[\u3400-\u9fff]",task.args["text"]) else "af_heart"
    if task.checkpoint is None:
        task.checkpoint = VoiceCheckpoint(engines.temp,task)
    task.work_started = task.work_started or time.monotonic()
    task.progress["total"]=len(parts)
    cp = task.checkpoint
    # A memory-pressure eviction can leave a partial utterance waiting for
    # minutes. Account for every admission, including waits before a replay.
    queued = max(0, round((task.started - (task.requeued or task.created)) * 1000))
    cp.timing["queueMs"] = cp.timing.get("queueMs", 0) + queued
    if task.preparing:
        # The worker validates and loads the weights, then acknowledges an
        # empty segment list. No sample, PCM file or personal text is produced.
        engines.voice.render(task, emit, row, folder, [])
        cp.timing.update(totalMs=ms(task.created), generationMs=0)
        return dict(model=key, bits=row["bits"], segmentsCount=0, timing=cp.timing,
                    elapsedMs=ms(task.created))
    if task.cursor < len(parts):
        if shutil.disk_usage(work).free < 384*1024**2:
            raise RunError("语音临时文件空间不足。")
        started = time.monotonic()
        try:
            engines.voice.render(task, emit, row, folder, parts)
        finally:
            # Count discarded/replayed inference as real work. Keep queue
            # time separate, and do not count a failed load as generation.
            until = time.monotonic()
            cp.preparation_ms += round(((cp.generating or until) - started) * 1000)
            if cp.generating is not None:
                cp.generation_ms += round((until - cp.generating) * 1000)
                cp.generating = None
        if not task.args.get("stream"):
            engines.voice.unload()
    rate = task.pieces[0][0]
    if rate not in (24000, 44100, 48000) or any(r != rate for r, _ in task.pieces):
        raise RunError("合成采样率异常。")
    if (task.sink is not None or task.args.get("direct")) and task.args["stream"]:
        data = dict(duration=round(cp.offset/rate, 3))
    else:
        data = export_wav(task, Path(cp.name), rate, work, engines.temp / (task.id + ".wav"))
    cp.timing.update(totalMs=ms(task.created), generationMs=cp.generation_ms,
                     preparationMs=cp.preparation_ms)
    return dict(**data, model=key, bits=row["bits"], voice=row["title"],
                sampleRate=rate, segmentsCount=len(parts), resumed=task.resumed,
                peak=max(n for _,n in task.pieces), timing=cp.timing,
                elapsedMs=round((time.monotonic()-task.work_started)*1000))
