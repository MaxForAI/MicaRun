"use strict";
// A spoken turn owns its ASR and chat, a reader owns one player at a time.
// Identity checks keep late audio and transcripts from a previous turn out.
let turn=null,reading=null,holding=false;
const currentVoiceName=()=>voiceBy(pickedVoice)?.name||modelName(current("tts"));
function syncTalk(){
  const b=$("pushTalk");
  if(b){
    const busy=!!(recording||requesting);
    const hidden=!usable(current("asr"))&&!holding;
    if(b.hidden!==hidden)b.hidden=hidden;
    setDisabled(b,!ready||state.paused||(!holding&&busy));
    b.classList.toggle("holding",holding);
    if(b.getAttribute("aria-pressed")!==String(holding))b.setAttribute("aria-pressed",String(holding));
    const action=holding?L("松开发送"):turn||reading?L("按住插话"):L("按住说话");
    setText(b,action);
    const description=holding?action:action+L("，松开发送");
    if(b.getAttribute("aria-label")!==description)b.setAttribute("aria-label",description);
    const title=(L("松开自动发送并朗读 ·")+" ")+currentVoiceName()+(" "+L("· 按 Esc 停止"));
    if(b.title!==title)b.title=title;
    if(!busy&&(turn||reading)){
      const t=turn?.asr, pending=state.tasks.find(j=>j.id===(running(t)?t?.id:turn?.answer?.id));
      const phase=running(t)?L("转写中"):reading?.task?L("朗读中"):turn?L("回答中"):L("准备朗读");
      setText($("dictation"),pending&&!pending.running&&statusText(pending.stage)||phase);
    }
  }
  if(!reading&&$("voiceHint")?.textContent.startsWith(L("正在试听")))$("voiceHint").textContent=L("选择喜欢的音色，保存后也能在对话里使用。");
  const el=document.querySelector("[data-action=tryVoice]");
  if(el)setMarkup(el,reading?.preview?icon("stop",15)+L("停止"):icon("volume",15)+L("试听"));
}
function cancelTurn(){
  const old=turn;
  turn=null;
  for(const t of [old?.asr,old?.answer])if(running(t))post("cancel",{id:t.id});
  stopReading();
  shell();
}
function beginTalk(){
  if(holding||recording||requesting||state.paused||!ready)return;
  if(!usable(current("asr"))||!hasVoice(speechParams())||!usable(chat.selected)){
    return toast(L("请在场景中选择可用的转写、对话和朗读模型"));
  }
  const old=turn?.answer;
  cancelTurn();
  post("stop");
  if(activeChat()&&activeChat()!==old&&!activeChat().background)toast(L("对话仍在进行，语音提问将排队。可将原对话转到后台。"));
  holding=true;
  turn={thread:chat,model:chat.selected,params:speechParams()};
  record("talk");
}
function releaseTalk(discard=false){
  if(!holding)return;
  holding=false;
  if(discard||requesting){
    delete recordedFor[requesting||recording];
    post("discardRecord");
    cancelTurn();
    if(!discard)toast(L("麦克风准备中，请在授权后重新按住说话"));
  }else{
    if(turn)turn.released=performance.now();
    post("stopRecord");
  }
  syncTalk();
}
function bindTalk(){
  const b=$("pushTalk");
  b.onpointerdown=e=>{
    if(e.button!==0||!e.isPrimary)return;
    e.preventDefault();
    b.setPointerCapture(e.pointerId);
    beginTalk();
  };
  b.onpointerup=e=>{if(e.isPrimary)releaseTalk();};
  b.onpointercancel=b.onlostpointercapture=()=>releaseTalk(true);
  b.onkeydown=e=>{if([" ","Enter"].includes(e.key)){e.preventDefault();if(!e.repeat)beginTalk();}};
  b.onkeyup=e=>{if([" ","Enter"].includes(e.key)){e.preventDefault();releaseTalk();}};
  b.onblur=()=>{if(holding)releaseTalk(true);};
}
window.addEventListener("blur",()=>releaseTalk(true));
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"&&!inIME(e)&&e.target!==justCommitted&&!menuOpen()&&!$("dialog").open&&(turn||reading)){
    e.preventDefault();if(holding)releaseTalk(true);else cancelTurn();
  }
});
function spokenFile(target,id){
  if(target!==turn)return;
  target.asr=submit("asr",{model:current("asr"),voiceTurn:true,file:id,language:"auto",simplified:true},{spoken:target});
  shell();
}
function heard(t){
  const ctx=t.spoken;
  if(ctx!==turn)return;
  const text=t.text.trim();
  if(t.status!=="done"||!text){
    if(t.status==="done")toast(L("没有听清，请重新按住说话。"));
    return cancelTurn();
  }
  if(deferSpeech(()=>heard(t)))return;
  if(chat!==ctx.thread||route!=="chat"||text.length>3200||state.paused){
    cancelTurn();
    return handoff(text,"chat",L("语音提问"),{confirm:true});
  }
  // A pending text answer and a typed draft stay in their original chat.
  if(activeChat()||chat.draft){
    chat=fresh();chat.selected=ctx.model;chats.unshift(chat);
    go("chat");
  }
  ctx.answer=submitQuestion(text,true);
  startReading(ctx.params,ctx.answer);
  shell();
}
function stopReading(){
  const r=reading;
  reading=null;
  if(!r)return;
  if(running(r.task))post("cancel",{id:r.task.id});
  post("stop");
  if(r.source===turn?.answer&&turn&&!running(turn.answer))turn=null;
  shell();syncTalk();
}
function startReading(params,source=null,preview=false){
  stopReading();
  reading={source,params,preview,queue:[],cursor:0,closed:false,task:null};
  shell();syncTalk();
}
function spokenText(text,closed){
  // Keep fenced code and private reasoning out of the player, including
  // when tag boundaries arrive in separate deltas.
  let body=text.replace(/<think>[\s\S]*?(?:<\/think>|$)/gi,"")
    .replace(/```[\s\S]*?(?:```|$)/g,"");
  if(!closed)body=body.replace(/<(?:t(?:h(?:i(?:n(?:k)?)?)?)?)?$/i,"");
  return body.replace(/^\s*(?:#{1,6}|[-*])\s+/gm,"").replace(/[*`_]/g,"")
    .replace(/!?\[([^\]]+)\]\([^)]+\)/g,"$1");
}
function queueAnswer(t,closed){
  const r=reading;
  if(!r||r.source!==t)return;
  if(t.status==="cancelled"||t.status==="failed")return stopReading();
  if(!closed&&!/[。！？.!?\n]/.test(t.text.slice(-12))&&t.text.length-r.cursor<4600)return;
  let body=t.text;
  if(t.model==="deepseek-r1-distill-15b-4bit"){
    // This template may omit the opening think tag.
    if(!closed)return;
    body=body.split("</think>").at(-1);
    if(t.finish==="length"&&!t.text.includes("</think>"))body="";
  }
  const parts=body.slice(r.cursor);
  let end=0;
  for(const m of parts.matchAll(/(?:[。！？!\n?]+|[.](?=\s|$))[”’」)]*/g)){
    if(!closed&&m[0]==="."&&m.index===parts.length-1)break;
    end=m.index+m[0].length;
  }
  if(closed)end=parts.length;
  if(!end&&parts.length>=4600)end=safeBoundary(parts,4550);
  // Keep raw offsets stable when markup spans sentences.
  if(!closed&&end){
    const portion=body.slice(0,r.cursor+end);
    if((portion.match(/```/g)||[]).length%2||portion.lastIndexOf("<think>")>portion.lastIndexOf("</think>"))return;
  }
  if(end)enqueueSpeech(spokenText(parts.slice(0,end),closed),r.params);
  r.cursor+=end;r.closed=closed;
  pumpSpeech();
}
function enqueueSpeech(text,params){
  for(const chunk of textChunks(text.trim(),4800)){
    if(chunk.trim())reading.queue.push({params,text:chunk});
  }
}
function speakDirect(text,params=speechParams(),preview=false){
  if(!ready||state.paused)return toast(L("请先恢复任务"));
  if(!hasVoice(params))return toast(L("请先在语音合成中选择可用的模型与音色"));
  if(turn)cancelTurn();
  startReading(params,null,preview);
  enqueueSpeech(spokenText(text,true),params);
  reading.closed=true;
  pumpSpeech();
}
function pumpSpeech(){
  const r=reading;
  if(!r||r.task||state.paused)return;
  const entry=r.queue.shift();
  if(!entry){
    if(r.closed){
      if(turn?.answer===r.source)turn=null;
      reading=null;shell();syncTalk();
    }
    return;
  }
  const {params,text}=entry;
  if(r.comparing&&$("voiceHint")){
    const table=params.model===voiceQwen?voiceBook.qwen:voiceBook.kokoro;
    $("voiceHint").textContent=(L("正在试听 ·")+" ")+table[params.voice]+"（"+(r.compareCount-r.queue.length)+" / "+r.compareCount+"）";
  }
  r.task=submit("tts",{...params,text,stream:true,voiceTurn:true,direct:true},
                {direct:true,stream:true,requestedAt:performance.now()});
  syncTalk();
}
function readerEvent(job,phase){
  const r=reading;
  if(!r||job!==r.task)return;
  if(phase==="drained"){
    r.task=null;pumpSpeech();
  }else if(["stopped","unavailable","cancelled","failed"].includes(phase)){
    if(phase==="unavailable")toast(L("无法播放，请检查音频输出设备。"));
    stopReading();
  }
}
function finishSpokenTask(task){
  if(task.spoken)heard(task);
  if(task.direct)readerEvent(task,task.status);
  if(task===reading?.source)queueAnswer(task,true);
  if(task===turn?.answer&&!reading){turn=null;shell();}
}
const talkActions={
  stopReading:()=>{if(holding)releaseTalk(true);else if(turn)cancelTurn();else stopReading();},
  asideChat:b=>{
    const task=jobBy(b.dataset.id);
    if(!running(task))return;
    task.background=true;post("background",{id:task.id});
    updateAnswer(task);toast(L("已转到后台，语音提问可以优先处理"));
  },
  readReply:b=>{
    const t=chat.history[b.dataset.i].task;
    if(reading?.reply===t)return stopReading();
    speakDirect(t.text.split("</think>").at(-1));
    if(reading)reading.reply=t;
  },
  editReply:b=>handoff(chat.history[b.dataset.i].task.text,"tts",L("对话回答"))
};
