"""Low-latency macOS speech for client sessions. One existing scheduler lane."""
import base64
import hashlib
import time
import uuid

from .engines import messages, RunError, InferenceTimeout
from .routing import SYSTEM, VOICES

RATE = 24000


def consume(events, key, task, emit):
    """Validate every frame and verify any replayed prefix before forwarding audio."""
    progress = task.checkpoint
    received, skipped = 0, progress.delivered
    digest = hashlib.sha256()
    for packet in events:
        if not isinstance(packet, dict) or packet.get("id") != key:
            raise RunError("语音片段与请求不符。")
        samples = packet.get("samples")
        if type(samples) is not int or not 0 < samples <= 120 * RATE:
            raise RunError("系统语音长度无效。")
        if packet.get("event") == "end":
            if samples != received or skipped or progress.delivered != samples:
                raise RunError("语音流片段不完整。")
            progress.commit()
            return
        if packet.get("event") != "chunk" or not isinstance(packet.get("pcm"), str):
            raise RunError("系统音频格式异常。")
        block = base64.b64decode(packet["pcm"], validate=True)
        if not block or len(block) % 2 or len(block) > 49152 or samples != received + len(block)//2:
            raise RunError("系统音频片段不连续。")
        received = samples
        if skipped:
            n = min(skipped, len(block)//2)
            digest.update(block[:n*2])
            block = block[n*2:]
            skipped -= n
            if not skipped and digest.digest() != progress.digest.digest():
                raise RunError("恢复后的系统语音发生变化，已停止播放。")
        progress.publish_block(task, emit, block, RATE)
    raise RunError("系统语音进程已退出。")


def stream(engine, task, emit, voice, parts):
    """Keep the native helper only between short, budgeted interactions.

    If a standard voice cannot be resolved, the legacy system path is safe only
    before any audio has been delivered for the pending segment.
    """
    worker, progress = engine.voice, task.checkpoint
    cold = not (worker.model == SYSTEM and worker.pid)
    setup = started = time.monotonic()
    try:
        if cold:
            worker.unload()
            worker.start(SYSTEM)
            worker.model = SYSTEM
        worker.charge = task.charge
        setup_ms = round((time.monotonic()-setup)*1000)
        started = time.monotonic()
        for i in range(task.cursor, len(parts)):
            emit("stage", label=f"合成语音 · 第 {i+1} / {len(parts)} 段", cold=cold, setupMs=setup_ms)
            token = uuid.uuid4().hex
            worker.write(task, dict(id=token, voice=voice, rate=task.args["rate"],
                                    text=parts[i].replace("[[", "［［")))
            # A stalled AudioUnit can leave a live worker waiting on the first render.
            # Named voices can use macOS say. Never switch after partial delivery,
            # when replaying a prefix or for an explicit Apple voice identifier.
            retry = (task.args.get("retrySlowVoice") and voice in VOICES and voice != "auto"
                     and not progress.delivered)
            events = messages(worker.proc, task, timeout=100, first_timeout=1.6 if retry else None)
            consume(events, token, task, emit)
            task.pieces.append((RATE, 0))
            task.cursor += 1
            emit("stage", committed=True, cursor=task.cursor,
                 label=f"已合成 {task.cursor} / {len(parts)} 段")
        worker.last = time.monotonic()
        return dict(duration=progress.seconds, voice=voice, model=SYSTEM, cold=cold,
                    generationMs=round((time.monotonic()-started)*1000),
                    sampleRate=RATE, segmentsCount=len(parts), resumed=task.resumed)
    except (OSError, ValueError, RunError) as error:
        worker.unload()
        if progress.delivered:
            raise RunError("系统语音已中断，已保留文字。") from error
        emit("stage", label="使用同一系统声音重新合成", cold=cold,
             retryAfterMs=round((time.monotonic()-started)*1000),
             retryReason="firstPacketTimeout" if isinstance(error, InferenceTimeout) else "workerUnavailable")
        return None
