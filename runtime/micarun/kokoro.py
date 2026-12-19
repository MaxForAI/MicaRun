"""Kokoro-82M, pinned CPU graph. No model code or remote language services."""
from functools import lru_cache
from importlib.resources import files
import json
import re
import unicodedata

import numpy as np
import onnxruntime as ort
from misaki.transcription import pinyin_to_ipa
from pypinyin import lazy_pinyin, Style

from .routing import KOKORO_VOICES

DIGITS = "零一二三四五六七八九"
ENGLISH = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()


def zh_number(m):
    raw = m[0]
    if len(raw) > 4 or raw.startswith("0") or m.string[m.end():].startswith("年"):
        return "".join(DIGITS[int(s)] for s in raw)
    value = ""
    for index, char in enumerate(raw):
        power = len(raw)-index-1
        if char == "0":
            if raw[index:].strip("0") and not value.endswith("零"):
                value += "零"
        else:
            if not (power == 1 and not value and char == "1"):
                value += DIGITS[int(char)]
            value += ("", "十", "百", "千")[power]
    return value


def en_number(raw):
    if len(raw)>4 or raw.startswith("0"):
        return " ".join(ENGLISH[int(d)] for d in raw)
    n = int(raw)
    if n < 20:
        return ENGLISH[n]
    if n < 100:
        return TENS[n//10] + (" "+ENGLISH[n%10] if n%10 else "")
    k, unit = (1000, " thousand") if n >= 1000 else (100, " hundred")
    return ENGLISH[n//k]+unit+(" "+en_number(str(n%k)) if n%k else "")


@lru_cache(maxsize=1)
def dictionary():
    result = {}
    for name in ("us_silver", "us_gold"):
        result.update(json.loads(files("misaki.data").joinpath(name+".json").read_text()))
    return result


def english(word):
    lookup = dictionary()
    entry = lookup.get(word) or lookup.get(word.lower()) or lookup.get(word.title())
    if isinstance(entry, dict):
        entry = entry.get("DEFAULT") or next(iter(entry.values()), None)
    if isinstance(entry, str):
        return entry
    # Unknown names and acronyms are spelt out instead of being dropped.
    return " ".join(str(lookup.get(c,"")) for c in word.upper() if c.isalpha())


@lru_cache(maxsize=3000)
def phoneme(pinyin):
    try:
        raw = "".join(pinyin_to_ipa(pinyin)[0])
    except (ValueError, KeyError, IndexError, AssertionError):
        return ""
    for before, after in (("˧˩˧","↓"),("˧˥","↗"),("˥˩","↘"),("˥","→"),
                           ("ɻ̩","ɨ"),("ɹ̩","ɨ"),("\u032f","")):
        raw = raw.replace(before, after)
    return raw


def mandarin(text):
    syllables = lazy_pinyin(text, style=Style.TONE3, neutral_tone_with_five=True, errors="ignore")
    for i in range(len(syllables)-1):
        a, b = syllables[i:i+2]
        if a.endswith("3") and b.endswith("3"):
            syllables[i] = a[:-1]+"2"
        elif a == "bu4" and b.endswith("4"):
            syllables[i] = "bu2"
        elif a == "yi1" and b[-1:] in ("1","2","3","4") and text[i:i+1]=="一" and text[max(i-1,0):i]!="第":
            syllables[i] = "yi2" if b.endswith("4") else "yi4"
    return "".join(phoneme(py) for py in syllables)


def phrases(text, vocab, limit=165):
    """Split at word and syllable boundaries, within the 510-row voice table."""
    text = unicodedata.normalize("NFKC",text).replace("、",",").replace("。",".").replace("’","'")
    han = bool(re.search(r"[\u3400-\u9fff]",text))
    def number(m):
        whole, fraction, percent = m.groups()
        if han:
            integer = zh_number(m) if not fraction and not percent else re.sub("[0-9]+", zh_number, whole)
            decimal = "点"+"".join(DIGITS[int(c)] for c in fraction) if fraction else ""
            return ("百分之" if percent else "") + integer + decimal
        decimal = " point "+" ".join(ENGLISH[int(c)] for c in fraction) if fraction else ""
        return " "+en_number(whole)+decimal+(" percent " if percent else " ")
    text = re.sub(r"([0-9]+)(?:\.([0-9]+))?(%?)", number, text)
    buf = []
    # The graph returns a complete waveform per invocation. Deliver a first
    # clause as soon as it has enough context for a natural break, leaving
    # short greetings intact. WAV and live playback use identical boundaries.
    first = True
    for match in re.finditer(r"[\u3400-\u9fff]+|[a-zA-Z]+(?:'[a-zA-Z]+)*|[,;:.!?…—]", text):
        token = match[0]
        if token.isascii() and token[0].isalpha():
            sounds = [" " + english(token)]
        elif "\u3400" <= token[0] <= "\u9fff":
            sounds = [" " + mandarin(token[i:i+18]) for i in range(0,len(token),18)]
        else:
            sounds = [token]
        for sound in sounds:
            encoded = [vocab[c] for c in sound if c in vocab]
            if len(buf) > 1 and len(buf)+len(encoded)>limit:
                yield buf
                first = False
                buf = []
            if not buf and encoded[:1] == [vocab[" "]]:
                encoded = encoded[1:]
            while len(encoded) > 480:
                yield encoded[:480]
                encoded = encoded[480:]
            buf.extend(encoded)
        if first and len(buf)>=23 and token in ",;:.!?…—":
            rest = text[match.end():]
            if len(re.findall(r"[\u3400-\u9fffA-Za-z]",rest))>=5:
                yield buf
                first = False
                buf = []
    if buf:
        yield buf


def trim_padding(samples):
    """Trim only quiet boundaries. Keep 60 ms lead-in and 160 ms release.
    The graph can pad a short clause by over one second at either join."""
    block = 240  # 10 ms at 24 kHz
    frames = samples[:len(samples)//block*block].reshape(-1, block)
    audible = np.flatnonzero(np.max(np.abs(frames), axis=1) > .002)
    if not len(audible):
        return samples
    first = max(0, (audible[0]-6)*block)
    last = min(len(samples), (audible[-1]+17)*block)
    return samples[first:last]


class Kokoro:
    sample_rate = 24000

    def __init__(self, root):
        self.root = root
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.intra_op.allow_spinning","0")
        self.session = ort.InferenceSession(str(root/"model_quantized.onnx"),options,
                                            providers=["CPUExecutionProvider"])
        self.vocab = json.loads((root/"tokenizer.json").read_text())["model"]["vocab"]

    def generate(self, text, voice, speed):
        if voice == "auto":
            voice = "zf_xiaobei" if re.search(r"[\u3400-\u9fff]",text) else "af_heart"
        if voice not in KOKORO_VOICES:
            raise ValueError("Invalid Kokoro voice")
        styles = np.fromfile(self.root/(voice+".bin"), dtype="<f4").reshape(510,256)
        for tokens in phrases(text,self.vocab):
            feeds = {"input_ids":np.array([[0,*tokens,0]],np.int64),
                     "style":styles[len(tokens)-1:len(tokens)],
                     "speed":np.array([speed],np.float32)}
            samples = self.session.run(["waveform"],feeds)[0].reshape(-1)
            if not np.isfinite(samples).all():
                raise ValueError("Invalid Kokoro output")
            yield trim_padding(samples)
