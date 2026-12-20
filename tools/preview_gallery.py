"""Build an offline viewer for the 104 workspaces captured by preview-ui-test."""
import argparse
from base64 import b64encode
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGS = ["zh-Hans", "en", "ja", "ko"]
SCHEMES = ["regular", "compact"]
PAGES = [
    ("chat", "本地对话", "Chat", "チャット", "채팅"),
    ("asr", "语音转写", "Transcription", "文字起こし", "받아쓰기"),
    ("tts", "语音合成", "Text to Speech", "音声合成", "음성 합성"),
    ("video", "视频分析", "Video Analysis", "動画解析", "비디오 분석"),
    ("generate", "视频生成", "Video Generation", "動画生成", "비디오 생성"),
    ("models", "模型库", "Model Library", "モデルライブラリ", "모델 라이브러리"),
    ("queue", "运行状态", "Activity", "稼働状況", "작업 상태"),
    ("api", "本地 API", "Local API", "ローカル API", "로컬 API"),
    ("settings", "设置", "Settings", "設定", "설정"),
    ("hardware", "本机性能", "Mac Performance", "Mac の性能", "Mac 성능"),
    ("dictation", "设置语音输入", "Set Up Dictation", "音声入力の設定", "음성 입력 설정"),
    ("scenes", "使用场景", "Scenarios", "シーン", "시나리오"),
    ("details", "模型详情", "Model Details", "モデルの詳細", "모델 세부 정보"),
]
TEMPLATE = """<!doctype html>
<html lang="zh-Hans"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>MicaRun Preview · 0.13.0</title>
<style>
:root{--bg:#fafaf9;--fg:#282825;--sub:#696964;--edge:#e2e2dc;--card:#fff;--hover:#efefeb;--accent:#216398}
:root[data-compact]{color-scheme:dark;--bg:#191918;--fg:#eee;--sub:#bbbcb7;--edge:#3a3a37;--card:#20201f;--hover:#333330;--accent:#97c5ed}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 -apple-system,BlinkMacSystemFont,system-ui,sans-serif}
button,select{border:1px solid transparent;background:none;color:inherit;font:inherit;padding:5px 11px;min-height:34px;border-radius:6px;white-space:nowrap;cursor:pointer}
button:hover,button[aria-pressed=true]{background:var(--hover)}
button[aria-pressed=true]{font-weight:600}
button:focus-visible,select:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
main{max-width:1260px;padding:0 clamp(16px,3vw,42px);margin:auto}
header,section,.line,figcaption,#langs,#modes{display:flex;align-items:center}
header{min-height:76px;gap:10px;border-bottom:1px solid var(--edge);flex-wrap:wrap;padding:12px 0}
header b{letter-spacing:-.4px;font-size:18px;font-weight:640}
small,figcaption,.num{color:var(--sub);font-size:12px}
#langs{margin-left:auto;gap:3px}
section{align-items:flex-start;gap:32px;padding:26px 0}
nav{width:182px;flex:none;display:grid;gap:3px;min-width:0}
nav button{text-align:left;line-height:25px;font-size:13px}
nav button:nth-child(10){margin-top:14px}
.num{font-variant-numeric:tabular-nums;display:inline-block;margin-right:12px}
article{min-width:0;flex:1}
.line{justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:16px}
h1{font-size:21px;line-height:1.4;margin:0;font-weight:630;letter-spacing:-.02em}
#modes{font-size:13px;gap:4px}
figure{margin:0}
#stage{display:grid;place-items:center;background:var(--card);border:1px solid var(--edge);border-radius:11px;overflow:hidden;width:100%;padding:0;cursor:zoom-in;min-height:200px}
#shot{display:block;max-height:calc(100vh - 235px);width:100%;object-fit:contain;min-height:0;min-width:0}
#stage.zoomed{position:fixed;inset:0;z-index:1;cursor:zoom-out;overflow:auto;border:0;border-radius:0;place-items:start center;display:block}
#stage.zoomed img{width:max(100%,940px);max-height:none}
body:has(.zoomed){overflow:hidden}
figcaption{justify-content:space-between;gap:10px;margin-top:10px;flex-wrap:wrap}
#move button{font-size:18px;line-height:1;color:var(--fg)}
#move{display:flex;align-items:center;gap:8px;font-variant-numeric:tabular-nums}
#compactNav{display:none}
@media(max-width:940px){section{display:block;padding:17px 0}nav{display:none}h1{display:none}#compactNav{display:block;border-color:var(--edge);font-weight:600;background:var(--card);max-width:100%}#shot{max-height:none}}
@media(max-width:625px){#langs{width:100%;justify-content:space-between;margin:0}#langs button,#modes button{padding:5px 7px;font-size:13px}.line{align-items:flex-start}figcaption{gap:3px}#move{margin-left:auto}}
</style></head>
<body><main>
<header><img src="data:image/svg+xml;base64,__ICON__" width="28" height="28" alt="">
<b>MicaRun Preview</b><small>0.13.0</small><div id="langs" role="group" aria-label="Language"></div></header>
<section><nav id="nav"></nav><article>
<div class="line"><h1 id="title" aria-live="polite"></h1><select id="compactNav" aria-label="Page"></select><div id="modes" role="group"></div></div>
<figure><button type="button" id="stage" aria-expanded="false"><img id="shot" alt=""></button>
<figcaption><span id="tip"></span><div id="move"><button id="prev">←</button><span id="count"></span><button id="next">→</button></div></figcaption>
</figure></article></section></main>
<script>
"use strict";
const $=id=>document.getElementById(id),pages=__PAGES__,langs=__LANGS__,modes=__SCHEMES__;
let page=0,lang=0,mode=0;
const labels=[
  ["简体中文","English","日本語","한국어"],
  ["常规 · 浅色","Regular · Light","標準 · ライト","기본 · 라이트"],
  ["紧凑 · 深色","Compact · Dark","小型 · ダーク","작게 · 다크"],
  ["工作区截图 · 点按放大，按 Esc 返回","Workspace screenshots · Click to zoom, Esc to return","画面の記録 · クリックで拡大、Esc で戻る","작업 공간 스크린샷 · 클릭하여 확대, Esc로 돌아가기"],
  ["上一页","Previous","前へ","이전"],["下一页","Next","次へ","다음"],
  ["页面","Page","ページ","페이지"],["外观","Appearance","外観","모양"],
  ["缩放截图","Zoom screenshot","画面を拡大・縮小","스크린샷 확대 및 축소"]
];
function build(id,values,action) {
  return values.map((v,i)=>{const b=document.createElement('button');b.onclick=()=>{action(i);render()};$(id).append(b);return b});
}
const languageButtons=build("langs",langs,i=>lang=i),modeButtons=build("modes",modes,i=>mode=i),nav=build("nav",pages,i=>page=i);
function update(buttons,active){buttons.forEach((b,i)=>b.setAttribute("aria-pressed",i===active?"true":"false"))}
languageButtons.forEach((b,i)=>{b.textContent=labels[0][i];b.lang=langs[i]});
pages.forEach(()=>{const option=document.createElement("option");$("compactNav").append(option)});
$("compactNav").onchange=()=>{page=$("compactNav").selectedIndex;render()};
function zoom(yes){$("stage").classList.toggle("zoomed",yes);$("stage").setAttribute("aria-expanded",String(yes));}
$("stage").onclick=()=>zoom(!$("stage").classList.contains("zoomed"));
function move(delta){page=(page+delta+pages.length)%pages.length;render()}
$("prev").onclick=()=>move(-1);$("next").onclick=()=>move(1);
document.addEventListener("keydown",e=>{
  if(e.target.tagName==="SELECT"||e.metaKey||e.ctrlKey||e.altKey)return;
  if(e.key==="Escape")zoom(false);
  if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();move(e.key==="ArrowLeft"?-1:1)}
});
function render(){
  document.documentElement.lang=langs[lang];
  document.documentElement.toggleAttribute("data-compact",mode===1);
  nav.forEach((b,i)=>{
    const n=document.createElement('span');n.className="num";n.textContent=String(i+1).padStart(2,"0");
    const text=pages[i][lang+1];b.replaceChildren(n,text);$("compactNav").options[i].textContent=text;
  });
  $("compactNav").selectedIndex=page;
  modeButtons.forEach((b,i)=>b.textContent=labels[i+1][lang]);
  update(nav,page);update(languageButtons,lang);update(modeButtons,mode);
  const caption=pages[page][1+lang];
  $("title").textContent=caption;$("shot").alt=caption+" · "+labels[0][lang];
  $("shot").src="data:image/png;base64,"+images[[modes[mode],langs[lang],pages[page][0]].join("-")];
  $("tip").textContent=labels[3][lang];$("count").textContent=(1+page)+" / "+pages.length;
  for(const [id,i] of [["prev",4],["next",5],["compactNav",6],["nav",6],["modes",7],["stage",8]])$(id).setAttribute("aria-label",labels[i][lang]);
}
const images=__DATA__;render();
</script></body></html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("output", type=Path)
    args = ap.parse_args()
    if (args.folder / "result.txt").read_text().strip() != "PASS":
        raise SystemExit("Language checks must pass before exporting the screenshots")
    data = {}
    for mode in SCHEMES:
        for lang in LANGS:
            for page, *_ in PAGES:
                key = "-".join((mode, lang, page))
                png = (args.folder / (key + ".png")).read_bytes()
                if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError(key)
                data[key] = b64encode(png).decode("ascii")
    icon = b64encode((ROOT / "app/web/mark.svg").read_bytes()).decode("ascii")
    html = TEMPLATE.replace("__ICON__", icon)
    for name, value in [("PAGES", PAGES), ("LANGS", LANGS), ("SCHEMES", SCHEMES), ("DATA", data)]:
        html = html.replace("__" + name + "__", json.dumps(value, ensure_ascii=False))
    args.output.write_text(html)
    print(len(data), "screenshots,", args.output.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
