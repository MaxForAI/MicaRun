"use strict";
// Use UTF-16 offsets, the same unit as textarea.maxLength. Keep the original
// in the source page. A chosen range is explicit and never replaces a draft
// on arrival.
function safeBoundary(text,limit){
  if(text.length<=limit)return text.length;
  let end=limit;
  const head=text.slice(0,limit);
  for(const cut of ["\n","。","！","？",". "," "]) {
    const index=head.lastIndexOf(cut);
    if(index>=limit*.60)return index+cut.length;
  }
  if(/[\uD800-\uDBFF]/.test(text[end-1]))end--;
  return Math.max(1,end);
}
function textChunks(text,limit){
  const out=[];
  for(let i=0;i<text.length;){
    const n=safeBoundary(text.slice(i),limit);
    out.push(text.slice(i,i+n));i+=n;
  }
  return out;
}
function timeline(filter="all"){
  const rows=[];
  if(filter!=="captions")for(const f of film.task.frames){
    rows.push([f.timeMs,L("画面"),[(f.text||"").replace(/\s+/g," "),f.tags.join("、")].filter(Boolean).join(" · ")]);
  }
  if(filter!=="frames")for(const s of film.voice?.segments||[])rows.push([s.from,L("字幕"),s.text]);
  return rows.sort((a,b)=>a[0]-b[0]).map(([ms,type,text])=>clockLabel(ms)+" "+type+" · "+text).join("\n");
}
let transferDraft=null;
function handoff(text,to,source,options={}){
  if(options.dictate&&deferSpeech(()=>handoff(text,to,source,options)))return;
  const speechPage=to==="tts",thread=options.thread||chat;
  const draft=speechPage?speech.text:thread.draft;
  const prefix=options.prefix||"",limit=(speechPage?5000:3200)-prefix.length;
  if(!text.trim())return toast(L("没有可传递的文字"));
  const model=options.timeline?{all:text,frames:timeline("frames"),captions:timeline("captions")}:{all:text};
  if(text.length<=limit&&!options.confirm&&(!draft||options.dictate&&draft.length+text.length<=limit)){
    if(speechPage){speech.text=text;go("tts");return;}
    if(options.newChat)newChat();
    const dest=options.newChat?chat:thread;
    dest.draft+=prefix+text;
    if(!options.dictate)go("chat");
    if(route==="chat"&&chat===dest){
      setDraft(dest.draft);
      if(!options.dictate||document.activeElement===$("input"))$("input").focus();
    }
    if(options.dictate)recent();
    return;
  }
  transferDraft={to,thread,model,prefix,source,draft,limit,key:"all", index:0};
  handoffDialog();
}
function handoffDialog(){
  const f=transferDraft;
  f.parts=textChunks(f.model[f.key],f.limit);
  const speak=f.to==="tts";
  const filters=[["all",L("全部 · 按时间排序")],["captions",L("仅语音字幕")],["frames",L("仅画面")]].filter(([k])=>f.model[k]);
  let position=1;
  const ranges=f.parts.map((part,i)=>{
    const start=position;position+=part.length;
    return [String(i),(L("第")+" ")+(i+1)+(" "+L("段 ·")+" ")+start+" – "+(position-1)];
  });
  const part=f.parts[f.index];
  const free=(speak?5000:16000)-f.draft.length-2-f.prefix.length;
  modal(`<h3>${esc(f.source)} ${L("· 选择内容")}</h3>
    <p>${L("共")} ${f.model[f.key].length.toLocaleString()} ${L("个字符")}${f.parts.length>1?(L("，分成")+" ")+f.parts.length+(" "+L("段，当前仅带入选中段")):""}${sentenceEnd()}${f.draft?L("目标中已有未发送的文稿。")+wordSpace():""}${L("原文保留在来源页。")}</p>
    <div class="transferFields">${filters.length>1?opt("subset",f.key,filters):""}
      ${ranges.length>1?opt("part",String(f.index),ranges):""}</div>
    <pre id="excerpt">${esc(part)}</pre>
    <div class="row dialogEnd">${button("copyPart",L("复制选段"),"copy","flat")}
      <div class="spacer"></div>${button("close",L("取消"))}
      ${f.draft?button("appendDraft",L("追加"),"","control",free<part.length?("disabled title=\""+L("追加后超过输入框上限")+"\""):""):""}
      ${button("takeDraft",speak?(f.draft?L("替换文稿"):L("带入文稿")):L("新建对话"),"",speak&&f.draft?"destructive":"primary")}</div>`);
  if($("subset"))$("subset").onchange=e=>{f.key=e.target.value;f.index=0;handoffDialog();};
  if($("part"))$("part").onchange=e=>{f.index=Number(e.target.value);handoffDialog();};
}
function finishHandoff(append){
  const f=transferDraft,readingPage=f.to==="tts";
  const prior=readingPage?speech.text:f.thread.draft;
  if(prior!==f.draft){f.draft=prior;handoffDialog();return;}
  const text=(append?prior+"\n\n":"")+f.prefix+f.parts[f.index];
  if(text.length>(readingPage?5000:16000))return;
  $("dialog").close();transferDraft=null;
  if(readingPage){speech.text=text;go("tts");return;}
  if(append)chat=f.thread;else newChat();
  chat.draft=text;go("chat");
}
const handoffActions={
  copyPart:()=>post("copy",{text:transferDraft.parts[transferDraft.index]}),
  appendDraft:()=>finishHandoff(true),takeDraft:()=>finishHandoff(false)
};
