"""Exported MicaRunKit variants share the v1 wire format and scheduler."""
import json

from . import VERSION
from .engines import RunError

PROTOCOL = 1
PROFILES = {
    "text": ("chat",),
    "speech": ("chat", "asr", "tts"),
    "full": ("chat", "asr", "tts", "neuralVoice", "video", "generate"),
}
PUBLIC = frozenset(("chat", "tts", "asr", "observe", "jobs"))
OWNER = PUBLIC | {"manage"}


class RequestError(RunError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def manifest(profile):
    return dict(version=VERSION, protocol=PROTOCOL, profile=profile, components=list(PROFILES[profile]))


def load(root):
    path = root / "kit.json"
    if not path.exists() and (root / "launch.py").is_file():
        return "full"  # Unpackaged source tree or desktop engine.
    try:
        raw = json.loads(path.read_bytes())
        name = raw["profile"]
        if raw == manifest(name):
            required = {"worker.py", "catalog.json"}
            if "tts" in PROFILES[name]:
                required.add("bin/voice-worker")
            if "asr" in PROFILES[name]:
                required.update(("bin/whisper-cli", "bin/whisper-quantize"))
            if "neuralVoice" in PROFILES[name]:
                required.add("speech.py")
            if "video" in PROFILES[name]:
                required.add("bin/video-worker")
            if "generate" in PROFILES[name]:
                required.update(("motion.py", "bin/movie-writer"))
            if all((root/file).is_file() for file in required):
                return name
    except (ValueError, KeyError, TypeError, OSError):
        pass
    raise RequestError("incompatible", "运行组件的版本或功能清单不匹配，请重新安装完整组件。")
