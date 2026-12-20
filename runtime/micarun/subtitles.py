"""Convert Whisper offsets to monotone, bounded subtitle segments."""
import json
from .engines import RunError
from .language import simplify


def read_segments(path, duration, simplified):
    try:
        payload = json.loads(path.read_text())
        source = payload["transcription"]
        # Whisper reports a file-level language even with automatic detection.
        # A Chinese script preference must not change Japanese kanji.
        language = (payload.get("result") or {}).get("language")
        if language and language not in ("zh", "auto"):
            simplified = False
        if not isinstance(source, list):
            raise ValueError
        segments = []
        limit = round(duration*1000)
        end = 0
        for row in source:
            start = max(end, int(row["offsets"]["from"]))
            stop = min(limit, int(row["offsets"]["to"]))
            text = " ".join(row["text"].split())
            if stop <= start or not text:
                continue
            end = stop
            segments.append({"from":start,"to":stop,"text":simplify(text) if simplified else text})
        return segments
    except (KeyError, AttributeError, ValueError, TypeError, OSError) as e:
        raise RunError("未能读取字幕时间点，请检查音频后重试。") from e
