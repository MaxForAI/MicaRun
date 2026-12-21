"""Recompute both v0.14 handoff comparisons. Pass --svg to emit the README chart."""
import json
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from statistics import median
from xml.sax.saxutils import escape

DATA = Path(__file__).parent
GROUPS = (("zh", "previous"), ("zh", "current"), ("en", "previous"), ("en", "current"))


def read(name):
    return json.loads((DATA / name).read_bytes(), parse_float=Decimal)


def summarize(data):
    n = data["rounds"]
    if len(data["rows"]) != n * len(GROUPS):
        raise ValueError("Unexpected number of rows")
    for lang, build in GROUPS:
        rows = [r for r in data["rows"] if r["lang"] == lang and r["version"] == build]
        if sorted(r["trial"] for r in rows) != list(range(1, n + 1)):
            raise ValueError(f"Missing or duplicate trial for {lang} {build}")
        if not all(r["streamOK"] and r["startPressure"] == r["pressure"] == "normal" for r in rows):
            raise ValueError("Check stream consistency and memory pressure before comparing")
        times = [median(r[key] for r in rows) for key in ("firstMs", "longMs", "soloMs")]
        yield lang, data["builds"][build]["version"], *times, sum(r["workerChanged"] for r in rows)


def ms(value):
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def chart(data):
    """One shared 0–2500 ms scale. Bar lengths use unrounded measured medians."""
    rows = list(summarize(data))
    print('<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="440" '
          'viewBox="0 0 1040 440" role="img" aria-labelledby="title desc">')
    print('<title id="title">后台生成时，前台短请求的首字等待时间</title>')
    print('<desc id="desc">' + escape(" / ".join(f"{lang} v{v} {ms(t)} ms"
                                                 for lang, v, t, *_ in rows)) + '</desc>')
    print('<rect x="1" y="1" width="1038" height="438" rx="18" fill="#fafbfc" stroke="#d6dce4"/>')
    print('<g font-family="-apple-system, BlinkMacSystemFont, Segoe UI, PingFang SC, '
          'Noto Sans CJK SC, sans-serif" style="font-variant-numeric:tabular-nums">')

    def label(x, y, text, size=20, weight=400, color="#526174", align="start"):
        print(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
              f'fill="{color}" text-anchor="{align}">{escape(text)}</text>')

    label(34, 51, "后台生成时，前台要等多久？", 30, 650, "#192530")
    label(1006, 49, "首字中位数（毫秒）", 20, 500, align="end")
    label(34, 89, f'Gemma 3 270M IT · 4 位    /    Apple M3 Pro · 36 GiB    /    每种语言 {data["rounds"]} 对', 19)
    for tick in range(0, 2501, 500):
        x = 236 + tick * 6 // 25
        print(f'<path d="M{x} 123V317" stroke="#d9dfe7"/>')
        label(x, 348, f"{tick:,}", 18, align="middle")
    for i, (lang, version, first, *_rest) in enumerate(rows):
        y = [145, 189, 251, 295][i]
        blue = i % 2 == 1
        if not blue:
            label(34, y + 30, {"zh": "中文", "en": "英文"}[lang], 23, 600, "#192530")
        color = "#0969c5" if blue else "#526174"
        label(119, y + 7, "v" + version, 20, 550, color)
        width = first * 600 / 2500
        if not 0 <= width <= 600:
            raise ValueError("Increase the axis limit")
        fill = "#1675d1" if blue else "#8996a8"
        print(f'<rect x="236" y="{y-12}" width="{width:.3f}" height="24" rx="2" fill="{fill}"/>')
        label(1006, y + 8, ms(first), 25, 650, color, "end")
    label(34, 404, f'同模型、同精度，后台生成 {data["tokens"]} 个 token。时间从前台发出请求算到收到首段文字。', 19)
    print("</g></svg>")


if __name__ == "__main__":
    initial = read("local-14.json")["matchedVersions"]
    signed = read("handoff-notarized-14.json")
    if any(initial[k] != signed[k] for k in ("environment", "rounds", "tokens", "builds")):
        raise ValueError("Different test configurations")
    if sys.argv[1:] == ["--svg"]:
        chart(signed)
    else:
        print("Run / language / version / first ms / long ms / solo ms / worker changes")
        for name, dataset in (("initial", initial), ("signed", signed)):
            for language, version, first, total, solo, changes in summarize(dataset):
                print(name, language, version, ms(first), ms(total), ms(solo), changes, sep="  ")
