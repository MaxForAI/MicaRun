"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const key = () => crypto.randomUUID().replaceAll("-", "");
const post = (op, fields={}) => window.webkit.messageHandlers.native.postMessage({op,...fields});
const mb = b => b == null ? "—" : b > 1e9 ? (b/1e9).toFixed(2)+" GB" : Math.round(b/1e6)+" MB";
const GiB = b => b ? Math.round(b/1073741824)+" GB" : "—";
let names;
localized(()=>{names={notes:L("会议与文档"),quantize:L("本地量化"),chat:L("本地对话"),asr:L("语音转写"),tts:L("语音合成"),video:L("视频分析"),generate:L("视频生成"),models:L("模型库"),queue:L("运行状态"),settings:L("设置"),api:L("本地 API")};});
let prompts;
localized(()=>{prompts=[
  ["note",L("提炼要点"),(L("请总结下面的内容，列出三个要点。")+"\n\n")],
  ["translate",L("中英互译"),(L("请将下面的文字翻译成自然、简洁的英文，只返回译文。")+"\n\n")],
  ["pen",L("润色文案"),(L("请在保留原意的基础上润色下面的文字，使它更清晰易读。")+"\n\n")]
];});
const fresh = () => ({id:key(), history:[], draft:"", selected:current("chat")||"auto"});
let route="chat", chats=[fresh()], chat=chats[0], version="", models=[], ready=false;
let state={idle:120, preference:"balanced", pressure:"unknown", workers:{}, footprints:{}, tasks:[], installed:[]};
let jobs=[], audioPlaying="", recording="", requesting="", recordStart=0, recordedFor={}, toastTimer, lastError="";
let recognition={file:null,language:"auto",simplified:true,task:null};
let speech={text:"",voice:"auto",rate:190,fishRate:190,playback:"live",lightweight:{},task:null,styles:{},last:{}};
let running = t => t && ["pending","queued","started","stage"].includes(t.status);
let jobBy = id=>jobs.find(j=>j.id===id);
let activeChat = () => [...chat.history].reverse().find(m=>m.role==="assistant" && running(m.task))?.task;
let modelBy = id=>models.find(m=>m.id===id);
const footprint = readings => Object.values(readings).some(n=>n==null)?null:Object.values(readings).reduce((a,b)=>a+b,0);
const totalUsed = () => ready?footprint(state.footprints):null;
function toast(str) {
  $("toast").textContent=str;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>$("toast").classList.remove("show"),3200);
}
const button = (act,label,ico="",style="control",extra="") =>
    `<button type="button" class="${style}" data-action="${act}" ${extra}>${ico?icon(ico,16):""}${label}</button>`;
let pickerNames;
localized(()=>{pickerNames={
  recommendLang:L("主要语言"),recommendUse:L("模型用途"),
  interfaceLanguage:L("界面语言"),noteModel:L("对话模型"),noteDays:L("保留时间"),
  voice:L("系统声音"),voiceLanguage:L("声音语言"),presetChoice:L("我的音色"),language:L("源语言"),playback:L("播放方式"),
  vendor:L("模型厂商"),kind:L("模型用途"),support:L("安装状态"),scene:L("场景"),autoCopy:L("自动生成精度"),
  apiPreset:L("API 音色"),apiVoiceFilter:L("按模型筛选音色"),exampleKind:L("接口示例"),voiceFormat:L("音色输出格式"),
  speechFormat:L("语音输出格式"),step:L("采样间隔"),motionFormat:L("视频规格"),part:L("选取段落"),subset:L("时间线内容"),
  windowTokens:L("上下文窗口"),windowBits:L("KV 缓存精度"),windowOverflow:L("对话超限时"),
  diskQuota:L("模型存储预算"),
  idle:L("模型闲置释放"),adaptive:L("默认推理精度")
};});
const pickerName=id=>id.startsWith("scene-")?slotNames[id.slice(6)]:pickerNames[id];
const opt = (id,value,pairs) => `<select aria-label="${esc(pickerName(id)||id)}" id="${id}">${pairs.map(([v,s])=>`<option value="${esc(v)}" ${v==value?"selected":""}>${esc(s)}</option>`).join("")}</select>`;
// The registry and the first scheduler snapshot can arrive in either order.
let libraryBusy=false, awaitingState=false;
const engineError=()=>libraryBusy?L("另一个 MicaRun 正在使用此资料库。请在另一个窗口保存工作，退出该应用后重试。"):statusText(lastError);
const engineStatus=()=>engineError()||L("正在读取模型列表，加载完成后即可配置。");
function refreshCatalogSheet(){
  if(!$("dialog").open)return;
  if($("waitingReference"))showReference();
  else refreshOpenScene();
}
const libraryRetryButton=()=>libraryBusy?button("retryLibrary",L("重试"),"","control"):"";
function shell(){
  const stop=state.paused || state.releasing;
  syncWindow();
  showRecovery();
  $("banner").className="banner"+(lastError?" error":"");
  const notice=engineError() || (stop? (state.releasing?L("正在结束受管任务并核验进程状态…"):state.suspended?L("任务已暂停。继续后按需加载，下载请在模型库恢复。"):L("已暂停接单，推理进程已退出。恢复后会按需加载。")):"");
  setMarkup($("banner"),esc(notice)+libraryRetryButton());
  if(route==="chat" && $("send")) syncComposer();
  if(route==="queue") updateQueue();
  if(route==="video") movieStats();
  if(route==="generate") syncMotion();
  if(route==="tts" && $("speechStatus")) {
    const hint=speechStatus();
    if($("speechStatus").textContent!==hint)$("speechStatus").textContent=hint;
  }
  if(route==="tts" && $("speechResidency"))setText($("speechResidency"),speechResidency(speech.task));
}
function go(where) {
  if ((recording||requesting) && route!==where) { toast(L("请先结束录音"));return; }
  if(route==="notes"&&where!==route)stopNoteAudio();
  clearRefresh();
  route=where;
  document.querySelector("main").setAttribute("aria-label",names[route]);
  recent();
  $("page").innerHTML="";
  views[route]();
  if(ready && route==="models")post("refreshProfile");
  shell();
}
function newChat(){
  if(recording||requesting) return toast(L("请先结束录音"));
  composing?.blur();
  if(chat.history.length || chat.draft){
    chat=fresh();chats.unshift(chat);
  }
  go("chat");
}
function format(text){
  return esc(text).split("```").map((part,i)=>{
    if(i%2) return "<pre><code>"+part.replace(/^[\w+-]*\n/,"")+"</code></pre>";
    return part.replace(/^#{1,5} (.+)$/gm,"<strong>$1</strong>")
               .replace(/\*\*([^*\n]+)\*\*/g,"<strong>$1</strong>")
               .replace(/`([^`\n]+)`/g,"<code>$1</code>");
  }).join("");
}
function useStarterForGreeting(){
  return profile.first&&!conversationPolicy().kvBits&&!conversationPolicy().contextWindow&&chat.selected==="auto"&&state.installed.includes(starter)&&autoMember(modelBy(starter));
}
// Keep the native menu and the draft untouched when the scheduler switches
// models. Only the current thread can supply an active or previous answer.
function composerModelLabel(active){
  if(!ready||chat.selected!=="auto")return "";
  const describe=(id,bits,level)=>modelLabel(id,bits)+(level?" "+L("· 混合精度"):"");
  if(active){
    if(!active.model||active.model==="auto")return L("等待调度");
    return describe(active.model,active.bits,active.precisionLevel);
  }
  if(useStarterForGreeting())return modelLabel(starter);
  const last=chat.history.at(-1)?.task;
  if(last?.auto&&last.status==="done"&&last.model&&last.model!=="auto"&&modelBy(last.model)){
    const label=describe(last.model,last.bits,last.precisionLevel);
    return state.warm===last.model&&state.warmBits===last.bits?label:L("上次使用 {0}",label);
  }
  const choices=models.filter(m=>m.kind==="chat"&&autoMember(m)&&state.installed.includes(m.id));
  if(!choices.length)return L("暂无可用模型");
  if(choices.length===1)return modelLabel(choices[0].id);
  if(choices.some(m=>m.id===state.warm))return L("已加载 {0}",describe(state.warm,state.warmBits,state.precision?.level));
  return L("发送时选择");
}
function syncChatModels(){
  const menu=$("model");
  const choices=[["auto",L("自动选择")],...models.filter(m=>state.installed.includes(m.id)&&m.kind==="chat").map(m=>[m.id,choiceLabel(m)])];
  if(!choices.some(x=>x[0]===chat.selected)) choices.push([chat.selected,modelLabel(chat.selected)+(" "+L("· 未安装"))]);
  choices.push(["browse",L("管理更多模型…")]);
  if(choices.length!==menu.options.length||choices.some(([id,label],i)=>menu.options[i].value!==id||menu.options[i].text!==label))
    menu.replaceChildren(...choices.map(([id,label])=>new Option(label,id)));
  if(menu.value!==chat.selected)menu.value=chat.selected;
  const title=menu.selectedOptions[0]?.text||L("对话模型");
  if(menu.title!==title)menu.title=title;
  // Reserve room for source precision and memory warnings in every language.
  const model=modelBy(chat.selected);
  menu.parentElement.classList.toggle("detailed",!!model&&(multipleSources(model)||overBudget(model)||model.format==="GGUF"));
}
function resizeDraft(){
  const input=$("input");
  if(!input||input===composing)return;
  if(input.clientHeight===54&&input.scrollHeight<=54)return;
  const top=input.scrollTop;
  input.style.height="auto";
  input.style.height=Math.min(160,Math.max(input.scrollHeight,54))+"px";
  if(top)input.scrollTop=top;
}
window.addEventListener("resize",resizeDraft);
function setDraft(text){
  chat.draft=text;
  $("input").value=text;
  resizeDraft();
  syncComposer();
}
function chatView(){
  $("page").innerHTML=`<div class="conversation" id="conversation"><div id="messages" class="inner"></div></div>
   <div class="composewrap inner"><div class="composer">
     <textarea id="input" rows="2" maxlength="16000" placeholder="${L("输入消息…")}" aria-label="${L("消息")}"></textarea>
     <div class="row"><div class="model-select">${icon("models",16)}<select id="model" aria-label="${L("对话模型")}"></select></div>
     <span id="chatModelInfo" role="status" aria-live="polite" aria-atomic="true"></span><div class="spacer"></div>
     ${button("inferenceSheet","","quantize","mini",`id="chatInference" title="${L("对话推理")}" aria-label="${L("对话推理")}"`)}
     <small id="dictation" role="status"></small><button id="pushTalk" class="holdTalk" aria-label="${L("按住说话，松开发送")}">${L("按住说话")}</button>${button("dictate","","mic","iconbutton",("id=\"mic\" title=\""+L("录音转文字")+"\" aria-label=\""+L("录音转文字")+"\""))}${button("send","","send","send",("id=\"send\" aria-label=\""+L("发送")+"\" disabled"))}</div>
   </div><div class="privacy">${icon("lock",12)}${chatPrivacy()}</div></div>`;
  syncChatModels();
  const input=$("input"),owner=chat;
  input.value=chat.draft;
  resizeDraft();
  input.addEventListener("compositionstart",syncComposer);
  const commit=e=>{
    if(e.isComposing||input===composing||!input.isConnected||chat!==owner)return;
    chat.draft=input.value;
    resizeDraft();
    syncComposer();
  };
  input.addEventListener("input",commit);
  input.addEventListener("compositionend",commit);
  input.onkeydown=e=>{if(submitKey(e)&&!activeChat())sendChat();};
  $("model").onchange=()=>{
    if($("model").value==="browse")return go("models");
    chat.selected=$("model").value;syncChatModels();remember("chat",chat.selected);renderProfile();syncComposer();
  };
  bindTalk();
  drawHistory();
  $("input").focus();
}
function drawHistory(){
  if (route!=="chat")return;
  const empty=!chat.history.length;
  $("conversation").classList.toggle("empty",empty);
  $("messages").innerHTML=empty?`<div class="welcome">
      <p><img class="welcomeMark" src="mark.svg" width="30" height="30" alt=""><strong>MicaRun</strong></p>
      <h2>${L("今天想聊点什么？")}</h2>
      <div id="recommend" aria-live="polite"></div>
      <div class="prompts" id="quickStart"></div></div>`:
      chat.history.map((m,i)=>m.role==="user"?`<div class="user"><div>${esc(m.text)}</div></div>`:
       `<div class="assistant" id="message-${m.task.id}"><img src="mark.svg" width="26" height="26" alt="MicaRun"><div class="answer">${answer(m.task,i)}</div></div>`).join("");
  renderProfile();
  if(!ready)for(const b of $("messages").querySelectorAll('[data-action="readReply"]'))setDisabled(b,true);
  $("conversation").scrollTop=$("conversation").scrollHeight;
  syncComposer();
}
function answer(t,i){
  let status=statusText(t.error || (t.status==="cancelled"?L("本次生成已取消"):t.label));
  if(t.status==="done"){
    const system=t.engine==="foundation"||t.diagnostics?.rateScope==="endToEnd";
    const name=system?modelBy(t.model)?.title||engineName("foundation"):modelLabel(t.model,t.bits);
    const speed=Number.isFinite(t.tps)?Math.round(100*t.tps)/100:"—";
    status=`${name} · ${t.estimatedTokens?"≈":""}${t.tokens} tokens · ${system?L("端到端")+" ":""}${speed} ${L("tok/s · 首字")} ${t.diagnostics?.firstTextMs??t.visibleMs??"—"} ms${t.finish==="length"?(" "+L("· 已达输出上限")):""}`+
    (t.prefixTokens?" · "+(t.cacheSource==="ssd"?L("SSD 复用 {0} tokens",t.prefixTokens):L("内存复用 {0} tokens",t.prefixTokens)):"");
  }
  if(t.archived)status=L("已恢复的上下文");
  if(t.status==="done" && t.precisionLevel)status+=modelBy(t.model)?.localOnly?(t.precisionLevel===2?(" "+L("· 极简档")):(" "+L("· 轻量档"))):(" "+L("· 混合精度"));
  if(t.status==="done" && t.reloads?.length)status+=(" "+L("· 已从")+" ")+t.reloads[0].beforeBits+(" "+L("位切换"));
  if(t.status==="done" && t.transitions?.length) status+=(" "+L("· 动态精度")+" ")+t.transitions.length+(" "+L("次"));
  const kvChange=t.status==="done" && t.diagnostics?.kvBeforeBits;
  if(kvChange)status+=` · KV ${kvChange} → ${t.diagnostics.kvBits} bit`;
  if(t.status==="done" && t.resumed && (!kvChange || t.resumed>1)) status+=(" "+L("· 已恢复")+" ")+t.resumed+(" "+L("次"));
  if(t.compacted)status+=" · "+L("已摘录 {0} 轮对话",t.compactedTurns);
  const aside=running(t)&&!t.utterance&&t.engine!=="foundation"&&!modelBy(t.model)?.system?(t.background?("<small>"+L("后台")+"</small>"):button("asideChat",L("转到后台"),"","flat link",'data-id="'+t.id+("\" title=\""+L("允许前台语音提问优先处理")+"\""))):"";
  const archive=ready&&t.status==="done"&&t.text?button("chatToNotes","","note","mini",`data-i="${i}" title="${L("将对话整理到资料库")}" aria-label="${L("将对话整理到资料库")}"`):"";
  const reason=t.choice&&t.auto?`<div class="reason">${esc(statusText(t.choice))}</div>`:"";
  return `<div class="copytext">${format(t.text||"")}${running(t)?'<span class="cursor"></span>':""}</div>
    <div class="answerfoot">${aside}<small>${esc(status||L("等待调度"))}</small><span class="replyTools">${metricsButton(t)}${!running(t)&&t.text?button("copyReply","","copy","mini",'data-i="'+i+("\" title=\""+L("复制回答")+"\""))+button("readReply","","volume","mini",'data-i="'+i+("\" title=\""+L("直接朗读（再次点击停止）")+"\""))+button("editReply","","pen","mini",'data-i="'+i+("\" title=\""+L("转到语音合成，编辑或导出")+"\"")):""}${archive}</span></div>${reason}`;
}
function updateAnswer(t){
  if(route!=="chat" || !$("message-"+t.id))return;
  const area=$("conversation"), nearEnd=area.scrollHeight-area.clientHeight-area.scrollTop<90;
  $("message-"+t.id).querySelector(".answer").innerHTML=answer(t,chat.history.findIndex(m=>m.task===t));
  if(!ready){
    const read=$("message-"+t.id).querySelector('[data-action="readReply"]');
    if(read)setDisabled(read,true);
  }
  if(nearEnd) area.scrollTop=area.scrollHeight;
  syncComposer();
}
function syncComposer(){
  const active=activeChat(), busy=!!(recording||requesting);
  const send=$("send"),mic=$("mic");
  const unavailable=chat.selected!=="auto"&&!state.installed.includes(chat.selected);
  setDisabled(send,!active&&(!ready||state.paused||busy||unavailable||composing===$("input")||!chat.draft.trim()));
  setMarkup(send,icon(active?"stop":"send",20));
  const label=active?L("停止生成"):unavailable?L("模型不可用，请在菜单中重新选择"):L("发送");
  if(!send.title||send.getAttribute("aria-label")!==label){
    send.title=active||unavailable?label:L("发送 ↵");
    send.setAttribute("aria-label",label);
  }
  mic.classList.toggle("recording",busy);
  setDisabled(mic,!ready||state.paused||requesting||holding);
  setMarkup(mic,icon(busy?"stop":"mic",19));
  const hasASR=usable(current("asr"));
  const hint=hasASR?L("输入消息，或点击麦克风说话…"):L("输入消息…");
  const input=$("input");
  if(input.placeholder!==hint&&composing!==input)input.placeholder=hint;
  const micLabel=busy?L("结束录音"):hasASR?L("录音转文字"):L("设置语音输入…");
  if(mic.title!==micLabel){mic.title=micLabel;mic.setAttribute("aria-label",micLabel);}
  setDisabled($("model"),!ready||active);
  setDisabled($("chatInference"),!!active||!ready);
  const options=conversationPolicy();
  $("chatInference").classList.toggle("custom",!!(options.kvBits||options.contextWindow||options.overflow==="compact"));
  const info=$("chatModelInfo"),detail=composerModelLabel(active);
  if(info.textContent!==detail){
    info.textContent=detail;
    info.title=detail;
  }
  if(!busy&&!turn&&!reading)setText($("dictation"),jobs.some(t=>t.dictate===chat&&running(t))?L("正在转写…"):"");
  syncTalk();
}
function sendChat(){
  const a=activeChat();
  if(a){post("cancel",{id:a.id});return;}
  if(!ready||$("send").disabled||composing===$("input"))return;
  submitQuestion(chat.draft.trim(),false);
}
function submitQuestion(text,utterance){
  const messages=[];
  for(let i=0;i<chat.history.length;i+=2){
    const t=chat.history[i+1]?.task;
    if(t?.status==="done" && t.text){
      messages.push({role:"user",content:chat.history[i].text},{role:"assistant",content:t.text});
    }
  }
  messages.push({role:"user",content:text});
  const first=useStarterForGreeting();
  const policy=conversationPolicy();
  const task=submit("chat",{messages,maxTokens:Math.min(768,(policy.contextWindow||4096)/2),temperature:.4,
    model:first?starter:chat.selected,voiceTurn:utterance,...policy},
    {greeting:profile.first,auto:chat.selected==="auto",utterance});
  chat.history.push({role:"user",text},{role:"assistant",task});
  setDraft("");
  drawHistory();recent();$("input").focus();
  return task;
}
function submit(kind,args,ext={},background=false) {
  // A file callback or deferred voice turn can outlive the engine.
  if(!ready)return {id:key(),kind,model:args.model,...ext,status:"failed",text:"",error:engineStatus()};
  const job={id:key(),kind,model:args.model,status:"pending",text:"",label:"等待调度",time:new Date().toLocaleTimeString(languageTag(),{hour12:false}),...ext};
  jobs.unshift(job);
  if(jobs.length>150) jobs=jobs.filter((j,i)=>i<100||running(j));
  post("submit",{id:job.id,kind,args,background,persist:!job.note&&!job.dictate&&!job.direct&&!job.spoken&&!job.utterance&&!job.preview,...(kind==="tts"&&args.stream?{smooth:speech.playback==="smooth"}:{})});
  return job;
}
function panel(body) { $("page").innerHTML='<div class="scroll"><div class="inner panels">'+body+'</div></div>'; }
function field(title,desc,tool) {
  return `<div class="field"><div><strong>${title}</strong><p>${desc}</p></div>${tool}</div>`;
}
function detailBar(title,desc) {return `<div class="heading"><h2>${title}</h2><p>${desc}</p></div>`;}
function recordButton(){
  if(requesting) return button("record",L("等待授权…"),"mic","control","disabled");
  if(recording) return button("record",(L("结束录音")+" <span id=\"recordTimer\"></span>"),"stop","control danger");
  return button("record",L("开始录音"),"mic","control",!ready||state.paused||!usable(current("asr"))?"disabled":"");
}
function transcribe(){
  const r=recognition, a=r.task, busy=running(a);
  panel(detailBar(L("录音或导入音频"),busy?L("可随时回到对话按住说话。转写会先让行，再从上一段继续。"):L("在本机识别语音。对话中的听写也会使用这里选好的模型。"))+`
   <section class="box controls modelPanel">${modelField("asr",busy||recording||requesting)}${modelInstall("asr")}</section>
   <div class="box voicebox"><div class="audioicon">${icon("asr",30)}</div>
      <h3>${recording?L("正在录音…"):esc(r.file?.name||L("选择一段音频"))}</h3>
      <p>${recording?L("结束后自动转写，最长录制 2 小时"):L("WAV、MP3、M4A 等系统支持的音频 · 最长 2 小时")}</p>
      <div class="center">${!recording?button("pick",r.file?L("更换文件"):L("选择文件"),"folder","primary",busy?"disabled":""):""}${!busy?recordButton():""}</div>
   </div>
   <div class="row audioform"><label>${L("源语言")} ${opt("language",r.language,[["auto",L("自动检测")],["zh",L("中文")],["en",L("英语")],["ja",L("日语")],["ko",L("韩语")],["es",L("西班牙语")],["fr",L("法语")],["de",L("德语")]])}</label>
      <label><input type="checkbox" id="simplified" ${r.simplified?"checked":""}> ${L("转为简体中文")}</label>
      <div class="spacer"></div>
      ${busy?button("cancel",L("取消转写"),"stop","control",'data-id="'+a.id+'"'):button("transcribe",L("开始转写"),"asr","primary",!ready||!r.file?.id||recording||requesting||state.paused||!usable(current("asr"))?"disabled":"")}
   </div>
   ${a?.noteKey&&notebook.items.some(n=>n.key===a.noteKey)?`<section class="box controls">${field(L("会议纪要"),L("回听原文，核对要点和待办。保存后可在本机继续查看。"),button("viewNote",L("查看会议纪要"),"note","control",'data-key="'+a.noteKey+'"'))}</section>`:""}
   <div class="box result"><div class="row"><strong>${L("转写结果")}</strong>${a?.bits?`<small>${esc(modelLabel(a.model,a.bits))}</small>`:""}<div class="spacer"></div>${a?.text?`<div class="resultActions">${button("copyAsr",L("复制"),"copy","flat")}${button("asrSRT",L("导出 SRT"),"download","flat")}${button("askAsr",L("发到对话"),"chat","flat")}</div>`:""}</div>
     <div class="copytext ${a?.text?"":"muted"}">${esc(a?.text||statusText(a?.error)||(busy?statusText(a.label):a?.status==="cancelled"?L("已取消"):L("识别完成后，文字会显示在这里。")))}</div>
   </div>`);
  bindModels(transcribe);
  const syncLanguage=()=>{
    const enabled=["auto","zh"].includes(r.language);
    $("simplified").disabled=!enabled;
    $("simplified").checked=enabled&&r.simplified;
  };
  $("language").onchange=e=>{r.language=e.target.value;syncLanguage();};
  syncLanguage();
  $("simplified").onchange=e=>r.simplified=e.target.checked;
}
function runASR(){
  if(!ready||state.paused||!recognition.file?.id||running(recognition.task))return;
  if(!usable(current("asr")))return transcribe();
  recognition.task=submit("asr",{model:current("asr"),file:recognition.file.id,noteTitle:recognition.file.name||L("会议录音"),language:recognition.language,simplified:recognition.simplified});
  if(route==="asr")transcribe();
}
function speechView(){
  const s=speech,id=current("tts"),mac=id===voiceMac,fish=id===voiceFish;
  if(!running(s.task)&&s.task?.model!==id)s.task=s.last[id]||null;
  const busy=!!running(s.task), style=s.styles[id]||"";
  const kokoro=id===voiceKokoro,qwen=id===voiceQwen;
  const voice=mac||kokoro||qwen?voiceControl(id):
    `<label class="voiceStyle">${L("声音描述")} <small>${L("选填")}</small><input id="instructions" type="text" maxlength="200"
      placeholder="${fish?L("例如，像在播客里讲故事，语气轻松"):L("例如，温柔的女声，语速稍慢，像在读睡前故事")}" value="${esc(style)}"></label>`;
  const rate=mac?s.rate:kokoro?s.kokoroRate||190:s.fishRate;
  const speed=id===voiceVox||qwen?"":field(L("朗读速度"),mac?L("建议先使用默认语速试听。"):kokoro?L("改变朗读节奏，1 × 为原速。"):L("调整速度会同时改变音高。"),
    `<label class="row"><input id="rate" aria-label="${L("朗读速度")}" type="range" min="${mac?100:105}" max="310" step="5" value="${rate}"><small id="rateLabel"></small></label>`);
  const playback=mac?"":`<label class="liveChoice"><span class="playbackLabel">${L("播放方式")}</span>${opt("playback",s.playback,[["live",L("边生成边播放")],["smooth",L("先缓冲再播放")],["wav",L("仅生成 WAV")]])}</label>`;
  const liteHint=fish?L("在内存中将主要计算层转成 4 位，不改动文件。首次转换要稍等，音色可能变化。"):
    L("将扩散采样从 10 步降至 6 步，节省计算。音色和停顿可能变化。");
  const lite=mac||kokoro||qwen?"":`<label class="liveChoice" title="${esc(liteHint)}"><input id="voiceLite" type="checkbox" ${s.lightweight[id]?"checked":""}>${L("轻量推理")}</label>`;
  const hint=mac?L("试听内置声音，或保存为常用音色，在对话中直接朗读。"):L("流式播放时也会保留完整 WAV。如果声音断续，可选「先缓冲再播放」。");
  // Keep the same textarea, native undo history and selection when only
  // the model, voice list, or availability changes.
  if(!$("script")){
    panel(detailBar(L("朗读文稿"),'<span id="voiceHint"></span>')+`
      <section class="box controls modelPanel" id="speechModel"></section>
      <div class="box script"><textarea id="script" placeholder="${L("输入要朗读的文字…")}" aria-label="${L("朗读内容")}" maxlength="5000"></textarea>
        <div class="row" id="speechTools"></div></div>
      <div class="box controls" id="speechSettings"></div>
      <div id="speakActions" role="status"></div>`);
    $("script").oninput=e=>{s.text=e.target.value;syncSpeech();};
  }
  setText($("voiceHint"),!mac&&s.lightweight[id]?liteHint:hint);
  setMarkup($("speechModel"),modelField("tts",busy)+modelInstall("tts"));
  $("script").parentElement.classList.toggle("neural",!mac);
  if($("script")!==composing&&$("script").value!==s.text)$("script").value=s.text;
  setMarkup($("speechTools"),button("example",L("填入示例"),"pen","flat")+
    '<div class="spacer"></div>'+lite+playback+'<small id="count"></small>');
  setMarkup($("speechSettings"),voiceBar(id,busy)+voice+speed);
  bindModels(speechView);
  bindVoices(id,busy);
  if($("voiceLite"))$("voiceLite").onchange=e=>{
    s.lightweight[id]=e.target.checked;
    $("voiceHint").textContent=s.lightweight[id]?liteHint:hint;
    syncSpeech();
  };
  if($("playback"))$("playback").onchange=e=>s.playback=e.target.value;
  if($("instructions"))$("instructions").oninput=e=>s.styles[id]=e.target.value;
  if($("rate")){
    const setRate=()=>{
      const v=Number($("rate").value);
      if(mac)s.rate=v;else if(kokoro)s.kokoroRate=v;else s.fishRate=v;
      $("rateLabel").textContent=mac?v+(" "+L("字/分钟")):(v/190).toFixed(2)+" ×";
    };
    $("rate").oninput=setRate;setRate();
  }
  syncSpeech();
}
function startSpeech(){
  const id=current("tts"),s=speech;
  if(!ready||running(s.task)||!usable(id)||!s.text.trim()||state.paused)return;
  const params=speechParams(id);
  stopReading();post("stop");
  const stream=id!==voiceMac&&s.playback!=="wav";
  s.task=submit("tts",{model:id,text:s.text,stream,...params},{stream,requestedAt:performance.now()});
  syncSpeech();
}
function speechWaiting(t,live){
  const seconds=Math.floor((performance.now()-(t.requeuedAt??t.requestedAt))/1000);
  const elapsed=seconds>0?(L("已等")+" ")+seconds+(" "+L("秒 ·")+" "):"";
  const memory=live.stage.includes("内存")||state.pressure==="critical";
  if(live.resumed){
    const saved=live.audioSeconds>0?(L("已保留")+" ")+live.audioSeconds.toFixed(1)+(" "+L("秒音频 ·")+" "):"";
    return saved+elapsed+(live.stage==="等待内存稳定"?L("内存稳定后自动继续"):
      memory?L("内存充足后自动继续"):statusText(live.stage)+L("，稍后自动继续"));
  }
  const reserve=memory&&t.model!==voiceMac?packInfo(t.model).reservations?.[modelBy(t.model)?.bits]:0;
  const detail=reserve&&state.available!=null&&state.available<reserve?
    (" "+L("· 预计需要")+" ")+mb(reserve)+(L("，整机可用约")+" ")+mb(state.available):"";
  return elapsed+statusText(live.stage)+detail;
}
function speechStatus(){
  const t=speech.task,id=current("tts");
  if(running(t)){
    const live=state.tasks.find(row=>row.id===t.id);
    if(live&&!live.running)return speechWaiting(t,live);
    const phase=t.live?.phase;
    const label=({playing:L("正在播放"),paused:L("播放进度已保留"),buffering:L("正在缓冲"),stopped:L("已停止播放"),
      unavailable:L("无法播放，正在生成 WAV")})[phase]||statusText(t.label);
    const seconds=live?.audioSeconds||0;
    if(seconds>0)return label+(" "+L("· 已生成")+" ")+seconds.toFixed(1)+(" "+L("秒音频"));
    const elapsed=performance.now()-t.requestedAt;
    if(t.setup&&!t.resumed){
      const generating=Math.floor((elapsed-t.setup.beforeGenerateMs)/1000);
      if(generating>0)return label+(" "+L("· 已推理")+" ")+generating+(" "+L("秒"));
    }
    return elapsed>=1000?label+(" "+L("· 已用")+" ")+Math.floor(elapsed/1000)+(" "+L("秒")):label;
  }
  if(t?.error)return statusText(t.error);
  if(state.paused||!usable(id))return "";
  if(state.pressure==="critical")return L("内存压力过高，任务会先排队。");
  if(id===voiceMac)return "";
  if(state.warmVoice===voiceFish&&id===voiceFish&&!!speech.lightweight[id]!==state.voiceLightweight)
    return L("更改推理模式后，下次合成将重新加载模型");
  if(state.warmVoice===id)return L("模型已就绪，可直接合成下一句");
  const reserve=packInfo(id).reservations?.[modelBy(id)?.bits];
  if(reserve>state.cap)return L("模型超出本机内存预算，请选择较小的模型。");
  if(state.pressure==="warning")return L("内存紧张，当前模型需要排队。可切换到系统语音。");
  return reserve?L("预计需要 {0} 内存",mb(reserve)):"";
}
function speechResidency(t){
  if(!t?.stream||t.status!=="done")return "";
  if(state.warmVoice===t.model){
    if(t.model===voiceFish&&!!speech.lightweight[t.model]!==state.voiceLightweight)
      return L("更改推理模式后，下次合成将重新加载模型。");
    const left=Math.max(0,state.voiceIdle-state.voiceIdleFor);
    return left?(L("模型可复用，继续闲置约")+" ")+left+(" "+L("秒后释放。")):L("正在释放模型。");
  }
  if(state.workers.tts)return "";
  if(!state.idle)return L("已按设置释放模型。");
  if(["warning","critical"].includes(state.pressure))return L("当前内存紧张，模型未驻留。");
  return L("模型已释放，下次合成需要重新加载。");
}
function speechTiming(t){
  const timing=t?.timing||t?.setup, live=t?.live;
  if(!timing&&!live?.firstPacketMs)return "";
  const sec=ms=>(ms/1000).toFixed(2)+(" "+L("秒")), stats=[];
  if(timing){
    if(timing.lightweight)stats.push(t.model===voiceFish?L("轻量 · 混合 4 位"):L("轻量 · 6 步"));
    if(timing.queueMs>=50)stats.push((t.resumed?(L("累计排队")+" "):(L("排队")+" "))+sec(timing.queueMs));
    if(t.resumed)stats.push((L("恢复")+" ")+t.resumed+(" "+L("次")));
    else if(timing.warm)stats.push(L("已复用模型"));
    else stats.push((L("启动与加载")+" ")+sec(timing.setupMs));
  }
  if(live?.firstPacketMs||timing?.firstAudioMs)stats.push((L("首段")+" ")+sec(live?.firstPacketMs||timing.firstAudioMs));
  if(live?.firstRenderMs)stats.push((L("开始播放")+" ")+sec(live.firstRenderMs));
  if(timing?.generationMs)stats.push((t.resumed?(L("累计推理")+" "):(L("推理")+" "))+sec(timing.generationMs));
  if(timing?.totalMs)stats.push((L("总耗时")+" ")+sec(timing.totalMs));
  if(live?.stalls)stats.push((L("等待缓冲")+" ")+live.stalls+(" "+L("次")));
  const summary=stats.map(s=>'<span>'+esc(s)+'</span>').join("");
  if(!timing)return '<div class="speechTimes">'+summary+'</div>';
  const detail=[];
  if(t.resumed){
    if(timing.preparationMs!=null)detail.push((L("累计启动与加载")+" ")+sec(timing.preparationMs));
    detail.push(L("恢复时只重算未完成的段落，已发送的音频不会重复播放"));
  }else if(!timing.warm){
    detail.push(timing.verifiedCache?L("沿用校验结果"):(L("校验")+" ")+sec(timing.verifyMs));
    detail.push((L("启动进程")+" ")+sec(timing.processMs),(L("导入组件")+" ")+sec(timing.importsMs),(L("加载权重")+" ")+sec(timing.weightsMs));
    if(timing.conversionMs)detail.push((L("内存量化")+" ")+sec(timing.conversionMs));
  }else detail.push(L("本轮使用已加载的模型"));
  if(timing.generationMs){
    const speed=t.duration*1000/timing.generationMs;
    detail.push((L("每秒生成")+" ")+speed.toFixed(2)+(" "+L("秒音频")));
  }
  const info=timing.warm||timing.verifiedCache||t.resumed?"":L("校验和启动同时进行，耗时有重叠。");
  return `<details class="speechDetail" id="speechDetail" ${$("speechDetail")?.open?"open":""}>
    <summary><span class="speechTimes">${summary}</span><span class="timingLink">${L("详情")}${icon("right",12)}</span></summary>
    <p>${esc(detail.join(" · "))}</p><small>${info}${t.stream?L("首段与开始播放从点击合成起算。"):""}<span id="speechResidency" aria-live="off">${esc(speechResidency(t))}</span></small>
    </details>`;
}
function livePlaying(t){return ["starting","playing","buffering","paused"].includes(t?.live?.phase);}
function syncSpeech(){
  if(route!=="tts"||!$("speakActions"))return;
  const t=speech.task,busy=!!running(t),done=t?.status==="done",id=current("tts");
  setText($("count"),speech.text.length+" / 5000");
  for(const n of ["presetChoice","ttsModel","rate","voice","voiceLanguage","instructions","playback","voiceLite"])if($(n))setDisabled($(n),busy||!ready);
  const refresh=document.querySelector('[data-action="refreshVoices"]');
  if(refresh)setDisabled(refresh,!ready);
  for(const name of ["tryVoice","saveVoice","compareVoices"]){
    const control=document.querySelector('[data-action="'+name+'"]');
    if(control)setDisabled(control,busy||!ready||!hasVoice(speechParams(id))||(state.paused&&name!=="saveVoice"));
  }
  const previewing=livePlaying(t)||audioPlaying===t?.id;
  const output=done?`<span class="done">${icon("check",16)}${esc(voiceResultName(t.voice))} · ${t.duration.toFixed(1)} ${L("秒")}${t.sampleRate?" · "+t.sampleRate/1000+" kHz":""}</span>
    ${button("preview",previewing?L("停止播放"):L("试听"),previewing?"stop":"play","control")}
    ${button("export",L("保存 WAV"),"download","control")}`:`<small id="speechStatus">${esc(speechStatus())}</small>`;
  const action=busy?(livePlaying(t)?button("stopLive",L("停止播放"),"stop","control"):"")+
    button("cancel",L("取消生成"),"","control",'data-id="'+t.id+'"'):
    button("speak",L("合成语音"),"tts","primary",!hasVoice(speechParams(id))||!speech.text.trim()||!ready||state.paused?"disabled":"");
  setMarkup($("speakActions"),`<div class="row">${output}<div class="spacer"></div>${action}</div>${speechTiming(t)}`);
}
function preferences(){
  for(const control of $("page").querySelectorAll('#conserve,#idle,#adaptive,#keepTasks,#ssdCache,[data-action="clearCache"]'))
    setDisabled(control,!ready);
  if($("conserve"))$("conserve").onchange=e=>post("settings",{conserve:e.target.checked});
  if($("adaptive")) $("adaptive").onchange=e=>post("settings",{adaptive:e.target.value!=="off",deep:e.target.value==="deep"});

  if($("idle")) $("idle").onchange=e=>post("settings",{idle:Number(e.target.value)});
}
function chatPrivacy(){
  if(state.ssdCache)return L("仅在本机处理 · 已启用 SSD 对话缓存");
  return state.keepTasks===false?L("只在本机处理 · 退出应用后清空对话"):L("仅在本机处理 · 只暂存未完成任务的上下文");
}
function settingsView(){
  panel(("<div class=\"heading\"><h2>"+L("通用")+"</h2></div><div class=\"box controls\">")+languageField()+
    ("</div><h3 class=\"sectionTitle\">"+L("软件更新")+"</h3>")+updateBox()+("<h3 class=\"sectionTitle\">"+L("推理与内存")+"</h3><div class=\"box controls\">")+
    field(L("模型闲置释放"),L("文本模型按此时间卸载。流式语音最多保留 30 秒，内存紧张时提前卸载。选择「每次用完」可关闭复用。"),opt("idle",state.idle,[[0,L("每次用完")],[30,L("30 秒")],[120,L("2 分钟")],[300,L("5 分钟")],[900,L("15 分钟")]]))+
    field(L("默认模型策略"),policyNote(),prefs())+
    field(L("默认推理精度"),L("单独设置优先。Auto 可按内存调整精度。优先省内存时可能使用 3 位副本，回答质量会下降。"),opt("adaptive",state.adaptive===false?"off":state.deep?"deep":"on",[["on",L("Auto · 均衡")],["deep",L("Auto · 优先省内存")],["off",L("原始精度")]]))+
    field(L("单独设置精度"),L("在模型库中选择固定精度，或为 Auto 生成轻量副本。"),button("openModels",L("模型库"),"models"))+
    field(L("内存预算"),state.asrReserve?(L("为前台语音识别预留")+" ")+mb(state.asrReserve)+L("，随转写模型调整。"):L("按当前任务和系统可用内存分配。"),'<b>'+memorySize(ready?state.cap:null)+'</b>')+
    ("</div><h3 class=\"sectionTitle\">"+L("数据与隐私")+"</h3><div class=\"box controls\">")+
    field(L("本机存储"),L("查看模型与任务占用，设置模型预算或清理下载分片。"),button("openStorage",L("管理存储空间"),"","control",ready?"":"disabled"))+
    field(L("保留未完成的任务"),L("在本机暂存任务输入、所需录音和进度。完成或取消后删除。更改仅影响新任务，旧进度可在运行状态中删除。"),
      '<input aria-label="'+esc(L("保留未完成的任务"))+'" id="keepTasks" type="checkbox" '+(state.keepTasks===false?"":"checked")+'>')+
    field(L("SSD 对话缓存"),L("卸载模型后可复用长对话的开头。缓存可能包含敏感信息，未单独加密。上限 512 MiB，24 小时后失效。关闭后不再写入新对话。"),
      '<input aria-label="'+esc(L("SSD 对话缓存"))+'" id="ssdCache" type="checkbox" '+(state.ssdCache?"checked":"")+'>')+
    field(L("本机缓存"),'<span id="cacheUsage">—</span>',button("clearCache",L("清空缓存")))+
    field(L("退出应用时"),L("清除普通对话和临时媒体。SSD 缓存、保留的未完成任务和已保存的作业可单独清理。"),"")+
    ("</div><h3 class=\"sectionTitle\">"+L("关于")+"</h3><div class=\"box controls\">")+
    field("MicaRun "+esc(version),(software.edition==="preview"?L("本地预览版"):models.filter(m=>!m.localOnly&&!m.optional).every(m=>m.bundled)?L("多模型离线版"):L("轻量版"))+" · Apple Silicon · Apache 2.0",button("licenses",L("第三方声明"),"folder"))+'</div>');
  $("keepTasks").onchange=e=>post("settings",{keepTasks:e.target.checked});
  $("ssdCache").onchange=e=>post("settings",{ssdCache:e.target.checked});
  if(ready)post("cacheStatus");
  $("interfaceLanguage").onchange=e=>post("language",{choice:e.target.value});
  preferences();
}
let externalApps=null;
function showObservers(){
  if(!$("observers"))return;
  const connected=externalApps?.length;
  const tool='<div class="row model-actions">'+(connected?button("disconnect",L("断开查看"),"","flat"):"")+
    button("observe",L("查看已授权应用"),"refresh")+'</div>';
  const hint=externalApps&&!connected?L("请先在使用 MicaRunKit 的应用里允许查看状态。"):
    L("仅查看已授权的资源用量。断开连接后，其他应用的任务会继续。");
  const rows=(externalApps||[]).map(item=>{
    const active=item.model?esc(modelLabel(item.model,item.bits)||item.model):L("按需加载");
    const usage=(item.clients||[]).map(client=>{
      const name=client.name===item.name?L("启动应用"):client.name;
      const summary=L("运行 {0} · 排队 {1}/{2} · 已完成 {3}",client.active,client.queued,client.maxQueued,client.done);
      const reserved=client.limit?L("预留 {0} / 上限 {1}",diskSize(client.reserved),diskSize(client.limit)):
        L("预留 {0}",diskSize(client.reserved));
      return field(esc(name),esc(summary)+(client.outputTokens?" · "+client.outputTokens+" tokens":""),
        '<small class="clientQuota">'+esc(reserved)+'</small>');
    }).join("");
    return field(esc(item.name)+" <small>MicaRunKit "+esc(item.version)+"</small>",
      active+" · "+esc(L("{0} 个任务 · {1} 个进程",item.active,item.workers)),esc(mb(item.footprint)))+usage;
  }).join("");
  setMarkup($("observers"),field(L("其他应用的运行状态"),hint,tool)+rows);
}
function queue(){
  panel(detailBar(L("内存与进程"),L("显示本应用管理的推理进程。整机可用量会随其他应用变化。"))+
  ("<div id=\"savedWork\"></div><div id=\"statistics\"></div><h3 class=\"sectionTitle\">"+L("本次任务")+"</h3><div id=\"joblist\" class=\"box controls\"></div><div class=\"box controls\" id=\"observers\"></div>"));
  showObservers();
  updateQueue();
}
function updateQueue(){
  if(!$("statistics"))return;
  const r=state.receipt;
  const precision=state.precision;
  const showChange=e=>{
    if(e.event==="handoff"&&e.cachedTokens&&!e.cursor)return L("暂存 {0} 个输入 token",e.cachedTokens);
    if(e.event==="handoff")return (L("后台对话已让行 · 保留")+" ")+e.cursor+(" "+L("个 token，复用已加载的权重"));
    if(e.event==="reload")return `${L("对话精度")} ${e.beforeBits} → ${e.afterBits} ${L("位 · 保留")} ${e.cursor} ${L("个 token")}`;
    if(e.event==="precision"){
      const delta=e.before-e.after;
      if(e.scope==="video")return (L("视频去噪第 3 步 · 16 层前馈 8 → 6 位 · 张量减少")+" ")+mb(delta)+" · "+e.elapsedMs+" ms";
      const layers=e.scope==="experts"?L("专家补偿位"):e.layers.length+(" "+L("层前馈权重"));
      return (e.level?layers+(L("降至")+" ")+e.bits+(" "+L("位上限")):L("已恢复原始权重"))+
        (" "+L("· 张量"))+(delta>0?(L("减少")+" "):(L("增加")+" "))+mb(Math.abs(delta))+" · "+e.elapsedMs+" ms";
    }
    const unit={video:(" "+L("帧")),chat:(" "+L("个 token")),generate:(" "+L("个保存点")),tts:(" "+L("段语音"))}[e.kind];
    return (names[e.kind]||e.kind)+(e.event==="yield"?L("已退出让出内存"):L("已恢复"))+
       (unit?" · "+e.cursor+unit:"");
  };
  const pressure={unknown:L("未报告压力"),normal:L("压力正常"),warning:L("内存紧张"),critical:L("压力过高")}[state.pressure];
  const stat=(l,v,desc)=>`<div class="box stat"><small>${l}</small><b>${v}</b><small>${desc}</small></div>`;
  let stats=`<div class="grid">
     ${stat(L("工作进程占用"),mb(totalUsed()),(L("预算")+" ")+memorySize(state.cap))}
     ${stat(L("整机可用估算"),mb(state.available),pressure)}
     ${stat(L("推理进程"),String(Object.keys(state.workers).length),state.tasks.length?state.tasks.length+(" "+L("项任务")):(state.warm||state.warmVoice)?L("空闲，等待卸载"):L("按需加载"))}
    </div>${workerDetails()}${r?releaseReport(r):state.reason?'<p class="description">'+esc(statusText(state.reason))+'</p>':""}`;
  if(precision?.level && state.warm)stats+=("<div class=\"receipt\">"+L("动态精度 ·")+" ")+
      esc(precision.scope==="experts"?L("已减载补偿位，")+precision.floorLayers.length+(" "+L("层仅用基础位")):precision.layers.length+" / "+precision.layerCount+(" "+L("层前馈权重")+" ")+precision.bits+(" "+L("位")))+'</div>';
  if(state.changes?.length)stats+='<div class="description">'+state.changes.slice(-3).reverse().map(e=>esc(showChange(e))).join("<br>")+'</div>';
  setMarkup($("statistics"),ready?stats:`<div class="box controls" role="status">${esc(lastError?L("未连接"):L("连接中"))}</div>`);
  const own = jobs.map(t=>t.id);
  const all = [...state.tasks.filter(t=>!own.includes(t.id)),...jobs];
  const listing=all.length?all.map(t=>{
    const live=running(t)||!!t.stage;
    const row=state.tasks.find(x=>x.id===t.id);
    const detail=live?state.tasks.find(x=>x.id===t.id)?.stage||t.stage||t.label:t.error||({done:L("已完成"),cancelled:L("已取消")}[t.status]||L("已结束"));
    return field(esc(names[t.kind]||t.kind)+" <small>"+esc(t.time||"API")+(row?.background?" · "+L("后台"):"")+(row?.recoverable?" · "+L("退出后可继续"):"")+"</small>",
      esc(statusText(detail))+(t.choice&&t.choice!==detail&&t.kind!=="generate"?" · "+esc(statusText(t.choice)):"")+(t.model?" · "+esc(systemModel(t.model)?.title||modelLabel(t.model,t.finalBits||t.bits)):""),
      metricsButton(t)+jobActions(t,live));
    }).join(""):'<div class="none">'+icon("queue",26)+("<p>"+L("还没有任务")+"</p></div>");
  const active=document.activeElement?.closest("#joblist [data-action=cancel]")?.dataset.id;
  setMarkup($("joblist"),listing);
  if(active&&document.activeElement===document.body){
    const buttons=$("joblist").querySelectorAll("[data-action=cancel]");
    Array.from(buttons).find(b=>b.dataset.id===active)?.focus({preventScroll:true});
  }
}
const views={notes:notesView,chat:chatView,asr:transcribe,tts:speechView,video:videoView,generate:motionView,models:library,settings:settingsView,api:apiView,queue};
function record(origin){
  if(recording){post("stopRecord");return;}
  if(origin!=="talk"&&(reading||turn))cancelTurn();
  if(!ready||requesting||state.paused)return;
  if(!usable(current("asr"))){
    if(origin==="chat"&&modelBy(current("asr")))return modelDialog(current("asr"),false);
    return toast(L("请先选择已安装的转写模型"));
  }
  const id=key();
  requesting=id;
  recordedFor[id]=origin==="talk"?turn:origin==="chat"?chat:null;
  if(route==="asr")transcribe();else syncComposer();
  post("record",{id,meeting:origin==="asr"});
}
function updateTimer(){
  if(!recording)return;
  const elapsed=Math.floor((Date.now()-recordStart)/1000);
  const label=Math.floor(elapsed/60)+":"+String(elapsed%60).padStart(2,"0");
  if($("recordTimer"))$("recordTimer").textContent=label;
  if($("dictation"))$("dictation").textContent=(L("录音中")+" ")+label;
}
setInterval(updateTimer,400);
const actions={
  inferenceSheet,saveInference,showMetrics,
  observe:()=>post("observe"),disconnect:()=>post("disconnect"),
  new:newChat,send:sendChat,pause,
  retryLibrary:()=>{
    if(!libraryBusy)return;
    libraryBusy=false;lastError="";
    post("retryLibrary");
    shell();refreshCatalogSheet();
  },
  confirm:()=>{$("dialog").close();holding=false;cancelTurn();post("pause");},
  close:()=>$("dialog").close(),
  resume:()=>post("resume"),cancel:b=>post("cancel",{id:b.dataset.id}),
  prompt:b=>{setDraft(prompts[b.dataset.preset][2]+chat.draft);$("input").focus();},
  sayHello:()=>{if(!chat.draft.trim())setDraft(L("你好！请用中文打个招呼。"));$("input").focus();},
  dictate:()=>record("chat"),record:()=>record("asr"),
  copyReply:b=>post("copy",{text:chat.history[b.dataset.i].task.text}),
  pick:()=>post("pick",{id:key()}),transcribe:runASR,
  copyAsr:()=>post("copy",{text:recognition.task.text}),
  askAsr:()=>handoff(recognition.task.text,"chat",L("转写结果")),
  example:()=>{speech.text=L("你好，我是 MicaRun。今天的语音和文字，都由这台 Mac 在本地处理。");$("script").value=speech.text;syncSpeech();$("script").focus();},
  speak:startSpeech,
  stopLive:()=>post("stop"),
  preview:()=>{stopReading();livePlaying(speech.task)||audioPlaying===speech.task.id?post("stop"):post("play",{id:speech.task.id});},
  export:()=>post("export",{id:speech.task.id}),goTts:()=>ready?selectModel("tts",voiceMac):go("tts"),
  use:b=>{const m=modelBy(b.dataset.id);selectModel(m.kind,m.id);},
  ...savedVoiceActions,...apiVoiceActions,...talkActions,...handoffActions,
  ...workspaceActions,...directoryActions,...recoveryActions,
  importLegacy:()=>post("importLegacy"),
  ...storageActions,...qualityActions,...profileActions,
  ...updateActions,
  ...modelActions,
  ...apiActions,...apiJobActions,...noteActions,
  ...videoActions,
  ...motionActions,
  clearCache:()=>post("clearCache"),
  licenses:()=>post("licenses")
};
document.addEventListener("click",e=>{
  const b=e.target.closest("button");
  if(!b||b.disabled)return;
  actions[b.dataset.action]?.(b);
});
// A native sheet can outlive its engine. Leave drafts, reference links and
// local text transfers available. Scene and quality dialogs own their status.
function disconnectDialog(){
  const dialog=$("dialog");
  if(!dialog.open||dialog.querySelector("#sceneBody,#qualityPanel,#waitingReference,#referencePanel,#excerpt"))return;
  const local=new Set(["close","modelLink","fishLicense","copyVoiceID","modelFolder"]);
  let blocked=false;
  for(const control of dialog.querySelectorAll('button,select,input[type="checkbox"]')){
    if(local.has(control.dataset.action))continue;
    setDisabled(control,true);
    blocked=true;
  }
  if(blocked){
    const status=document.createElement("p");
    status.setAttribute("role","status");
    status.textContent=engineStatus();
    dialog.prepend(status);
    dialog.scrollTop=0;
  }
}
// Keep completed output, partial text and unsent drafts in this window.
// An exited process cannot send terminal events for its remaining jobs.
function engineExited(e){
  ready=awaitingState=false;
  libraryBusy=!!e.libraryBusy;lastError=e.message;
  apiState={enabled:false};apiInstall=null;
  storeState.transfer=null;qualityState.current=null;profile.current="";
  waitingIdle=refreshingVoices=false;
  clearTimeout(notebook.searchTimer);notebook.waiting="";
  if(recording||requesting)post("stopRecord");
  holding=false;turn=reading=null;audioPlaying="";
  Object.assign(state,{tasks:[],workers:{},footprints:{},warm:null,warmVoice:null,paused:false,releasing:false});
  for(const job of jobs){
    if(!running(job))continue;
    Object.assign(job,{status:"failed",error:lastError,live:null,stage:null});
    if(job.kind==="chat")updateAnswer(job);
  }
  for(const b of $("page").querySelectorAll('[data-action="chatToNotes"],[data-action="readReply"]'))setDisabled(b,true);
  refreshQuality();
  disconnectDialog();
  refreshPage();shell();refreshCatalogSheet();
}
function receive(e){
  const type=e.event;
  if(type==="storage")return receiveStorage(e);
  if(type==="cacheUsage"){
    if($("cacheUsage"))$("cacheUsage").textContent=L("SSD 已用 {0} · {1} 条缓存",mb(e.bytes),e.count);
    if(e.cleared)toast(L("已清空对话缓存"));
    return;
  }
  if(type==="externalState"){externalApps=e.items;showObservers();return;}
  if(["notes","noteOpened","noteHits","noteSelection"].includes(type))return receiveNotes(e);
  if(type==="language")return receiveLanguage(e);
  if(type==="recovery"){savedWork=e.items;showRecovery();return;}
  if(type==="restoring")return loadSaved(e);
  if(type==="navigate"||type==="command"||type==="find")return windowCommand(e);
  if($("dialog").open&&["settings","newChat","showUpdates"].includes(type))return;
  if(type==="voices")return receiveVoices(e);
  if(type==="softwareUpdate")return receiveUpdate(e);
  if(type==="showUpdates")return go("settings");
  if(type==="videoFile"){
    if(film.task)film.task.frames=[];
    Object.assign(film,{file:e,task:null,voice:null,tab:"frames",query:""});
    go("video");return;
  }
  if(type==="precisionSaved"){
    const model=modelBy(e.model);
    if(model)toast(model.title+" · "+modeTitle(model,e.mode)+L("，下次任务生效"));
    return;
  }
  if(type==="precisionRemoved")return toast(L("已移除本地副本，源文件已保留"));
  if(type==="quality")return receiveQuality(e);
  if(type==="profile")return receiveProfile(e);
  if(type==="apiJobs")return receiveAPIJobs(e);
  if(type==="api")return receiveAPI(e);
  if(type==="localModel"){
    models=models.filter(m=>m.id!==(e.removed||e.model.id));
    if(e.model)models.push(e.model);
    if(e.removed)for(const [slot,value] of Object.entries(localChoices))if(value===e.removed)delete localChoices[slot];
    post("status");return;
  }
  if(type==="modelPickerCancelled"){apiInstall=null;return;}
  if(type==="store"||type==="progress")return receiveStore(e);
  if(type==="ready"){
    libraryBusy=false;lastError="";
    ready=Number.isFinite(state.cap);awaitingState=!ready;
    version=e.version;models=e.models;profile.first=e.first;
    defaults=e.defaults;systemModels=e.systemModels;localChoices={...e.routes};
    initialVideoAudio();
    if(!chat.history.length)chat.selected=current("chat");
    post("profile",{language:profileLanguage()});
    // The scheduler can publish its first state before the registry arrives.
    refreshPage();
    post("status");shell();refreshCatalogSheet();return;
  }
  if(type==="state"){
    const connected=awaitingState&&Number.isFinite(e.cap);
    if(connected){ready=true;awaitingState=false;}
    const modesChanged=!sameData(state.precisionLibrary,e.precisionLibrary) || state.adaptive!==e.adaptive;
    const policyChanged=state.preference!==e.preference||state.conserve!==e.conserve||state.keepTasks!==e.keepTasks||state.ssdCache!==e.ssdCache;
    const apiChanged=state.followPrecision!==e.followPrecision;
    const settingsChanged=policyChanged||state.idle!==e.idle||state.adaptive!==e.adaptive||state.deep!==e.deep||
      state.asrReserve!==e.asrReserve||state.cap!==e.cap;
    const changed=state.paused!==e.paused || state.installed.length!==e.installed.length||state.installed.some(id=>!e.installed.includes(id));
    const changes=s=>JSON.stringify([s.warm,s.warmBits,s.precision?.level,s.tasks.filter(t=>["quantize","asr","generate","chat","tts"].includes(t.kind)).map(t=>[t.id,t.model,t.bits,t.running,t.finalBits])]);
    const modelChanged=modesChanged||changes(state)!==changes(e);
    if(state.paused&&!e.paused)$("toast").classList.remove("show");
    state=e;
    if(connected)refreshCatalogSheet();else refreshOpenScene();
    if(connected||changed)refreshQuality();
    if(route==="chat"&&document.querySelector(".privacy")){
      const msg=chatPrivacy();
      const last=document.querySelector(".privacy").lastChild;
      if(last?.nodeType===Node.TEXT_NODE&&last.textContent!==msg)last.textContent=msg;
    }
    initialVideoAudio();
    if(waitingIdle&&e.receipt?.cause==="idleOnly"){waitingIdle=false;toast((L("已退出")+" ")+e.receipt.exited+(" "+L("个闲置进程 · 详见运行状态")));}
    if(!state.paused&&reading)pumpSpeech();
    if(connected)refreshPage();
    else if(route==="models"){
      if(changed||modelChanged||policyChanged)refreshPage();
      syncLibraryProgress();
    }else if(route==="settings"){
      if(settingsChanged)refreshPage();
    }else if((route==="api"&&apiChanged)||(changed&&["api","tts","notes"].includes(route))||
             ((changed||modesChanged)&&["chat","asr","video","generate"].includes(route)))refreshPage();
    shell();return;
  }
  if(type==="fatal")return engineExited(e);
  if(type==="error"&&e.scope==="notes"){notebook.waiting="";renderNoteReply();}
  if(type==="error"||type==="notice")return toast(statusText(e.message));
  if(type==="released")return toast((L("已暂停 ·")+" ")+e.exited+(" "+L("个推理进程已退出")));
  if(type==="settings")return navigateTo("settings");
  if(type==="showModels")return go("models");
  if(type==="showSpeech")return go("tts");
  if(type==="newChat")return newChat();
  if(type==="playing"){audioPlaying=e.id||"";syncSpeech();notePlayback();return;}
  if(type==="liveSpeech"){
    const job=jobBy(e.id);
    if(job){
      job.live=e;
      if(job.direct){readerEvent(job,e.phase);return;}
      if(job===speech.task){syncSpeech();if(route!=="tts")shell();}
      if(e.phase==="unavailable")toast(L("无法流式播放，合成完成后仍可试听或保存 WAV"));
    }
    return;
  }
  if(type==="file"){
    const target=recordedFor[e.id]; delete recordedFor[e.id];
    if(!ready&&target)return;
    if(target?.thread)return spokenFile(target,e.id);
    if(target){
      submit("asr",{model:current("asr"),file:e.id,language:"auto",simplified:true,voiceTurn:true},{dictate:target});
      if(route==="chat")syncComposer();
    }else{
      recognition.file=e;recognition.task=null;
      if(e.recorded&&ready&&!state.paused)runASR();else if(route==="asr")transcribe();
    }
    return;
  }
  if(type==="recording"||type==="recordStopped"){
    if(e.discarded){
      const target=recordedFor[recording];
      delete recordedFor[recording];
      if(turn&&target===turn)cancelTurn();
    }
    if(type==="recordStopped"&&holding){
      holding=false;
      if(requesting){delete recordedFor[requesting];turn=null;}
    }
    requesting="";recording=e.id||"";recordStart=Date.now();
    if(route==="asr")transcribe();
    if(route==="chat")syncComposer();
    updateTimer();refreshOpenScene();return;
  }
  let task=jobBy(e.id);
  if(!task&&type==="queued"&&e.kind==="quantize"){
    task={id:e.id,kind:e.kind,model:e.model,bits:e.bits,time:new Date().toLocaleTimeString(languageTag(),{hour12:false})};
    jobs.unshift(task);
    if(e.id.startsWith("auto-"))toast(L("Auto 已安排 4 位量化，可在模型库取消"));
  }
  if(!task){if(type==="failed")toast(statusText(e.message));return;}
  if(type==="frame"||type==="videoInfo"){movieEvent(task,e);return;}
  if(type==="delta"){
    task.text+=e.text;
    if(task===reading?.source)queueAnswer(task,false);
    if(!task.paint){
      task.paint=true;
      requestAnimationFrame(()=>{
        task.paint=false;
        if(task===notebook.answer)renderNoteReply();
        else updateAnswer(task);
      });
    }
    return;
  }
  task.status=type;
  if(type==="done"){
    Object.assign(task,e);
    if(task.kind==="tts"&&!task.direct)speech.last[task.model]=task;
    if(task.greeting && profile.first){profile.first=false;post("greeted");}
    if(task.dictate)handoff(e.text,"chat",L("听写内容"),{thread:task.dictate,dictate:true});
  }
  if(e.diagnostics)task.diagnostics=e.diagnostics;
  if(["done","cancelled","failed"].includes(type)){
    finishSpokenTask(task);
    refreshOpenScene();
  }
  if(type==="started"){task.engine=e.engine;task.choice=task.greeting&&task.auto?"首轮使用内置模型 · 后续按偏好选择":e.choice;task.model=e.model;task.bits=e.bits;task.label="正在启动";}
  if(type==="stage"){
    task.label=e.label;
    if(task.kind==="tts"&&e.deferred)task.requeuedAt=performance.now();
    if(task.kind==="tts"&&e.timing)task.setup=e.timing;
    if(e.resumed)task.resumed=e.resumed;
    if(e.bits)task.bits=e.bits;
    if(task.kind==="chat"){
      if(e.model)task.model=e.model;
      if(e.resumed)task.precisionLevel=0;
      if(e.precision)task.precisionLevel=e.precision.level;
    }
  }
  if(task.kind==="quantize"){
    if(type==="done")toast(modelLabel(e.model,e.bits)+(" "+L("已生成 ·")+" ")+mb(e.bytes)+(e.useAuto?(" "+L("· Auto 已启用")):(" "+L("· 下次任务生效"))));
    if(type==="cancelled")toast(L("已取消量化，源文件未改变"));
  }
  if(type==="failed"){task.error=e.message;toast(statusText(e.message));}
  if(task.kind==="video"||task.fromVideo)movieEvent(task,e);
  if(task.kind==="generate")motionEvent(task,e);
  if(task===notebook.answer)renderNoteReply();
  else if(task.kind==="chat")updateAnswer(task);
  if(route==="tts"&&task===speech.task)syncSpeech();
  if(route==="asr"&&task===recognition.task)refreshPage();
  if(route==="chat"&&task.dictate)syncComposer();
  if(route==="queue")updateQueue();
}
window.mica={receive};
go("chat");
