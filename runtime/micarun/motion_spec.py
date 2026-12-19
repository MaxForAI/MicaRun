"""Shared, bounded video settings. No MLX imports in the control plane."""
from .engines import RunError
from .machine import MIB

MODEL = "fastmetal-1-3b-qad"
FPS = 16
# Width, height, frame count, DiT MiB, streaming VAE MiB.
PROFILES = {
    "quick": (320,176,17, 2900, 1800),
    "standard": (448,256,33, 3400, 2600),
    "wide": (640,352,49, 4400, 4100),
    "native": (832,480,81, 6100, 6600),
}


def validate_motion(args):
    prompt, seed = args.get("prompt"), args.get("seed",42)
    profile = args.get("profile","standard")
    if not isinstance(prompt,str) or not 1 <= len(prompt.strip()) <= 1200 or "\0" in prompt:
        raise RunError("请输入 1 至 1200 个字符的画面描述。")
    if type(seed) is not int or not 0 <= seed <= 0xffffffff:
        raise RunError("随机种子应是 0 至 4294967295 之间的整数。")
    if not isinstance(profile,str) or profile not in PROFILES or args.get("model",MODEL) != MODEL:
        raise RunError("视频规格或模型不受支持。")
    adaptive = args.get("adaptive",True)
    if type(adaptive) is not bool:
        raise RunError("视频精度选择无效。")
    return dict(model=MODEL, prompt=prompt.strip(), seed=seed, profile=profile, adaptive=adaptive)


def final_precision(enabled, pressure, available, spare):
    """Use six bits only at the least sensitive step with safe copy headroom."""
    if not enabled or pressure != "normal" or available is None or available < 768*MIB:
        return 8
    if available < 2304*MIB or spare < 1280*MIB:
        return 6
    return 8


def charges(profile):
    _, _, _, denoise, decode = PROFILES[profile]
    return tuple(n*MIB for n in (2304,denoise,decode,320))


def stage(cursor):
    return 0 if cursor == 0 else 1 if cursor <= 3 else 2 if cursor == 4 else 3


def label(cursor):
    if cursor == 0:
        return "编码提示词"
    if cursor <= 3:
        return f"视频去噪 {cursor} / 3"
    return "逐帧解码" if cursor == 4 else "封装 MP4"
