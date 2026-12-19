"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const key = () => crypto.randomUUID().replaceAll("-", "");
const post = (op, fields={}) => window.webkit.messageHandlers.native.postMessage({op,...fields});
const mb = b => b == null ? "—" : b > 1e9 ? (b/1e9).toFixed(2)+" GB" : Math.round(b/1e6)+" MB";
const GiB = b => b ? Math.round(b/1073741824)+" GB" : "—";
const names = {quantize:"本地量化",chat:"本地对话",asr:"语音转写",tts:"语音合成",video:"视频分析",generate:"视频生成",models:"模型库",queue:"运行状态",settings:"设置",api:"本地 API"};
const prompts = [
  ["note","提炼要点","请总结下面的内容，列出三个要点。\n\n"],
  ["translate","中英互译","请将下面的文字翻译成自然、简洁的英文，只返回译文。\n\n"],
  ["pen","润色文案","请在保留原意的基础上润色下面的文字，使它更清晰易读。\n\n"]
];
const fresh = () => ({id:key(), history:[], draft:"", selected:current("chat")||"auto"});
const tabs=["chat","asr","tts","video","generate","models","queue","api"];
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
const totalUsed = () => footprint(state.footprints);
function toast(str) {
  $("toast").textContent=str;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>$("toast").classList.remove("show"),3200);
}
const button = (act,label,ico="",style="control",extra="") =>
    `<button type="button" class="${style}" data-action="${act}" ${extra}>${ico?icon(ico,16):""}${label}</button>`;
const opt = (id,value,pairs) => `<select aria-label="${esc(id)}" id="${id}">${pairs.map(([v,s])=>`<option value="${esc(v)}" ${v==value?"selected":""}>${esc(s)}</option>`).join("")}</select>`;
function nav() {
  $("nav").innerHTML=tabs.map((t,i)=>(t==="models"?'<div class="rule"></div>':"")+`<button class="nav ${route===t?"chosen":""}" data-route="${t}">${icon(t,19)}${names[t]}${t==="queue"?'<span id="taskCount"></span>':""}</button>`).join("");
  updateBadge();
  $("settingsLink").classList.toggle("chosen",route==="settings");
  $("title").textContent=names[route];
  recent();
}
function recent(){
  const entries=chats.filter(c=>c.history.length>0||c.draft);
  $("recent").innerHTML=entries.length?`<div class="smalltitle">本次会话</div><div class="recentscroll">${entries.map(c=>`<button class="recent ${route==="chat" && chat===c?"selected":""}" data-chat="${c.id}">${esc((c.history[0]?.text||"草稿 · "+c.draft).slice(0,60))}</button>`).join("")}</div>`:"";
}
function shell(){
  const stop=state.paused || state.releasing;
  const n=state.tasks.length;
  const queued=n>0&&state.tasks.every(t=>!t.running);
  if ($("taskCount")) $("taskCount").textContent=n || "";
  const used=totalUsed();
  setMarkup($("machine"),`<div class="mac">${icon("chip",17)}${esc(state.chip||"Apple Silicon")} <small>${GiB(state.total)}</small></div>
   <div class="track"><i style="width:${Math.min(100,used/(state.cap||1)*100)}%"></i></div>
   <div class="machine-info"><i class="dot ${stop || !ready?"idle":""}"></i>${stop?"已暂停":!ready?"连接中":queued?"排队中":n?"运行中":state.warmVoice?"语音已就绪":state.warm?"模型已就绪":"按需加载"}<span>${mb(used)}</span></div>`);
  setMarkup($("toolbar"),(turn||reading?button("stopReading",turn?"停止本轮":"停止朗读","stop","flat link"):"")+(route==="chat"?button("scenes","场景","models","flat")+button("new","新对话","plus","flat")+'<span class="divider"></span>':"")+
      (route!=="tts"&&livePlaying(speech.task)?button("stopLive","停止播放","stop","flat")+'<span class="divider"></span>':"")+
      button(stop?(state.releasing?"wait":"resume"):"pause",state.releasing?"正在释放…":stop?(state.suspended?"继续任务":"恢复接单"):"内存管理",stop?"play":"pause",stop?"primary compact":"control",(!ready||state.releasing)?'disabled':""));
  $("banner").className="banner"+(lastError?" error":"");
  $("banner").textContent=lastError || (stop? (state.releasing?"正在结束受管任务并核验进程状态…":state.suspended?"已保留本次会话中的任务。继续后按需加载，下载请在模型库恢复。":"已暂停接单，推理进程已退出。恢复后会按需加载。"):"");
  if(route==="chat" && $("send")) syncComposer();
  if(route==="queue") updateQueue();
  if(route==="video") movieStats();
  if(route==="generate") syncMotion();
  if(route==="tts" && $("speechStatus")) {
    const hint=speechStatus();
    if($("speechStatus").textContent!==hint)$("speechStatus").textContent=hint;
  }
  if(route==="tts" && $("speechResidency"))$("speechResidency").textContent=speechResidency(speech.task);
}
function go(where) {
  if ((recording||requesting) && route!==where) { toast("请先结束录音");return; }
  clearRefresh();
  route=where;
  nav();
  $("page").innerHTML="";
  views[route]();
  if(ready && route==="models")post("refreshProfile");
  shell();
}
function newChat(){
  if(recording||requesting) return toast("请先结束录音");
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
function syncChatModels(){
  const menu=$("model");
  const choices=[["auto","自动选择"],...models.filter(m=>state.installed.includes(m.id)&&m.kind==="chat").map(m=>[m.id,choiceLabel(m)])];
  if(!choices.some(x=>x[0]===chat.selected)) choices.push([chat.selected,modelLabel(chat.selected)+" · 未安装"]);
  choices.push(["browse","管理更多模型…"]);
  if(choices.length!==menu.options.length||choices.some(([id,label],i)=>menu.options[i].value!==id||menu.options[i].text!==label))
    menu.replaceChildren(...choices.map(([id,label])=>new Option(label,id)));
  if(menu.value!==chat.selected)menu.value=chat.selected;
  menu.title=menu.selectedOptions[0]?.text||"对话模型";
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
     <textarea id="input" rows="2" maxlength="16000" placeholder="输入消息，或点击麦克风说话…" aria-label="消息"></textarea>
     <div class="row"><div class="model-select">${icon("models",16)}<select id="model" aria-label="对话模型"></select>${icon("chevrons",14)}</div><div class="spacer"></div>
     <small id="dictation" role="status"></small><button id="pushTalk" class="holdTalk" aria-label="按住说话，松开发送">按住说话</button>${button("dictate","","mic","iconbutton",'id="mic" title="录音转文字" aria-label="录音转文字"')}${button("send","","send","send",'id="send" aria-label="发送"')}</div>
   </div><div class="privacy">${icon("lock",12)}只在本机处理 · 退出应用后清空对话</div></div>`;
  syncChatModels();
  const input=$("input");
  input.value=chat.draft;
  resizeDraft();
  input.addEventListener("compositionstart",syncComposer);
  const commit=e=>{
    if(e.isComposing||input===composing||!input.isConnected)return;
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
      <img class="welcomeMark" src="mark.svg" width="56" height="56" alt=""><h2>今天想聊点什么？</h2>
      <p><span class="dot"></span>本地推理 <b>·</b> <span id="helloModel"></span></p>
      <div id="recommend" aria-live="polite"></div>
      <div class="prompts">${prompts.map(([g,l],i)=>button("prompt",l,g,"prompt",'data-preset="'+i+'"')).join("")}</div></div>`:
      chat.history.map((m,i)=>m.role==="user"?`<div class="user"><div>${esc(m.text)}</div></div>`:
       `<div class="assistant" id="message-${m.task.id}"><img src="mark.svg" width="26" height="26" alt="MicaRun"><div class="answer">${answer(m.task,i)}</div></div>`).join("");
  renderProfile();
  $("conversation").scrollTop=$("conversation").scrollHeight;
  syncComposer();
}
function answer(t,i){
  let status=t.error || (t.status==="cancelled"?"本次生成已取消":t.label);
  if(t.status==="done") status=`${modelLabel(t.model,t.bits)} · ${t.tokens} tokens · ${t.tps} tok/s · 首字 ${t.visibleMs??"—"} ms${t.finish==="length"?" · 已达输出上限":""}`;
  if(t.status==="done" && t.precisionLevel)status+=modelBy(t.model)?.localOnly?(t.precisionLevel===2?" · 极简档":" · 轻量档"):" · 混合精度";
  if(t.status==="done" && t.reloads?.length)status+=" · 已从 "+t.reloads[0].beforeBits+" 位切换";
  if(t.status==="done" && t.transitions?.length) status+=" · 动态精度 "+t.transitions.length+" 次";
  if(t.status==="done" && t.resumed) status+=" · 已恢复 "+t.resumed+" 次";
  const aside=running(t)&&!t.utterance?(t.background?"<small>后台</small>":button("asideChat","转到后台","","flat link",'data-id="'+t.id+'" title="允许前台语音提问优先处理"')):"";
  const reason=t.choice&&t.auto?`<div class="reason">${esc(t.choice)}</div>`:"";
  return `<div class="copytext">${format(t.text||"")}${running(t)?'<span class="cursor"></span>':""}</div>
    <div class="answerfoot">${aside}<small>${esc(status||"等待调度")}</small>${!running(t)&&t.text?button("copyReply","","copy","mini",'data-i="'+i+'" title="复制回答"')+button("readReply","","volume","mini",'data-i="'+i+'" title="直接朗读（再次点击停止）"')+button("editReply","","pen","mini",'data-i="'+i+'" title="转到语音合成，编辑或导出"'):""}</div>${reason}`;
}
function updateAnswer(t){
  if(route!=="chat" || !$("message-"+t.id))return;
  const area=$("conversation"), nearEnd=area.scrollHeight-area.clientHeight-area.scrollTop<90;
  $("message-"+t.id).querySelector(".answer").innerHTML=answer(t,chat.history.findIndex(m=>m.task===t));
  if(nearEnd) area.scrollTop=area.scrollHeight;
  syncComposer();
}
function syncComposer(){
  const active=activeChat(), busy=!!(recording||requesting);
  const send=$("send"),mic=$("mic");
  const unavailable=chat.selected!=="auto"&&!state.installed.includes(chat.selected);
  setDisabled(send,!active&&(!ready||state.paused||busy||unavailable||composing===$("input")||!chat.draft.trim()));
  setMarkup(send,icon(active?"stop":"send",20));
  const label=active?"停止生成":unavailable?"模型不可用，请在菜单中重新选择":"发送";
  if(!send.title||send.getAttribute("aria-label")!==label){
    send.title=active||unavailable?label:"发送 ↵";
    send.setAttribute("aria-label",label);
  }
  mic.classList.toggle("recording",busy);
  setDisabled(mic,!ready||state.paused||requesting||holding);
  setMarkup(mic,icon(busy?"stop":"mic",19));
  const micLabel=busy?"结束录音":"录音转文字";
  if(mic.title!==micLabel){mic.title=micLabel;mic.setAttribute("aria-label",micLabel);}
  setDisabled($("model"),active);
  if($("helloModel")) setText($("helloModel"),chat.selected==="auto"?
      (profile.first&&state.installed.includes(starter)?modelLabel(starter):
       state.warm&&state.preference==="balanced"&&!modelBy(state.warm)?.manualOnly?
       modelLabel(state.warm,state.warmBits):autoLabel()):modelBy(chat.selected)?choiceLabel(modelBy(chat.selected)):chat.selected);
  if(!busy&&!turn&&!reading)setText($("dictation"),jobs.some(t=>t.dictate===chat&&running(t))?"正在转写…":"");
  syncTalk();
}
function sendChat(){
  const a=activeChat();
  if(a){post("cancel",{id:a.id});return;}
  if($("send").disabled||composing===$("input"))return;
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
  const first=profile.first&&chat.selected==="auto"&&state.installed.includes(starter);
  const task=submit("chat",{messages,maxTokens:768,temperature:.4,model:first?starter:chat.selected,voiceTurn:utterance},
    {greeting:profile.first,auto:chat.selected==="auto",utterance});
  chat.history.push({role:"user",text},{role:"assistant",task});
  setDraft("");
  drawHistory();recent();$("input").focus();
  return task;
}
function submit(kind,args,ext={},background=false) {
  const job={id:key(),kind,model:args.model,status:"pending",text:"",label:"等待调度",time:new Date().toLocaleTimeString("zh-CN",{hour12:false}),...ext};
  jobs.unshift(job);
  if(jobs.length>150) jobs=jobs.filter((j,i)=>i<100||running(j));
  post("submit",{id:job.id,kind,args,background,...(kind==="tts"&&args.stream?{smooth:speech.playback==="smooth"}:{})});
  return job;
}
function panel(body) { $("page").innerHTML='<div class="scroll"><div class="inner panels">'+body+'</div></div>'; }
function field(title,desc,tool) {
  return `<div class="field"><div><strong>${title}</strong><p>${desc}</p></div>${tool}</div>`;
}
function detailBar(title,desc) {return `<div class="heading"><h2>${title}</h2><p>${desc}</p></div>`;}
function recordButton(){
  if(requesting) return button("record","等待授权…","mic","control","disabled");
  if(recording) return button("record",'结束录音 <span id="recordTimer"></span>',"stop","control danger");
  return button("record","开始录音","mic","control",state.paused?"disabled":"");
}
function transcribe(){
  const r=recognition, a=r.task, busy=running(a);
  panel(detailBar("把声音转成文字","导入音频或直接录音，在本机识别。对话中的听写也会使用这里选好的模型。")+`
   <section class="box controls modelPanel">${modelField("asr",busy||recording||requesting)}${modelInstall("asr")}</section>
   <div class="box voicebox"><div class="audioicon">${icon("asr",30)}</div>
      <h3>${recording?"正在录音…":esc(r.file?.name||"选择一段音频")}</h3>
      <p>${recording?"结束后自动转写，最长录制 10 分钟":"WAV、MP3、M4A 等系统支持的音频 · 最长 30 分钟"}</p>
      <div class="center">${!recording?button("pick",r.file?"更换文件":"选择文件","folder","primary",busy?"disabled":""):""}${!busy?recordButton():""}</div>
   </div>
   <div class="row audioform"><label>源语言 ${opt("language",r.language,[["auto","自动检测"],["zh","中文"],["en","英语"],["ja","日语"],["ko","韩语"],["es","西班牙语"],["fr","法语"],["de","德语"]])}</label>
      <label><input type="checkbox" id="simplified" ${r.simplified?"checked":""}> 转为简体中文</label>
      <div class="spacer"></div>
      ${busy?button("cancel","取消转写","stop","control",'data-id="'+a.id+'"'):button("transcribe","开始转写","asr","primary",!r.file||recording||requesting||state.paused||!usable(current("asr"))?"disabled":"")}
   </div>
   <div class="box result"><div class="row"><strong>转写结果</strong>${a?.bits?`<small>${esc(modelLabel(a.model,a.bits))}</small>`:""}<div class="spacer"></div>${a?.text?button("copyAsr","复制","copy","flat")+button("asrSRT","导出 SRT","download","flat")+button("askAsr","发到对话","chat","flat"):""}</div>
     <div class="copytext ${a?.text?"":"muted"}">${esc(a?.text||a?.error||(busy?a.label:a?.status==="cancelled"?"已取消":"识别完成后，文字会显示在这里。"))}</div>
   </div>`);
  bindModels(transcribe);
  $("language").onchange=e=>r.language=e.target.value;
  $("simplified").onchange=e=>r.simplified=e.target.checked;
}
function runASR(){
  if(!recognition.file || running(recognition.task))return;
  if(!usable(current("asr")))return transcribe();
  recognition.task=submit("asr",{model:current("asr"),file:recognition.file.id,language:recognition.language,simplified:recognition.simplified});
  if(route==="asr")transcribe();
}
function speechView(){
  const s=speech,id=current("tts"),mac=id===voiceMac,fish=id===voiceFish;
  if(!running(s.task)&&s.task?.model!==id)s.task=s.last[id]||null;
  const busy=!!running(s.task), style=s.styles[id]||"";
  const kokoro=id===voiceKokoro,qwen=id===voiceQwen;
  const voice=mac||kokoro||qwen?voiceControl(id):
    `<label class="voiceStyle">声音描述 <small>选填</small><input id="instructions" type="text" maxlength="200"
      placeholder="${fish?"例如，像在播客里讲故事，语气轻松":"例如，温柔的女声，语速稍慢，像在读睡前故事"}" value="${esc(style)}"></label>`;
  const rate=mac?s.rate:kokoro?s.kokoroRate||190:s.fishRate;
  const speed=id===voiceVox||qwen?"":field("朗读速度",mac?"建议先使用默认语速试听。":kokoro?"改变朗读节奏，1 × 为原速。":"调整速度会同时改变音高。",
    `<label class="row"><input id="rate" aria-label="朗读速度" type="range" min="${mac?100:105}" max="310" step="5" value="${rate}"><small id="rateLabel"></small></label>`);
  const playback=mac?"":`<label class="liveChoice">播放方式${opt("playback",s.playback,[["live","边生成边播放"],["smooth","先缓冲再播放"],["wav","仅生成 WAV"]])}</label>`;
  const liteHint=fish?"在内存中将主要计算层转成 4 位，不改动文件。首次转换要稍等，音色可能变化。":
    "将扩散采样从 10 步降至 6 步，节省计算。音色和停顿可能变化。";
  const lite=mac||kokoro||qwen?"":`<label class="liveChoice" title="${esc(liteHint)}"><input id="voiceLite" type="checkbox" ${s.lightweight[id]?"checked":""}>轻量推理</label>`;
  const hint=mac?"试听内置声音，或保存为常用音色，在对话中直接朗读。":"流式播放时也会保留完整 WAV。如果声音断续，可选「先缓冲再播放」。";
  panel(detailBar("让文字读出声",`<span id="voiceHint">${!mac&&s.lightweight[id]?liteHint:hint}</span>`)+`
    <section class="box controls modelPanel">${modelField("tts",busy)}${modelInstall("tts")}</section>
    <div class="box script ${mac?"":"neural"}"><textarea id="script" placeholder="输入要朗读的文字…" aria-label="朗读内容" maxlength="5000"></textarea>
      <div class="row">${button("example","填入示例","pen","flat")}<div class="spacer"></div>${lite}${playback}<small id="count"></small></div></div>
    <div class="box controls" id="speechSettings">${voiceBar(id,busy)}${voice}${speed}</div>
    <div id="speakActions" role="status"></div>`);
  bindModels(speechView);
  $("script").value=s.text;
  $("script").oninput=e=>{s.text=e.target.value;syncSpeech();};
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
      $("rateLabel").textContent=mac?v+" 字/分钟":(v/190).toFixed(2)+" ×";
    };
    $("rate").oninput=setRate;setRate();
  }
  syncSpeech();
}
function startSpeech(){
  const id=current("tts"),s=speech;
  if(running(s.task)||!usable(id)||!s.text.trim()||state.paused)return;
  const params=speechParams(id);
  stopReading();post("stop");
  const stream=id!==voiceMac&&s.playback!=="wav";
  s.task=submit("tts",{model:id,text:s.text,stream,...params},{stream,requestedAt:performance.now()});
  syncSpeech();
}
function speechWaiting(t,live){
  const seconds=Math.floor((performance.now()-(t.requeuedAt??t.requestedAt))/1000);
  const elapsed=seconds>0?"已等 "+seconds+" 秒 · ":"";
  const memory=live.stage.includes("内存")||state.pressure==="critical";
  if(live.resumed){
    const saved=live.audioSeconds>0?"已保留 "+live.audioSeconds.toFixed(1)+" 秒音频 · ":"";
    return saved+elapsed+(live.stage==="等待内存稳定"?"内存稳定后自动继续":
      memory?"内存充足后自动继续":live.stage+"，稍后自动继续");
  }
  const reserve=memory&&t.model!==voiceMac?packInfo(t.model).reservations?.[modelBy(t.model)?.bits]:0;
  const detail=reserve&&state.available!=null&&state.available<reserve?
    " · 预计需要 "+mb(reserve)+"，整机可用约 "+mb(state.available):"";
  return elapsed+live.stage+detail;
}
function speechStatus(){
  const t=speech.task,id=current("tts");
  if(running(t)){
    const live=state.tasks.find(row=>row.id===t.id);
    if(live&&!live.running)return speechWaiting(t,live);
    const phase=t.live?.phase;
    const label=({playing:"正在播放",paused:"播放进度已保留",buffering:"正在缓冲",stopped:"已停止播放",
      unavailable:"无法播放，正在生成 WAV"})[phase]||t.label;
    const seconds=live?.audioSeconds||0;
    if(seconds>0)return label+" · 已生成 "+seconds.toFixed(1)+" 秒音频";
    const elapsed=performance.now()-t.requestedAt;
    if(t.setup&&!t.resumed){
      const generating=Math.floor((elapsed-t.setup.beforeGenerateMs)/1000);
      if(generating>0)return label+" · 已推理 "+generating+" 秒";
    }
    return elapsed>=1000?label+" · 已用 "+Math.floor(elapsed/1000)+" 秒":label;
  }
  if(t?.error)return t.error;
  if(state.paused||!usable(id))return "";
  if(state.pressure==="critical")return "内存压力过高，任务会先排队。";
  if(id===voiceMac)return "";
  if(state.warmVoice===voiceFish&&id===voiceFish&&!!speech.lightweight[id]!==state.voiceLightweight)
    return "更改推理模式后，下次合成将重新加载模型";
  if(state.warmVoice===id)return "模型已就绪，可直接合成下一句";
  const reserve=packInfo(id).reservations?.[modelBy(id)?.bits];
  if(reserve>state.cap)return "模型超出本机内存预算，请选择较小的模型。";
  if(state.pressure==="warning")return "内存紧张，当前模型需要排队。可切换到系统语音。";
  return reserve?"预计需要 "+mb(reserve)+" 内存":"";
}
function speechResidency(t){
  if(!t?.stream||t.status!=="done")return "";
  if(state.warmVoice===t.model){
    if(t.model===voiceFish&&!!speech.lightweight[t.model]!==state.voiceLightweight)
      return "更改推理模式后，下次合成将重新加载模型。";
    const left=Math.max(0,state.voiceIdle-state.voiceIdleFor);
    return left?"模型可复用，继续闲置约 "+left+" 秒后释放。":"正在释放模型。";
  }
  if(state.workers.tts)return "";
  if(!state.idle)return "已按设置释放模型。";
  if(["warning","critical"].includes(state.pressure))return "当前内存紧张，模型未驻留。";
  return "模型已释放，下次合成需要重新加载。";
}
function speechTiming(t){
  const timing=t?.timing||t?.setup, live=t?.live;
  if(!timing&&!live?.firstPacketMs)return "";
  const sec=ms=>(ms/1000).toFixed(2)+" 秒", stats=[];
  if(timing){
    if(timing.lightweight)stats.push(t.model===voiceFish?"轻量 · 混合 4 位":"轻量 · 6 步");
    if(timing.queueMs>=50)stats.push((t.resumed?"累计排队 ":"排队 ")+sec(timing.queueMs));
    if(t.resumed)stats.push("恢复 "+t.resumed+" 次");
    else if(timing.warm)stats.push("已复用模型");
    else stats.push("启动与加载 "+sec(timing.setupMs));
  }
  if(live?.firstPacketMs||timing?.firstAudioMs)stats.push("首段 "+sec(live?.firstPacketMs||timing.firstAudioMs));
  if(live?.firstRenderMs)stats.push("开始播放 "+sec(live.firstRenderMs));
  if(timing?.generationMs)stats.push((t.resumed?"累计推理 ":"推理 ")+sec(timing.generationMs));
  if(timing?.totalMs)stats.push("总耗时 "+sec(timing.totalMs));
  if(live?.stalls)stats.push("等待缓冲 "+live.stalls+" 次");
  const summary=stats.map(s=>'<span>'+esc(s)+'</span>').join("");
  if(!timing)return '<div class="speechTimes">'+summary+'</div>';
  const detail=[];
  if(t.resumed){
    if(timing.preparationMs!=null)detail.push("累计启动与加载 "+sec(timing.preparationMs));
    detail.push("恢复时只重算未完成的段落，已发送的音频不会重复播放");
  }else if(!timing.warm){
    detail.push(timing.verifiedCache?"沿用校验结果":"校验 "+sec(timing.verifyMs));
    detail.push("启动进程 "+sec(timing.processMs),"导入组件 "+sec(timing.importsMs),"加载权重 "+sec(timing.weightsMs));
    if(timing.conversionMs)detail.push("内存量化 "+sec(timing.conversionMs));
  }else detail.push("本轮使用已加载的模型");
  if(timing.generationMs){
    const speed=t.duration*1000/timing.generationMs;
    detail.push("每秒生成 "+speed.toFixed(2)+" 秒音频");
  }
  const info=timing.warm||timing.verifiedCache||t.resumed?"":"校验和启动同时进行，耗时有重叠。";
  return `<details class="speechDetail" id="speechDetail" ${$("speechDetail")?.open?"open":""}>
    <summary><span class="speechTimes">${summary}</span><span class="timingLink">详情${icon("right",12)}</span></summary>
    <p>${esc(detail.join(" · "))}</p><small>${info}${t.stream?"首段与开始播放从点击合成起算。":""}<span id="speechResidency" aria-live="off">${esc(speechResidency(t))}</span></small>
    </details>`;
}
function livePlaying(t){return ["starting","playing","buffering","paused"].includes(t?.live?.phase);}
function syncSpeech(){
  if(route!=="tts"||!$("speakActions"))return;
  const t=speech.task,busy=!!running(t),done=t?.status==="done",id=current("tts");
  $("count").textContent=speech.text.length+" / 5000";
  for(const n of ["presetChoice","ttsModel","rate","voice","voiceLanguage","instructions","playback","voiceLite"])if($(n))$(n).disabled=busy||!ready;
  for(const name of ["tryVoice","saveVoice","compareVoices"]){
    const control=document.querySelector('[data-action="'+name+'"]');
    if(control)control.disabled=busy||!ready||!hasVoice(speechParams(id))||(state.paused&&name!=="saveVoice");
  }
  const previewing=livePlaying(t)||audioPlaying===t?.id;
  const output=done?`<span class="done">${icon("check",16)}${esc(t.voice)} · ${t.duration.toFixed(1)} 秒${t.sampleRate?" · "+t.sampleRate/1000+" kHz":""}</span>
    ${button("preview",previewing?"停止播放":"试听",previewing?"stop":"play","control")}
    ${button("export","保存 WAV","download","control")}`:`<small id="speechStatus">${esc(speechStatus())}</small>`;
  const action=busy?(livePlaying(t)?button("stopLive","停止播放","stop","control"):"")+
    button("cancel","取消生成","","control",'data-id="'+t.id+'"'):
    button("speak","合成语音","tts","primary",!hasVoice(speechParams(id))||!speech.text.trim()||!ready||state.paused?"disabled":"");
  $("speakActions").innerHTML=`<div class="row">${output}<div class="spacer"></div>${action}</div>${speechTiming(t)}`;
}
function preferences(){
  if($("conserve"))$("conserve").onchange=e=>post("settings",{conserve:e.target.checked});
  if($("adaptive")) $("adaptive").onchange=e=>post("settings",{adaptive:e.target.value!=="off",deep:e.target.value==="deep"});

  if($("idle")) $("idle").onchange=e=>post("settings",{idle:Number(e.target.value)});
}
function settingsView(){
  panel('<div class="heading"><h2>软件更新</h2></div>'+updateBox()+'<h3 class="sectionTitle">推理与内存</h3><div class="box controls">'+
    field("模型闲置释放","文本模型按此时间卸载。流式语音最多保留 30 秒，内存紧张时提前卸载。选择「每次用完」可关闭复用。",opt("idle",state.idle,[[0,"每次用完"],[30,"30 秒"],[120,"2 分钟"],[300,"5 分钟"],[900,"15 分钟"]]))+
    field("默认模型策略",policyNote(),prefs())+
    field("默认推理精度","单独设置优先。Auto 可按内存调整精度。优先省内存时可能使用 3 位副本，回答质量会下降。",opt("adaptive",state.adaptive===false?"off":state.deep?"deep":"on",[["on","Auto · 均衡"],["deep","Auto · 优先省内存"],["off","原始精度"]]))+
    field("单独设置精度","在模型库中选择固定精度，或为 Auto 生成轻量副本。",button("openModels","模型库","models"))+
    field("内存预算","为前台语音识别预留 "+mb(state.asrReserve)+"，随转写模型调整。",'<b>'+mb(state.cap)+'</b>')+
    '</div><h3 class="sectionTitle">关于</h3><div class="box controls">'+
    field("数据与隐私","对话和录音仅在本机处理。退出时清除本次会话和临时音视频，已保存的文件不受影响。","")+
    field("MicaRun "+esc(version),(models.filter(m=>!m.localOnly&&!m.optional).every(m=>m.bundled)?"多模型离线版":"完整版")+" · Apple Silicon · Apache 2.0",button("licenses","第三方声明","folder"))+'</div>');
  preferences();
}
function queue(){
  panel(detailBar("内存与进程","显示本应用管理的推理进程。整机可用量会随其他应用变化。")+
  '<div id="statistics"></div><h3 class="sectionTitle">本次任务</h3><div id="joblist" class="box controls"></div>');
  updateQueue();
}
function updateQueue(){
  if(!$("statistics"))return;
  const r=state.receipt;
  const precision=state.precision;
  const showChange=e=>{
    if(e.event==="handoff")return "后台对话已让行 · 保留 "+e.cursor+" 个 token，复用已加载的权重";
    if(e.event==="reload")return `对话精度 ${e.beforeBits} → ${e.afterBits} 位 · 保留 ${e.cursor} 个 token`;
    if(e.event==="precision"){
      const delta=e.before-e.after;
      if(e.scope==="video")return "视频去噪第 3 步 · 16 层前馈 8 → 6 位 · 张量减少 "+mb(delta)+" · "+e.elapsedMs+" ms";
      const layers=e.scope==="experts"?"专家补偿位":e.layers.length+" 层前馈权重";
      return (e.level?layers+"降至 "+e.bits+" 位上限":"已恢复原始权重")+
        " · 张量"+(delta>0?"减少 ":"增加 ")+mb(Math.abs(delta))+" · "+e.elapsedMs+" ms";
    }
    const unit={video:" 帧",chat:" 个 token",generate:" 个保存点",tts:" 段语音"}[e.kind];
    return (names[e.kind]||e.kind)+(e.event==="yield"?"已退出让出内存":"已恢复")+
       (unit?" · "+e.cursor+unit:"");
  };
  const pressure={unknown:"未报告压力",normal:"压力正常",warning:"内存紧张",critical:"压力过高"}[state.pressure];
  const stat=(l,v,desc)=>`<div class="box stat"><small>${l}</small><b>${v}</b><small>${desc}</small></div>`;
  $("statistics").innerHTML=`<div class="grid">
     ${stat("工作进程占用",mb(totalUsed()),"预算 "+mb(state.cap))}
     ${stat("整机可用估算",mb(state.available),pressure)}
     ${stat("推理进程",String(Object.keys(state.workers).length),state.tasks.length?state.tasks.length+" 项任务":(state.warm||state.warmVoice)?"空闲，等待卸载":"按需加载")}
    </div>${workerDetails()}${r?releaseReport(r):state.reason?'<p class="description">'+esc(state.reason)+'</p>':""}`;
  if(precision?.level && state.warm)$("statistics").innerHTML+='<div class="receipt">动态精度 · '+
      esc(precision.scope==="experts"?"已减载补偿位，"+precision.floorLayers.length+" 层仅用基础位":precision.layers.length+" / "+precision.layerCount+" 层前馈权重 "+precision.bits+" 位")+'</div>';
  if(state.changes?.length)$("statistics").innerHTML+='<div class="description">'+state.changes.slice(-3).reverse().map(e=>esc(showChange(e))).join("<br>")+'</div>';
  const own = jobs.map(t=>t.id);
  const all = [...state.tasks.filter(t=>!own.includes(t.id)),...jobs];
  $("joblist").innerHTML=all.length?all.map(t=>{
    const live=running(t)||!!t.stage;
    const detail=live?state.tasks.find(x=>x.id===t.id)?.stage||t.stage||t.label:t.error||({done:"已完成",cancelled:"已取消"}[t.status]||"已结束");
    return field(esc(names[t.kind]||t.kind)+" <small>"+esc(t.time||"API")+"</small>",
      esc(detail)+(t.choice&&t.choice!==detail&&t.kind!=="generate"?" · "+esc(t.choice):"")+(t.model?" · "+esc(systemModel(t.model)?.title||modelLabel(t.model,t.finalBits||t.bits)):""),
      live?button("cancel","取消","x","control",'data-id="'+esc(t.id)+'"'):icon(t.status==="done"?"check":"minus"));
    }).join(""):'<div class="none">'+icon("queue",26)+'<p>还没有任务</p></div>';
}
const views={chat:chatView,asr:transcribe,tts:speechView,video:videoView,generate:motionView,models:library,settings:settingsView,api:apiView,queue};
function record(origin){
  if(recording){post("stopRecord");return;}
  if(origin!=="talk"&&(reading||turn))cancelTurn();
  if(requesting||state.paused)return;
  if(!usable(current("asr"))){
    if(origin==="chat")go("asr");
    return toast("请先选择已安装的转写模型");
  }
  const id=key();
  requesting=id;
  recordedFor[id]=origin==="talk"?turn:origin==="chat"?chat:null;
  if(route==="asr")transcribe();else syncComposer();
  post("record",{id});
}
function updateTimer(){
  if(!recording)return;
  const elapsed=Math.floor((Date.now()-recordStart)/1000);
  const label=Math.floor(elapsed/60)+":"+String(elapsed%60).padStart(2,"0");
  if($("recordTimer"))$("recordTimer").textContent=label;
  if($("dictation"))$("dictation").textContent="录音中 "+label;
}
setInterval(updateTimer,400);
const actions={
  new:newChat,send:sendChat,pause,
  confirm:()=>{$("dialog").close();holding=false;cancelTurn();post("pause");},
  close:()=>$("dialog").close(),
  resume:()=>post("resume"),cancel:b=>post("cancel",{id:b.dataset.id}),
  prompt:b=>{setDraft(prompts[b.dataset.preset][2]);$("input").focus();},
  dictate:()=>record("chat"),record:()=>record("asr"),
  copyReply:b=>post("copy",{text:chat.history[b.dataset.i].task.text}),
  pick:()=>post("pick",{id:key()}),transcribe:runASR,
  copyAsr:()=>post("copy",{text:recognition.task.text}),
  askAsr:()=>handoff(recognition.task.text,"chat","转写结果"),
  example:()=>{speech.text="你好，我是 MicaRun。今天的语音和文字，都由这台 Mac 在本地处理。";$("script").value=speech.text;syncSpeech();$("script").focus();},
  speak:startSpeech,
  stopLive:()=>post("stop"),
  preview:()=>{stopReading();livePlaying(speech.task)||audioPlaying===speech.task.id?post("stop"):post("play",{id:speech.task.id});},
  export:()=>post("export",{id:speech.task.id}),goTts:()=>selectModel("tts",voiceMac),
  use:b=>{const m=modelBy(b.dataset.id);selectModel(m.kind,m.id);},
  ...savedVoiceActions,...apiVoiceActions,...talkActions,...handoffActions,
  ...workspaceActions,...directoryActions,
  ...profileActions,
  ...updateActions,
  ...modelActions,
  ...apiActions,
  ...videoActions,
  ...motionActions,
  licenses:()=>post("licenses")
};
document.addEventListener("click",e=>{
  const b=e.target.closest("button");
  if(!b||b.disabled)return;
  if(b.dataset.route)return go(b.dataset.route);
  if(b.dataset.chat && !recording && !requesting){chat=chats.find(c=>c.id===b.dataset.chat);go("chat");return;}
  actions[b.dataset.action]?.(b);
});
function receive(e){
  const type=e.event;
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
    if(model)toast(model.title+" · "+modeTitle(model,e.mode)+"，下次任务生效");
    return;
  }
  if(type==="precisionRemoved")return toast("已移除本地副本，源文件已保留");
  if(type==="profile")return receiveProfile(e);
  if(type==="api")return receiveAPI(e);
  if(type==="modelPickerCancelled"){apiInstall=null;return;}
  if(type==="store"||type==="progress")return receiveStore(e);
  if(type==="ready"){
    ready=true;version=e.version;models=e.models;profile.first=e.first;
    defaults=e.defaults;systemModels=e.systemModels;localChoices={...e.routes};
    if(!chat.history.length)chat.selected=current("chat");
    post("profile");
    // The scheduler can publish its first state before the registry arrives.
    refreshPage();
    post("status");shell();return;
  }
  if(type==="state"){
    const modesChanged=!sameData(state.precisionLibrary,e.precisionLibrary) || state.adaptive!==e.adaptive;
    const policyChanged=state.preference!==e.preference||state.conserve!==e.conserve;
    const changed=state.paused!==e.paused || state.installed.length!==e.installed.length||state.installed.some(id=>!e.installed.includes(id));
    const changes=s=>JSON.stringify([s.warm,s.warmBits,s.precision?.level,s.tasks.filter(t=>["quantize","asr","generate","chat","tts"].includes(t.kind)).map(t=>[t.id,t.model,t.bits,t.running,t.finalBits])]);
    const modelChanged=modesChanged||changes(state)!==changes(e);
    if(state.paused&&!e.paused)$("toast").classList.remove("show");
    state=e;
    if(waitingIdle&&e.receipt?.cause==="idleOnly"){waitingIdle=false;toast("已退出 "+e.receipt.exited+" 个闲置进程 · 详见运行状态");}
    if(!state.paused&&reading)pumpSpeech();
    if(route==="models"){
      if(changed||modelChanged||policyChanged)refreshPage();
      syncLibraryProgress();
    }else if(route==="settings"){
      if(policyChanged)refreshPage();
    }else if((changed&&["api","tts"].includes(route))||
             ((changed||modesChanged)&&["chat","asr","video","generate"].includes(route)))refreshPage();
    shell();return;
  }
  if(type==="fatal"){lastError=e.message;ready=false;shell();return;}
  if(type==="error"||type==="notice")return toast(e.message);
  if(type==="released")return toast("已暂停 · "+e.exited+" 个推理进程已退出");
  if(type==="settings")return go("settings");
  if(type==="showModels")return go("models");
  if(type==="showSpeech")return go("tts");
  if(type==="newChat")return newChat();
  if(type==="playing"){audioPlaying=e.id;syncSpeech();return;}
  if(type==="liveSpeech"){
    const job=jobBy(e.id);
    if(job){
      job.live=e;
      if(job.direct){readerEvent(job,e.phase);return;}
      if(job===speech.task){syncSpeech();if(route!=="tts")shell();}
      if(e.phase==="unavailable")toast("无法流式播放，合成完成后仍可试听或保存 WAV");
    }
    return;
  }
  if(type==="file"){
    const target=recordedFor[e.id]; delete recordedFor[e.id];
    if(target?.thread)return spokenFile(target,e.id);
    if(target){
      submit("asr",{model:current("asr"),file:e.id,language:"auto",simplified:true},{dictate:target});
      if(route==="chat")syncComposer();
    }else{
      recognition.file=e;recognition.task=null;
      if(e.recorded)runASR();else if(route==="asr")transcribe();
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
    updateTimer();return;
  }
  let task=jobBy(e.id);
  if(!task&&type==="queued"&&e.kind==="quantize"){
    task={id:e.id,kind:e.kind,model:e.model,bits:e.bits,time:new Date().toLocaleTimeString("zh-CN",{hour12:false})};
    jobs.unshift(task);
    if(e.id.startsWith("auto-"))toast("Auto 已安排 4 位量化，可在模型库取消");
  }
  if(!task){if(type==="failed")toast(e.message);return;}
  if(type==="frame"||type==="videoInfo"){movieEvent(task,e);return;}
  if(type==="delta"){
    task.text+=e.text;
    if(task===reading?.source)queueAnswer(task,false);
    if(!task.paint){
      task.paint=true;
      requestAnimationFrame(()=>{task.paint=false;updateAnswer(task);});
    }
    return;
  }
  task.status=type;
  if(type==="done"){
    Object.assign(task,e);
    if(task.kind==="tts"&&!task.direct)speech.last[task.model]=task;
    if(task.greeting && profile.first){profile.first=false;post("greeted");}
    if(task.dictate)handoff(e.text,"chat","听写内容",{thread:task.dictate,dictate:true});
  }
  if(["done","cancelled","failed"].includes(type))finishSpokenTask(task);
  if(type==="started"){task.choice=task.greeting&&task.auto?"首轮使用内置模型 · 后续按偏好选择":e.choice;task.model=e.model;task.bits=e.bits;task.label="正在启动";}
  if(type==="stage"){
    task.label=e.label;
    if(task.kind==="tts"&&e.deferred)task.requeuedAt=performance.now();
    if(task.kind==="tts"&&e.timing)task.setup=e.timing;
    if(e.resumed)task.resumed=e.resumed;
    if(e.bits)task.bits=e.bits;
  }
  if(task.kind==="quantize"){
    if(type==="done")toast(modelLabel(e.model,e.bits)+" 已生成 · "+mb(e.bytes)+(e.useAuto?" · Auto 已启用":" · 下次任务生效"));
    if(type==="cancelled")toast("已取消量化，源文件未改变");
  }
  if(type==="failed"){task.error=e.message;toast(e.message);}
  if(task.kind==="video"||task.fromVideo)movieEvent(task,e);
  if(task.kind==="generate")motionEvent(task,e);
  if(task.kind==="chat")updateAnswer(task);
  if(route==="tts"&&task===speech.task)syncSpeech();
  if(route==="asr"&&task===recognition.task)refreshPage();
  if(route==="chat"&&task.dictate)syncComposer();
  if(route==="queue")updateQueue();
}
window.mica={receive};
go("chat");
