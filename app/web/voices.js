"use strict";
const voiceKokoro="kokoro-82m", voiceQwen="qwen3-tts-06-4bit";
let voiceBook={presets:[],selected:"",apple:[],kokoro:{},qwen:{}}, pickedVoice="", apiVoice="", voiceLoaded=false;
let apiVoiceFilter="";
const sampleLine=()=>L("欢迎收听今天的节目。今天，我们来聊聊声音与记忆。");
const voiceBy=id=>voiceBook.presets.find(r=>r.id===id);
let appleLabel;
localized(()=>{appleLabel={Tingting:L("婷婷"),Meijia:L("美佳"),Sinji:L("善怡"),LiMu:L("李沐")};});
function voiceTitle(v){
  const lang=({"zh-CN":L("普通话"),"zh-TW":L("中文（台湾）"),"zh-HK":L("粤语"),"en-US":L("英语（美国）"),"en-GB":L("英语（英国）")})[v.language]||v.language;
  return lang+" · "+(appleLabel[v.name]||v.name)+(v.quality>2?(" "+L("· 优质")):v.quality===2?(" "+L("· 增强")):"");
}
let systemVoiceLanguage="";
function languageLabel(id){
  try{return new Intl.DisplayNames(languageTag(),{type:"language"}).of(id)||id;}catch{return id;}
}
function voiceResultName(key){
  const installed=voiceBook.apple.find(v=>v.voice===key);
  return installed?voiceTitle(installed):L(voiceBook.qwen[key]||voiceBook.kokoro[key]||appleLabel[key]||key);
}
function voiceControl(id){
  const mac=id===voiceMac,qwen=id===voiceQwen;
  const fallback=[["Tingting",L("中文 · 婷婷")],["Samantha",L("英语 · Samantha")],["Meijia",L("中文 · 美佳")],["Daniel",L("英语 · Daniel")],["Karen",L("英语 · Karen")]];
  const priority=v=>v.language.split("-")[0]===languageTag().split("-")[0]?0:v.language.startsWith("en")?1:2;
  const installed=[...voiceBook.apple].sort((a,b)=>priority(a)-priority(b)||voiceTitle(a).localeCompare(voiceTitle(b),languageTag()));
  const lang=v=>v.language.split("-")[0];
  const languages=[...new Set(installed.map(lang))];
  if(!languages.includes(systemVoiceLanguage))systemVoiceLanguage="";
  const filter=mac&&languages.length>1?opt("voiceLanguage",systemVoiceLanguage,[["",L("全部语言")],...languages.map(l=>[l,languageLabel(l)])]):"";
  const visible=installed.filter(v=>!systemVoiceLanguage||lang(v)===systemVoiceLanguage);
  const choices=mac?(installed.length?visible.map(v=>[v.voice,voiceTitle(v)]):fallback):
    qwen?Object.entries(voiceBook.qwen).map(([key,name])=>[key,L(name)]):Object.entries(voiceBook.kokoro).map(([code,name])=>[code,(code.startsWith("z")?L("普通话"):L("英语"))+" · "+L(name)]);
  const value=mac?speech.voice:(qwen?speech.qwen:speech.kokoro)||"auto";
  if(value!=="auto"&&!choices.some(([i])=>i===value)){
    const current=mac&&installed.find(v=>v.voice===value);
    choices.unshift([value,current?(L("当前 ·")+" ")+voiceTitle(current):L("音色不可用，请重选")]);
  }
  return field(mac?L("系统声音"):qwen?L("Qwen3-TTS 音色"):L("Kokoro 音色"),mac?L("自动模式按文稿选择本机中、英、日、韩语音色。"):
    qwen?L("按文字自动选择中英日韩音色，也可手动选择方言。"):L("自动模式按中英文选择，允许固定同一个声音。"),
     `<div class="voicePick">${filter}${opt("voice",value,[["auto",L("自动选择")],...choices])}
      ${mac?button("refreshVoices","","refresh","mini",("title=\""+L("刷新系统声音")+"\" aria-label=\""+L("刷新系统声音")+"\"")):""}</div>`);
}
function speechParams(id=current("tts")){
  const s=speech;
  if(id===voiceMac)return {model:id,voice:s.voice,rate:s.rate};
  if(id===voiceQwen)return {model:id,voice:s.qwen||"auto",rate:190};
  if(id===voiceKokoro)return {model:id,voice:s.kokoro||"auto",rate:s.kokoroRate||190};
  return {model:id,instructions:s.styles[id]||"",lightweight:!!s.lightweight[id],rate:id===voiceFish?s.fishRate:190};
}
function hasVoice(p){
  return !!p&&usable(p.model)&&(!p.voice?.startsWith("apple:")||voiceBook.apple.some(x=>x.voice===p.voice));
}
function presetParams(p){
  const {model,rate,voice,instructions,lightweight}=p;
  return {model,rate,voice,instructions,lightweight};
}
function applyVoice(p,save=true){
  if(!p)return;
  const {model,voice,rate,instructions,lightweight}=p;
  if(save&&running(speech.task))return toast(L("合成结束后再切换音色"));
  pickedVoice=p.id;
  if(save){
    remember("tts",model);
    post("voices",{action:"select",preset:p.id});
  }
  if(model===voiceMac){Object.assign(speech,{voice,rate});systemVoiceLanguage="";}
  if(model===voiceQwen)speech.qwen=voice;
  if(model===voiceKokoro)Object.assign(speech,{kokoro:voice,kokoroRate:rate});
  if(model===voiceFish)speech.fishRate=rate;
  speech.styles[model]=instructions;
  speech.lightweight[model]=lightweight;
  if(save&&!hasVoice(p))toast(L("音色或模型未就绪，请先检查本机资源。"));
}
function clearVoice(){
  if(!pickedVoice)return;
  pickedVoice="";
  if($("presetChoice")){
    $("presetChoice").value="";
    $("presetChoice").removeAttribute("title");
  }
  post("voices",{action:"select",preset:""});
}
function receiveVoices(e){
  if(voiceLoaded&&!refreshingVoices&&!e.message&&sameData(voiceBook,e))return;
  const first=!voiceLoaded,changed=e.selected!==voiceBook.selected;
  voiceLoaded=true;voiceBook=e;
  if((first||changed)&&e.selected&&voiceBy(e.selected)?.model===current("tts")){
    applyVoice(voiceBy(e.selected),false);
  }else if(!voiceBy(pickedVoice))pickedVoice="";
  if(apiVoice&&!voiceBy(apiVoice)?.shared)apiVoice="";
  if(e.message)toast(statusText(e.message));
  if(route==="api"&&apiState)refreshPage();
  if(route==="tts"&&(first||e.message||!$("presetChoice")||$("presetChoice").value!==pickedVoice||refreshingVoices)){
    refreshingVoices=false;
    refreshPage();
  }
  if(route==="chat")syncTalk();
  if($("dialog").open&&$("manageVoices"))manageVoices();
}
let refreshingVoices=false;
function voiceBar(id,busy){
  const list=[["",L("当前设置")],...voiceBook.presets.map(p=>[p.id,p.name+(hasVoice(p)?"":(" "+L("· 未就绪")))])];
  return `<div class="presetBar"><strong>${L("我的音色")}</strong>
       ${opt("presetChoice",pickedVoice,list)}<div class="spacer"></div>
       ${button("tryVoice",L("试听"),"volume","flat link",!usable(id)||state.paused||busy?"disabled":"")}
       ${[voiceKokoro,voiceQwen].includes(id)?button("compareVoices",L("对比音色"),"","flat link",`title="${esc(L("对比中文音色"))}" ${!usable(id)||state.paused||busy?"disabled":""}`):""}
       ${button("saveVoice",L("保存"),"plus","flat link",!usable(id)||busy?"disabled":"")}
       ${button("manageVoices",L("管理"),"","flat",!voiceBook.presets.length?"disabled":"")}</div>`;
}
function bindVoices(id,busy){
  $("presetChoice").disabled=busy;
  if(pickedVoice)$("presetChoice").title=$("presetChoice").selectedOptions[0]?.text||"";
  $("presetChoice").onchange=e=>{
    if(e.target.value)applyVoice(voiceBy(e.target.value));else clearVoice();
    speechView();
  };
  if($("voiceLanguage")){
    $("voiceLanguage").setAttribute("aria-label",L("按语言筛选系统声音"));
    $("voiceLanguage").onchange=e=>{systemVoiceLanguage=e.target.value;speechView();};
  }
  if($("voice"))$("voice").onchange=e=>{
    if(id===voiceMac)speech.voice=e.target.value;else if(id===voiceQwen)speech.qwen=e.target.value;else speech.kokoro=e.target.value;
    clearVoice();syncSpeech();
  };
  for(const name of ["instructions","rate","voiceLite"]){
    $(name)?.addEventListener("input",clearVoice);
  }
}
function manageVoices(){
  const items=voiceBook.presets.map(p=>{
    const data=`data-voice="${p.id}"`;
    return `<section class="voiceEntry"><div><strong>${esc(p.name)}</strong><small>${esc(modelName(p.model))}${hasVoice(p)?"":(" "+L("· 未就绪"))}</small></div>
      <div class="voiceButtons">${button("useVoice",L("使用"),"","flat link",data)}
      ${button("renameVoice",L("改名"),"","flat",data)}${button("removeVoice",L("删除"),"","flat danger",data)}</div>
      <label><input type="checkbox" ${p.shared?"checked":""} data-share="${p.id}"> ${L("允许本地 API 调用")}</label>
      ${p.shared?button("copyVoiceID",L("复制 ID"),"copy","flat",data):""}</section>`;
  });
  modal(`<div id="manageVoices"><h3>${L("我的音色")}</h3><p>${L("仅保存在这台 Mac。开放后，持有本次会话密钥的本机客户端可以调用。")}</p>
    ${items.join("")||("<p>"+L("还没有保存音色。")+"</p>")}
    <div class="row dialogEnd"><div class="spacer"></div>${button("close",L("完成"),"","primary")}</div></div>`);
  $("manageVoices").querySelectorAll("[data-share]").forEach(c=>c.onchange=()=>post("voices",{action:"share",preset:c.dataset.share,shared:c.checked}));
}
function nameVoice(p){
  const currentModel=current("tts");
  const note=p?L("改名不会改变调用 ID。"):([voiceVox,voiceFish].includes(currentModel)?
    L("保存模型和风格描述，生成的人声可能略有变化。"):L("保存所选模型、声音和语速。不会保存朗读文稿。"));
  modal(`<h3>${p?L("重命名音色"):L("存为我的音色")}</h3><p>${note}</p><input id="voiceName" class="textField" placeholder="${L("例如，晨间播客")}" aria-label="${L("音色名称")}" maxlength="48" value="${esc(p?.name||"")}">
      ${p?"":("<label class=\"shareOption\"><input type=\"checkbox\" id=\"voiceShare\"> "+L("允许本地 API 调用")+"</label>")}
      ${dialogEnd(button("confirmVoice",L("保存"),"","primary",`data-voice="${p?.id||""}"`))}`);
  $("voiceName").focus();
  $("voiceName").onkeydown=e=>{if(submitKey(e))$("dialog").querySelector("[data-action=confirmVoice]").click();};
}
const savedVoiceActions={
  saveVoice:()=>nameVoice(),
  manageVoices,
  useVoice:b=>{$("dialog").close();applyVoice(voiceBy(b.dataset.voice));go("tts");},
  refreshVoices:()=>{refreshingVoices=true;post("voices",{action:"refresh"});},
  renameVoice:b=>nameVoice(voiceBy(b.dataset.voice)),
  confirmVoice:b=>{
    const name=$("voiceName").value.trim(),preset=b.dataset.voice;
    if(!name)return $("voiceName").focus();
    post("voices",preset?{action:"rename",name,preset}:{action:"create",name,shared:$("voiceShare").checked,params:speechParams()});
    $("dialog").close();
  },
  removeVoice:b=>{
    const preset=b.dataset.voice;
    modal(`<h3>${esc(L("删除「{0}」？",voiceBy(preset).name))}</h3><p>${L("此 ID 将停止接受新请求。语音模型和原始声音仍会保留。")}</p>
        ${dialogEnd(button("confirmRemoveVoice",L("删除"),"","destructive",`data-voice="${preset}"`))}`);
  },
  confirmRemoveVoice:b=>{post("voices",{action:"remove",preset:b.dataset.voice});$("dialog").close();},
  copyVoiceID:b=>post("copy",{text:b.dataset.voice}),
  compareVoices:()=>{
    if(reading?.preview)return stopReading();
    const params=speechParams();
    if(!ready||![voiceKokoro,voiceQwen].includes(params.model)||!usable(params.model)||state.paused)return;
    if(turn)cancelTurn();
    const qwen=params.model===voiceQwen, table=qwen?voiceBook.qwen:voiceBook.kokoro;
    const codes=Object.keys(table).filter(v=>qwen?/普通话|四川话|北京话/.test(table[v]):v.startsWith("z"));
    startReading(params,null,true);
    reading.comparing=true;
    reading.compareCount=codes.length;
    for(const voice of codes){
      enqueueSpeech(sampleLine(),{...params,voice});
    }
    reading.closed=true;pumpSpeech();
  },
  tryVoice:()=>{
    if(reading?.preview)return stopReading();
    const p=speechParams();
    const local=voiceBook.apple.find(v=>v.voice===p.voice)?.language;
    const english=["ryan","aiden","af_heart","am_michael","Samantha","Daniel","Karen"].includes(p.voice)||local?.startsWith("en");
    const line=p.voice==="ono_anna"||local?.startsWith("ja")?"こんにちは。今日は声と記憶についてお話しします。":
      p.voice==="sohee"||local?.startsWith("ko")?"안녕하세요. 오늘은 소리와 기억에 대해 이야기합니다.":
      english?"Welcome to the show. Today we're talking about sound and memory.":
      local?.startsWith("zh")||/^(?:z[fm]_|vivian|serena|uncle_fu|dylan|eric|Tingting|Meijia)/.test(p.voice||"")?
      "欢迎收听今天的节目。今天，我们来聊聊声音与记忆。":sampleLine();
    speakDirect(line,p,true);
  }
};
