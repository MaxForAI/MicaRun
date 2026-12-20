"""Local model IDs and independent desktop / HTTP defaults. No backend imports."""

SYSTEM = "macos-speech"
VOX = "voxcpm2-4bit"
FISH = "fish-s2-pro-8bit"
QWEN_TTS = "qwen3-tts-06-4bit"
QWEN_VOICES = {"vivian":"Vivian · 普通话","serena":"Serena · 普通话","uncle_fu":"Uncle Fu · 普通话",
               "dylan":"Dylan · 北京话","eric":"Eric · 四川话","ryan":"Ryan · 英语","aiden":"Aiden · 英语",
               "ono_anna":"Ono Anna · 日语","sohee":"Sohee · 韩语"}
KOKORO = "kokoro-82m"
KOKORO_VOICES = {"zf_xiaobei":"晓贝", "zf_xiaoni":"晓妮", "zf_xiaoxiao":"晓晓",
                 "zf_xiaoyi":"晓伊", "zm_yunjian":"云健", "zm_yunxi":"云希",
                 "zm_yunxia":"云夏", "zm_yunyang":"云扬", "af_heart":"Heart", "am_michael":"Michael"}
SPEAKERS = {KOKORO:KOKORO_VOICES, QWEN_TTS:QWEN_VOICES}
WHISPER = "whisper-base"
VISION = "apple-vision"
VISION_V2 = "apple-vision-v2"
FASTMETAL = "fastmetal-1-3b-qad"
FASTWAN = "fastwan-2-1-1-3b"

# These engines are provided by macOS and have no downloadable weights.
SYSTEM_MODELS = {
    SYSTEM: ("tts", "macOS 系统语音"),
    VISION: ("video", "Apple Vision · 文字识别 v3"),
    VISION_V2: ("video", "Apple Vision · 文字识别 v2"),
}
DEFAULTS = dict(chat="auto", asr=WHISPER, tts=SYSTEM, video=VISION,
                videoAsr=WHISPER, generate=FASTMETAL)
VOICES = ("auto", "Tingting", "Samantha", "Meijia", "Daniel", "Karen")
LANGUAGES = ("auto", "zh", "en", "ja", "ko", "fr", "de", "es")


def kind_for(slot):
    return "asr" if slot == "videoAsr" else slot


def accepts(models, kind, name):
    if not isinstance(name, str):
        return False
    if name == "auto":
        return kind == "chat"
    if name in SYSTEM_MODELS:
        return kind == SYSTEM_MODELS[name][0]
    return name in models and models[name]["kind"] == kind


def updated_routes(models, current, patch):
    """Only store model IDs. Never carry request input, keys or paths in preferences."""
    if not isinstance(patch, dict):
        raise ValueError("invalid model preferences")
    routes = dict(current)
    for key, name in patch.items():
        if not isinstance(key, str):
            raise ValueError("invalid model slot")
        slot = key.removeprefix("api:")
        if slot not in DEFAULTS or not accepts(models, kind_for(slot), name):
            raise ValueError("invalid model choice")
        routes[key] = name
    return routes


def api_defaults(routes):
    return {slot: routes.get("api:" + slot, default) for slot, default in DEFAULTS.items()}


def available_models(models, installed):
    """IDs usable by the API. A selected, missing default never redirects a request."""
    ids = {k: [] for k in ("chat", "tts", "asr", "video", "generate")}
    for name, (kind, _) in SYSTEM_MODELS.items():
        ids[kind].append(name)
    for name, m in models.items():
        if name in installed:
            ids[m["kind"]].append(name)
    from .selection import member
    if any(member(models[i]) for i in ids["chat"]):
        ids["chat"].insert(0, "auto")
    return ids
