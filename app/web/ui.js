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
let speech={text:"",voice:"auto",rate:190,fishRate:190,task:null,styles:{},last:{}};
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
  $("settingsLink").innerHTML=icon("settings",19)+names.settings;
  $("settingsLink").classList.toggle("chosen",route==="settings");
  $("title").textContent=names[route];
  recent();
}
function recent(){
  const entries=chats.filter(c=>c.history.length>0);
  $("recent").innerHTML=entries.length?`<div class="smalltitle">本次会话</div><div class="recentscroll">${entries.map(c=>`<button class="recent ${route==="chat" && chat===c?"selected":""}" data-chat="${c.id}">${esc(c.history[0].text.slice(0,60))}</button>`).join("")}</div>`:"";
}
function shell(){
  const stop=state.paused || state.releasing;
  const n=state.tasks.length;
  const queued=n>0&&state.tasks.every(t=>!t.running);
  if ($("taskCount")) $("taskCount").textContent=n || "";
  const used=totalUsed();
  $("machine").innerHTML=`<div class="mac">${icon("chip",17)}${esc(state.chip||"Apple Silicon")} <small>${GiB(state.total)}</small></div>
   <div class="track"><i style="width:${Math.min(100,used/(state.cap||1)*100)}%"></i></div>
   <div class="machine-info"><i class="dot ${stop || !ready?"idle":""}"></i>${stop?"已暂停":!ready?"连接中":queued?"排队中":state.warm||n?"运行中":"按需加载"}<span>${mb(used)}</span></div>`;
  $("toolbar").innerHTML=(route==="chat"?button("new","新对话","plus","flat")+'<span class="divider"></span>':"")+
      button(stop?(state.releasing?"wait":"resume"):"pause",state.releasing?"正在释放…":stop?"恢复接单":"暂停并释放",stop?"play":"pause",stop?"primary compact":"control",(!ready||state.releasing)?'disabled':"");
  $("banner").className="banner"+(lastError?" error":"");
  $("banner").textContent=lastError || (stop? (state.releasing?"正在结束受管任务并核验进程状态…":"已暂停接单，推理进程已退出。恢复后会按需加载。"):"");
  if(route==="chat" && $("send")) syncComposer();
  if(route==="queue") updateQueue();
  if(route==="video") movieStats();
  if(route==="generate") syncMotion();
  if(route==="tts" && $("speechStatus")) {
    const hint=speechStatus();
    if($("speechStatus").textContent!==hint)$("speechStatus").textContent=hint;
  }
}
function go(where) {
  if ((recording||requesting) && route!==where) { toast("请先结束录音");return; }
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
function chatView(){
  const choices=[["auto","自动选择"],...models.filter(m=>state.installed.includes(m.id)&&m.kind==="chat").map(m=>[m.id,choiceLabel(m)])];
  if(!choices.some(x=>x[0]===chat.selected)) choices.push([chat.selected,modelLabel(chat.selected)+" · 未安装"]);
  choices.push(["browse","管理更多模型…"]);
  $("page").innerHTML=`<div class="conversation" id="conversation"><div id="messages" class="inner"></div></div>
   <div class="composewrap inner"><div class="composer">
     <textarea id="input" rows="2" maxlength="16000" placeholder="输入消息，或点击麦克风说话…" aria-label="消息"></textarea>
     <div class="row"><div class="model-select">${icon("models",16)}${opt("model",chat.selected,choices)}</div><div class="spacer"></div>
     <small id="dictation"></small>${button("dictate","","mic","iconbutton",'id="mic" title="录音转文字" aria-label="录音转文字"')}${button("send","","send","send",'id="send" aria-label="发送"')}</div>
   </div><div class="privacy">${icon("lock",12)}只在本机处理 · 退出应用后清空对话</div></div>`;
  $("input").value=chat.draft;
  $("input").oninput=()=> {chat.draft=$("input").value; syncComposer();};
  $("input").onkeydown=e=>{
    if (e.key==="Enter" && !e.shiftKey && !e.isComposing && e.keyCode!==229) {
      e.preventDefault();
      if(!activeChat()) sendChat();
    }
  };
  $("model").setAttribute("aria-label","对话模型");
  $("model").onchange=()=>{
    if($("model").value==="browse")return go("models");
    chat.selected=$("model").value;remember("chat",chat.selected);renderProfile();syncComposer();
  };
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
  return `<div class="copytext">${format(t.text||"")}${running(t)?'<span class="cursor"></span>':""}</div>
    <div class="answerfoot"><small>${esc(status||"等待调度")}</small>${!running(t)&&t.text?button("copyReply","","copy","mini",'data-i="'+i+'" title="复制回答"')+button("readReply","","volume","mini",'data-i="'+i+'" title="转到语音合成"'):""}</div>`;
}
function updateAnswer(t){
  if(route!=="chat" || !$("message-"+t.id))return;
  const area=$("conversation"), nearEnd=area.scrollHeight-area.clientHeight-area.scrollTop<90;
  $("message-"+t.id).querySelector(".answer").innerHTML=answer(t,chat.history.findIndex(m=>m.task===t));
  if(nearEnd) area.scrollTop=area.scrollHeight;
  syncComposer();
}
function syncComposer(){
  const input=$("input"), active=activeChat(), busy=!!(recording||requesting);
  input.style.height="auto";
  input.style.height=Math.min(160, Math.max(input.scrollHeight,54))+"px";
  $("send").disabled=!active && (!ready||state.paused||busy||!chat.draft.trim());
  $("send").innerHTML=icon(active?"stop":"send",20);
  $("send").title=active?"停止生成":"发送 ↵";
  $("mic").classList.toggle("recording",busy);
  $("mic").disabled=!ready || state.paused || !!requesting;
  $("mic").innerHTML=icon(busy?"stop":"mic",19);
  $("model").disabled=!!active;
  if($("helloModel")) $("helloModel").textContent=chat.selected==="auto"?
      (profile.first&&state.installed.includes(starter)?modelLabel(starter):
       state.warm&&state.preference==="balanced"&&!modelBy(state.warm)?.manualOnly?
       modelLabel(state.warm,state.warmBits):autoLabel()):modelBy(chat.selected)?choiceLabel(modelBy(chat.selected)):chat.selected;
  if(chat.selected!=="auto"&&!state.installed.includes(chat.selected)&&!active) {
    $("send").disabled=true;
    $("send").title="模型不可用，请在菜单中重新选择";
  }
  if(!busy) $("dictation").textContent=jobs.some(t=>t.dictate===chat && running(t))?"正在转写…":"";
}
function sendChat(){
  const a=activeChat();
  if(a){post("cancel",{id:a.id});return;}
  if($("send").disabled)return;
  const text=chat.draft.trim();
  const messages=[];
  for(let i=0;i<chat.history.length;i+=2){
    const t=chat.history[i+1]?.task;
    if(t?.status==="done" && t.text){
      messages.push({role:"user",content:chat.history[i].text},{role:"assistant",content:t.text});
    }
  }
  messages.push({role:"user",content:text});
  const first=profile.first&&chat.selected==="auto"&&state.installed.includes(starter);
  const task=submit("chat",{messages,maxTokens:768,temperature:.4,model:first?starter:chat.selected},{greeting:profile.first});
  chat.history.push({role:"user",text},{role:"assistant",task});
  chat.draft="";$("input").value="";
  drawHistory();recent();$("input").focus();
}
function submit(kind,args,ext={},background=false) {
  const job={id:key(),kind,model:args.model,status:"pending",text:"",label:"等待调度",time:new Date().toLocaleTimeString("zh-CN",{hour12:false}),...ext};
  jobs.unshift(job);
  if(jobs.length>150) jobs=jobs.filter((j,i)=>i<100||running(j));
  post("submit",{id:job.id,kind,args,background});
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
  const voice=mac?field("系统声音","自动模式根据文稿选择中文或英文。",
    opt("voice",s.voice,[["auto","自动选择"],["Tingting","中文 · 婷婷"],["Samantha","英语 · Samantha"],["Meijia","中文 · 美佳"],["Daniel","英语 · Daniel"],["Karen","英语 · Karen"]])):
    `<label class="voiceStyle">声音描述 <small>选填</small><input id="instructions" type="text" maxlength="200"
      placeholder="${fish?"例如，像在播客里讲故事，语气轻松":"例如，温柔的女声，语速稍慢，像在读睡前故事"}" value="${esc(style)}"></label>`;
  const rate=mac?s.rate:s.fishRate;
  const speed=id===voiceVox?"":field("朗读速度",mac?"建议先使用默认语速试听。":"调整速度会同时改变音高。",
    `<label class="row"><input id="rate" aria-label="朗读速度" type="range" min="${mac?100:105}" max="310" step="5" value="${rate}"><small id="rateLabel"></small></label>`);
  panel(detailBar("让文字读出声","选择本机声音或下载语音模型。合成后可试听或保存为 WAV。")+`
    <section class="box controls modelPanel">${modelField("tts",busy)}${modelInstall("tts")}</section>
    <div class="box script"><textarea id="script" placeholder="输入要朗读的文字…" aria-label="朗读内容" maxlength="5000"></textarea>
      <div class="row">${button("example","填入示例","pen","flat")}<div class="spacer"></div><small id="count"></small></div></div>
    <div class="box controls" id="speechSettings">${voice}${speed}</div>
    <div id="speakActions" role="status"></div>`);
  bindModels(speechView);
  $("script").value=s.text;
  $("script").oninput=e=>{s.text=e.target.value;syncSpeech();};
  if($("voice"))$("voice").onchange=e=>s.voice=e.target.value;
  if($("instructions"))$("instructions").oninput=e=>s.styles[id]=e.target.value;
  if($("rate")){
    const setRate=()=>{
      const v=Number($("rate").value);
      if(mac)s.rate=v;else s.fishRate=v;
      $("rateLabel").textContent=mac?v+" 字/分钟":(v/190).toFixed(2)+" ×";
    };
    $("rate").oninput=setRate;setRate();
  }
  syncSpeech();
}
function startSpeech(){
  const id=current("tts"),s=speech;
  if(running(s.task)||!usable(id)||!s.text.trim()||state.paused)return;
  const params=id===voiceMac?{voice:s.voice,rate:s.rate}:
    {instructions:s.styles[id]||"",rate:id===voiceFish?s.fishRate:190};
  post("stop");
  s.task=submit("tts",{model:id,text:s.text,...params});
  syncSpeech();
}
function speechStatus(){
  const t=speech.task,id=current("tts");
  if(running(t)){
    const live=state.tasks.find(row=>row.id===t.id);
    return live&&!live.running?live.stage:t.label;
  }
  if(t?.error)return t.error;
  if(state.paused||!usable(id))return "";
  if(state.pressure==="critical")return "内存压力过高，任务会先排队。";
  if(id===voiceMac)return "";
  const reserve=packInfo(id).reservations?.[modelBy(id)?.bits];
  if(reserve>state.cap)return "模型超出本机内存预算，请选择较小的模型。";
  if(state.pressure==="warning")return "内存紧张，当前模型需要排队。可切换到系统语音。";
  return reserve?"预计需要 "+mb(reserve)+" 内存":"";
}
function syncSpeech(){
  if(route!=="tts"||!$("speakActions"))return;
  const t=speech.task,busy=!!running(t),done=t?.status==="done",id=current("tts");
  $("count").textContent=speech.text.length+" / 5000";
  for(const n of ["ttsModel","rate","voice","instructions"])if($(n))$(n).disabled=busy||!ready;
  const output=done?`<span class="done">${icon("check",16)}${esc(t.voice)} · ${t.duration.toFixed(1)} 秒${t.sampleRate?" · "+t.sampleRate/1000+" kHz":""}</span>
    ${button("preview",audioPlaying===t.id?"停止":"试听",audioPlaying===t.id?"stop":"play","control")}
    ${button("export","保存 WAV","download","control")}`:`<small id="speechStatus">${esc(speechStatus())}</small>`;
  const action=busy?button("cancel","取消","stop","control",'data-id="'+t.id+'"'):
    button("speak","合成语音","tts","primary",!usable(id)||!speech.text.trim()||!ready||state.paused?"disabled":"");
  $("speakActions").innerHTML=`<div class="row">${output}<div class="spacer"></div>${action}</div>`;
}
const prefs=()=>opt("preference",state.preference,[["balanced","均衡 · 优先复用"],["compact","节省内存"],["quality","优先较大版本"]]);
function preferences(){
  if($("preference")) $("preference").onchange=e=>post("settings",{preference:e.target.value});
  if($("adaptive")) $("adaptive").onchange=e=>post("settings",{adaptive:e.target.value!=="off",deep:e.target.value==="deep"});

  if($("idle")) $("idle").onchange=e=>post("settings",{idle:Number(e.target.value)});
}
function settingsView(){
  panel(detailBar("偏好设置","管理这台 Mac 上的本地推理。")+'<div class="box controls">'+
    field("文本模型闲置释放","任务完成后，若无新请求，等待指定时间再卸载。",opt("idle",state.idle,[[0,"每次用完"],[30,"30 秒"],[120,"2 分钟"],[300,"5 分钟"],[900,"15 分钟"]]))+
    field("默认模型策略","仅从已安装版本中选择。手动锁定后保持选择。",prefs())+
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
     ${stat("推理进程",String(Object.keys(state.workers).length),state.tasks.length?state.tasks.length+" 项任务":state.warm?"空闲，等待卸载":"按需加载")}
    </div>${workerDetails()}${r?`<div class="receipt">${icon("check",17)}${r.cause==="idle"?"空闲自动释放":r.cause==="pressure"?"内存压力释放":"上次手动释放"} · 退出 ${r.exited} 个进程，停止前占用 ${mb(footprint(r.before))}，耗时 ${r.elapsedMs} ms</div>`:state.reason?'<p class="description">'+esc(state.reason)+'</p>':""}`;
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
  if(requesting||state.paused)return;
  if(!usable(current("asr"))){
    if(origin==="chat")go("asr");
    return toast("请先选择已安装的转写模型");
  }
  const id=key();
  requesting=id;
  recordedFor[id]=origin==="chat"?chat:null;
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
function pause(){
  if(!state.tasks.length&&!recording&&!requesting&&!storeState.transfer){post("pause");return;}
  $("dialog").innerHTML=`<h3>暂停并释放内存？</h3><p>正在执行、排队的任务和下载会取消。已显示的回答会保留，未完成的任务需要重新运行。</p><div class="row"><div class="spacer"></div>${button("close","继续运行")}${button("confirm","暂停并释放","pause","primary")}</div>`;
  $("dialog").showModal();
}
const actions={
  new:newChat,send:sendChat,pause,
  confirm:()=>{$("dialog").close();post("pause");},
  close:()=>$("dialog").close(),
  resume:()=>post("resume"),cancel:b=>post("cancel",{id:b.dataset.id}),
  prompt:b=>{chat.draft=prompts[b.dataset.preset][2];$("input").value=chat.draft;syncComposer();$("input").focus();},
  dictate:()=>record("chat"),record:()=>record("asr"),
  copyReply:b=>post("copy",{text:chat.history[b.dataset.i].task.text}),
  readReply:b=>{speech.text=chat.history[b.dataset.i].task.text.slice(0,5000);go("tts");},
  pick:()=>post("pick",{id:key()}),transcribe:runASR,
  copyAsr:()=>post("copy",{text:recognition.task.text}),
  askAsr:()=>{chat.draft=recognition.task.text.slice(0,16000);go("chat");},
  example:()=>{speech.text="你好，我是 MicaRun。今天的语音和文字，都由这台 Mac 在本地处理。";$("script").value=speech.text;syncSpeech();$("script").focus();},
  speak:startSpeech,
  preview:()=>audioPlaying===speech.task.id?post("stop"):post("play",{id:speech.task.id}),
  export:()=>post("export",{id:speech.task.id}),goTts:()=>selectModel("tts",voiceMac),
  use:b=>{const m=modelBy(b.dataset.id);selectModel(m.kind,m.id);},
  ...profileActions,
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
    if(route==="chat")chatView();
    else if(route==="models")library();
    else if(route==="api")apiView();
    else if(route==="generate")motionView();
    else if(route==="settings")settingsView();
    else if(route==="tts")speechView();
    else if(route==="asr")transcribe();
    else if(route==="video")videoView();
    post("status");shell();return;
  }
  if(type==="state"){
    const modesChanged=JSON.stringify(state.precisionLibrary)!==JSON.stringify(e.precisionLibrary) || state.adaptive!==e.adaptive;
    const changed=state.paused!==e.paused || state.installed.join()!==e.installed.join();
    const changes=s=>JSON.stringify([s.warm,s.warmBits,s.precision?.level,s.tasks.filter(t=>["quantize","asr","generate","chat","tts"].includes(t.kind)).map(t=>[t.id,t.model,t.bits,t.running,t.finalBits])]);
    const modelChanged=modesChanged||changes(state)!==changes(e);
    if(state.paused&&!e.paused)$("toast").classList.remove("show");
    state=e;
    if((changed||modesChanged) && route==="chat")chatView();
    if((changed||modesChanged) && route==="asr")transcribe();
    if(route==="models"){
      if(changed||modelChanged)library();
      syncLibraryProgress();
    }
    if(changed && route==="api")apiView();
    if((changed||modesChanged) && route==="video")videoView();
    if((changed||modesChanged) && route==="generate")motionView();
    if(changed && route==="tts")speechView();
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
  if(type==="file"){
    const target=recordedFor[e.id]; delete recordedFor[e.id];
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
    if(!task.paint){
      task.paint=true;
      requestAnimationFrame(()=>{task.paint=false;updateAnswer(task);});
    }
    return;
  }
  task.status=type;
  if(type==="done"){
    Object.assign(task,e);
    if(task.kind==="tts")speech.last[task.model]=task;
    if(task.greeting && profile.first){profile.first=false;post("greeted");}
    if(task.dictate){
      task.dictate.draft=(task.dictate.draft+e.text).slice(0,16000);
      if(task.dictate===chat && route==="chat"){
        $("input").value=chat.draft;$("input").focus();
      }
    }
  }
  if(type==="started"){task.choice=e.choice;task.model=e.model;task.bits=e.bits;task.label="正在启动";}
  if(type==="stage"){
    task.label=e.label;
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
  if(route==="asr"&&task===recognition.task)transcribe();
  if(route==="chat"&&task.dictate)syncComposer();
  if(route==="queue")updateQueue();
}
window.mica={receive};
go("chat");
