"use strict";
// Keep native controls independent of the content surface. Only update
// fields that changed. Never send uncommitted IME text or a full transcript.
let windowInfo=null,sidebarThreads=[];
function recent(){
  const threads=chats.filter(c=>c.history.length>0||c.draft).map(c=>({
    id:c.id,title:Array.from((c.history[0]?.text||(L("草稿 ·")+" ")+c.draft).replace(/\s+/g," ")).slice(0,60).join("")
  }));
  if(!sameData(threads,sidebarThreads)){
    sidebarThreads=threads;
    post("window",{threads});
  }
  syncWindow();
}
function syncWindow(){
  const stop=state.paused||state.releasing;
  const n=state.tasks.length,queued=n>0&&state.tasks.every(t=>!t.running);
  const used=totalUsed();
  const info={
    page:route,title:names[route],selected:route==="chat"&&sidebarThreads.some(t=>t.id===chat.id)?chat.id:route,
    badge:updateBadge(),locked:$("dialog").open,
    chip:state.chip||"Apple Silicon",total:GiB(state.total),used:mb(used),count:n,live:!!(ready&&!stop),
    fill:Math.min(1,used/(state.cap||1)),
    status:lastError?L("未连接"):stop?L("已暂停"):!ready?L("连接中"):queued?L("排队中"):n?L("运行中"):state.warmVoice?L("语音已就绪"):state.warm?L("模型已就绪"):L("按需加载"),
    playback:turn||reading?"stopReading":route!=="tts"&&livePlaying(speech.task)?"stopLive":"",
    readingTitle:turn?L("停止本轮"):reading?L("停止朗读"):L("停止播放"),
    manage:!!(ready&&!state.releasing),memoryAction:stop?"resume":"pause",
    memoryTitle:state.releasing?L("正在释放…"):stop?(state.suspended?L("继续任务"):L("恢复接单")):L("内存管理")
  };
  if(!sameData(info,windowInfo)){
    windowInfo=info;
    post("window",info);
  }
}
function navigateTo(id){
  if($("dialog").open)return;
  if(recording||requesting)return toast(L("请先结束录音"));
  if(composing)composing.blur();
  if(Object.hasOwn(views,id)){
    if(id!==route)go(id);
  }else{
    const thread=chats.find(c=>c.id===id);
    if(thread){chat=thread;go("chat");}
  }
}
function windowCommand(e){
  if($("dialog").open)return;
  if(e.event==="navigate")return navigateTo(e.key);
  if(e.event==="find"){
    if(!$("modelQuery")&&!$("movieSearch")&&!$("noteQuery"))navigateTo("models");
    const search=$("noteQuery")||$("modelQuery")||$("movieSearch");
    if(search){search.focus();search.select();}
    return;
  }
  if(["scenes","new","pause","resume","stopReading","stopLive"].includes(e.action))actions[e.action]();
}
new MutationObserver(()=>syncWindow()).observe(document.getElementById("dialog"),{attributes:true,attributeFilter:["open"]});
