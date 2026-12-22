"""Session-scoped PCM uploads. An invited process never provides a host path."""
import base64
from pathlib import Path
import tempfile
import wave

from .kit_config import RequestError
from .routing import SYSTEM, SPEAKERS, VOICES

MAX_PCM = 16_000 * 2 * 300
CHUNK = 192 * 1024


class Upload:
    def __init__(self, root, token, size):
        if type(size) is not int or not 0 < size <= MAX_PCM or size % 2:
            raise RequestError("invalidRequest", "请提供不超过 5 分钟的单声道 16 kHz PCM。")
        self.folder = tempfile.TemporaryDirectory(prefix="pcm-", dir=root)
        self.path = Path(self.folder.name) / "audio.wav"
        self.stream = wave.open(str(self.path), "wb")
        self.stream.setparams((1, 2, 16000, size // 2, "NONE", "not compressed"))
        self.key, self.size, self.received = token, size, 0
        self.in_use = False

    def append(self, offset, raw):
        if (self.in_use or type(offset) is not int or offset != self.received
                or not isinstance(raw, str) or len(raw) > CHUNK * 4 // 3):
            raise RequestError("invalidRequest", "音频片段序号或大小无效。")
        data = base64.b64decode(raw, validate=True)
        if not data or len(data) % 2 or self.received+len(data) > self.size:
            raise RequestError("invalidRequest", "音频片段长度无效。")
        self.stream.writeframesraw(data)
        self.received += len(data)

    def commit(self):
        if self.in_use or self.received != self.size:
            raise RequestError("invalidRequest", "音频未完整接收或已提交。")
        self.stream.close()
        self.in_use = True
        return str(self.path)

    def close(self):
        try:
            self.stream.close()
        except OSError:
            pass
        self.folder.cleanup()


def speech_params(session, raw):
    """Resolve a saved voice inside the host without disclosing its configuration."""
    voice = raw.get("voice", "auto")
    model = raw.get("model", SYSTEM)
    if isinstance(voice, str) and voice.startswith("preset_"):
        choices = getattr(session.control, "voices", None)
        row = choices and choices.private_voice(voice, session.control.installed, session.voice_ids)
        if not row:
            raise RequestError("forbidden", "音色未获授权或尚未就绪。")
        if (model != row["model"] or any(k in raw for k in ("instructions","rate","lightweight"))):
            raise RequestError("invalidRequest", "请使用与预设一致的模型，且不要覆盖预设参数。")
        raw = dict(row, text=raw.get("text"))
        model = row["model"]
    elif "manage" not in session.scopes and (model != SYSTEM or voice not in VOICES):
        raise RequestError("forbidden", "请使用标准声音或获授权的个人音色。")
    if session.hub and "neuralVoice" not in session.hub.components and model != SYSTEM:
        raise RequestError("unsupported", "当前运行组件仅含系统语音。")
    return raw


def voices(session):
    """Never include a saved voice's instructions, rate or private Apple ID."""
    c = session.control
    options = [dict(id=voice, name=voice, model=SYSTEM) for voice in VOICES]
    if getattr(c, "voices", None):
        options.extend(row for row in c.voices.private_options(c.installed, session.voice_ids)
                       if row["model"] == SYSTEM or not session.hub or "neuralVoice" in session.hub.components)
    if "manage" in session.scopes:
        if getattr(c, "voices", None):
            options.extend(dict(id=row["voice"], name=row["name"], model=SYSTEM, language=row["language"])
                           for row in c.voices.snapshot()["apple"])
        if not session.hub or "neuralVoice" in session.hub.components:
            for model in c.installed:
                if c.engines.models[model]["kind"] == "tts":
                    options.append(dict(id="auto", model=model, name="Auto"))
                    options.extend(dict(id=name, model=model, name=label)
                                   for name,label in SPEAKERS.get(model, {}).items())
    return options
