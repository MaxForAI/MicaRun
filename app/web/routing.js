"use strict";
// Slots are independent. API defaults are changed only from the API page.
let localChoices={}, systemModels=[], defaults={};
const current=(slot,api=false)=>localChoices[(api?"api:":"")+slot]||defaults[slot];
const kindOf=slot=>slot==="videoAsr"?"asr":slot;
function systemModel(id){
  const entry=systemModels.find(m=>m.id===id);
  return entry&&{...entry,title:L(entry.title)};
}
const usable=id=>!!id&&(id==="auto"||!!systemModel(id)||state.installed.includes(id));
let slotNames;
localized(()=>{slotNames={chat:L("对话模型"),tts:L("合成模型"),asr:L("转写模型"),video:L("画面识别"),videoAsr:L("字幕转写"),generate:L("生成模型")};});
const voiceMac="macos-speech",voiceFish="fish-s2-pro-8bit",voiceVox="voxcpm2-4bit";
let modelNotes;
localized(()=>{modelNotes={
  [voiceMac]:L("随系统提供，支持本机已安装的声音。"),
  "qwen3-tts-06-4bit":L("九种固定音色，支持流式朗读，使用默认语速。"),
  "kokoro-82m":L("本机小模型，提供八种普通话和两种英语音色。"),
  [voiceVox]:L("可用文字描述音色和语速，输出 48 kHz 音频。"),
  [voiceFish]:L("可在文稿中加入 [laughing] 等语气标记。商用需另获授权。"),
  "whisper-tiny":L("体积最小，适合快速听写。"),
  "whisper-base":L("多语种识别，适合日常录音。"),
  "whisper-small":L("多语种识别，适合对准确度要求较高的录音。"),
  "whisper-large-v3-turbo-q5":L("多语种识别，使用 5 位量化权重。"),
  "apple-vision":L("识别中英文文字和画面标签。"),
  "apple-vision-v2":L("使用上一版中英文识别模型，保留画面标签。"),
  "fastmetal-1-3b-qad":L("8 位去噪，可根据内存调整末步精度。"),
  "fastwan-2-1-1-3b":L("16 位去噪，使用本地 MLX 引擎。")
};});
function remember(slot,id,api=false){
  const key=(api?"api:":"")+slot;
  if(!id||!ready||localChoices[key]===id)return;
  if(!api&&slot==="tts"&&current(slot)!==id){stopReading();post("stop");}
  // A later manual selection wins even if the user switches back before installation finishes.
  if(api&&apiInstall?.slot===slot)apiInstall=null;
  localChoices[key]=id;
  post("settings",{routes:{[key]:id}});
}
function selectModel(kind,id){
  if((kind==="tts"&&running(speech.task))||(kind==="asr"&&(recording||requesting||running(recognition.task)))||
     (kind==="generate"&&running(motion.task))||(kind==="chat"&&activeChat())){
    go(kind);toast(L("请在当前任务结束后切换模型"));return;
  }
  if(kind==="chat")chat.selected=id;
  if(kind==="tts"&&current("tts")!==id)clearVoice();
  remember(kind,id);
  go(kind);
}
function modelName(id){
  if(id==="auto")return L("自动选择");
  const m=modelBy(id);
  return m?m.title+(m.localOnly?"":" · "+bitsLabel(m,m.bits)):systemModel(id)?.title||id||L("准备中");
}
function modelMenu(slot,{api=false,locked=false}={}){
  const kind=kindOf(slot), selected=current(slot,api);
  const id=(api?"api-":"")+slot+"Model";
  if(!ready&&!selected)return `<span class="switchMenu"><select id="${id}" data-slot="${slot}" aria-label="${esc(slotNames[slot])}" disabled><option value="">${lastError?L("未连接"):L("连接中")}</option></select></span>`;
  const list=[...systemModels,...models].filter(m=>m.kind===kind).map(m=>m.id);
  const item=(i,installed)=>{
    const m=modelBy(i), suffix=installed?"":m?.localOnly?(" "+L("· 导入")):m?.bundled?(" "+L("· 缺失")):" · "+mb(m?.bytes);
    const title=i==="qwen3-tts-06-4bit"?L("Qwen3-TTS 0.6B · 4 位"):
      installed&&!api&&m?.id==="whisper-base"?choiceLabel(m):modelName(i);
    const note=m&&overBudget(m)?" · "+L("超出预算"):"";
    return `<option value="${esc(i)}" ${i===selected?"selected":""}>${esc(title+suffix+note)}</option>`;
  };
  const installed=list.filter(usable).map(i=>item(i,true)).join("");
  const groups=new Map();
  const rest=list.filter(i=>!usable(i));
  if(kind==="chat")rest.sort((a,b)=>bySize(modelBy(a),modelBy(b)));
  for(const i of rest){
    const label=L("下载或导入")+(kind==="chat"?" · "+vendorInfo(i).vendor:"");
    if(!groups.has(label))groups.set(label,[]);
    groups.get(label).push(item(i,false));
  }
  const extra=[...groups].map(([label,items])=>`<optgroup label="${esc(label)}">${items.join("")}</optgroup>`).join("");
  const auto=kind==="chat"?`<option value="auto" ${selected==="auto"?"selected":""}>${L("自动选择")}</option>`:"";
  return `<span class="switchMenu"><select id="${id}" data-slot="${slot}" title="${esc(modelName(selected))}" aria-label="${api?L("API 默认")+wordSpace():""}${slotNames[slot]}"
    ${locked||!ready?"disabled":""}>${auto}${installed}${extra}</select></span>`;
}
function modelField(slot,locked=false){
  const id=current(slot);
  const note=slot==="videoAsr"?L("音轨单独转写，不影响语音转写页的选择。"):
    (modelNotes[id]||L("在这台 Mac 上运行。"));
  return field(slotNames[slot],esc(slot==="videoAsr"&&!film.audio?L("已关闭音轨转写。"):note),modelMenu(slot,{locked}));
}
function modelInstall(slot){
  const id=current(slot), m=modelBy(id);
  return !ready||!m||usable(id)?"":`<div class="pendingModel">${modelRow(m)}</div>`;
}
function bindModels(redraw){
  document.querySelectorAll("select[data-slot]").forEach(select=>{
    select.onchange=()=>{
      if(select.dataset.slot==="tts")clearVoice();
      remember(select.dataset.slot,select.value);
      redraw();
      $(select.id)?.focus({preventScroll:true});
    };
  });
  refreshProgress();
}
function refreshModelControls(){
  if(route==="generate")syncMotion();
  if(route==="api")refreshPage();
  if(route==="tts"||route==="asr"||route==="video"){
    const slot=route==="video"?"videoAsr":route;
    const m=modelBy(current(slot)), box=document.querySelector(".pendingModel");
    if(box&&m&&!usable(m.id))setMarkup(box,modelRow(m));
    refreshProgress();
  }
}
