"use strict";
// Startup contains only dates, task kinds, model IDs and progress. Restore
// the user's text into a view only after they select an individual record.
let savedWork=[];
function savedPosition(item){
  const n=item.cursor;
  if(!n)return L("从头开始");
  const total=item.total?" / "+item.total:"";
  switch(item.kind){
    case "chat":return n+" tokens";
    case "asr":return clockLabel(n)+(item.total?" / "+clockLabel(item.total):"");
    case "video":return n+total+" "+L("帧");
    case "generate":return L("已保存 {0} 个阶段",n);
    case "tts":return n+total+" "+L("段语音");
    case "quantize":return n+"%";
  }
  return "";
}
function showRecovery(){
  const hint=$("recoveryHint"), list=$("savedWork");
  if(hint)setMarkup(hint,savedWork.length&&route!=="queue"?
    button("showSaved",esc(L("有 {0} 项未完成的任务，查看进度",savedWork.length)),"queue","flat link"):"");
  if(!list)return;
  const rows=savedWork.map(item=>{
    const data='data-key="'+esc(item.key)+'"';
    const valid=!item.invalid;
    const date=valid?new Date(item.time*1000).toLocaleString(languageTag(),{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"}):"";
    const label=valid?names[item.kind]:L("无法读取的进度");
    const saved=valid?[modelName(item.model),savedPosition(item)].filter(Boolean).join(" · "):L("进度文件不完整或版本不兼容，请移除后重新开始。");
    const controls=button("deleteSaved",L("删除"),"","flat danger",data+(!ready?" disabled":""))+
      (valid?button("openSaved",L("继续"),"play","control",data+(state.paused||!ready?" disabled":"")):"");
    return field(esc(label)+' <small>'+esc(date)+'</small>',esc(saved),'<div class="savedActions">'+controls+'</div>');
  }).join("");
  setMarkup(list,rows?'<h3 class="sectionTitle">'+L("未完成的任务")+'</h3><div class="box controls">'+rows+
    '</div><p class="description">'+L("继续时加载原模型。媒体文件需留在原处，已完成的内容不会重复播放。")+'</p>':"");
}
function jobActions(job,live){
  if(!live)return icon(job.status==="done"?"check":"minus");
  const row=state.tasks.find(t=>t.id===job.id), data='data-id="'+esc(job.id)+'"';
  const canDefer=jobBy(job.id)&&row?.canBackground&&!job.background;
  return '<div class="savedActions">'+(canDefer?button("deferJob",L("转到后台"),"","flat link",data):"")+
    button("cancel",L("取消"),"x","control",data)+'</div>';
}
function loadSaved(e){
  const args=e.args,kind=e.kind;
  const job={id:e.id,kind,status:"pending",label:"等待调度",model:e.model,bits:e.bits,background:e.background,
    text:e.text,cursor:e.cursor,requestedAt:performance.now(),resumed:1,time:new Date().toLocaleTimeString(languageTag(),{hour12:false})};
  jobs.unshift(job);
  if(kind==="chat"){
    chat=fresh();
    chat.selected=args.model;
    job.auto=chat.selected==="auto";
    for(const message of args.messages){
      if(message.role==="user")chat.history.push({role:"user",text:message.content});
      if(message.role==="assistant")chat.history.push({role:"assistant",task:{id:key(),status:"done",archived:true,text:message.content}});
    }
    chat.history.push({role:"assistant",task:job});
    chats.unshift(chat);
  }else if(kind==="tts"){
    // Restore this editor's local selection without changing saved API or app defaults.
    localChoices.tts=args.model;
    applyVoice(args,false);
    Object.assign(speech,{text:args.text,task:job,playback:"wav"});
  }else if(kind==="asr"){
    localChoices.asr=args.model;
    recognition={file:{name:e.media},task:job,language:args.language,simplified:args.simplified};
  }else if(kind==="video"){
    localChoices.video=args.model;
    localChoices.videoAsr=args.audioModel;
    Object.assign(job,{frames:[],asrId:args.audioModel});
    film={file:{name:e.media},task:job,voice:null,step:args.step,audio:args.audio,query:"",tab:"frames"};
  }else if(kind==="generate"){
    localChoices.generate=args.model;
    Object.assign(job,{params:args,fraction:0});
    Object.assign(motion,{task:job,prompt:args.prompt,seed:String(args.seed),profile:args.profile,adaptive:args.adaptive});
  }
  go(kind==="quantize"?"models":kind);
}
const recoveryActions={
  showSaved:()=>go("queue"),
  deferJob:b=>{
    const job=jobBy(b.dataset.id);
    if(!running(job))return;
    job.background=true;
    post("background",{id:job.id});
    if(job.kind==="chat")updateAnswer(job);
    updateQueue();
  },
  openSaved:b=>{
    const key=b.dataset.key, item=savedWork.find(t=>t.key===key);
    if(!item||item.invalid)return;
    if(recording||requesting)return toast(L("请先结束录音"));
    const kind=item.kind;
    if((kind==="tts"&&running(speech.task))||(kind==="asr"&&running(recognition.task))||
       (kind==="video"&&movieBusy())||(kind==="generate"&&running(motion.task)))
      return toast(L("请等当前同类任务完成。"));
    if((kind==="tts"&&(speech.text||speech.task))||(kind==="asr"&&recognition.file)||
       (kind==="video"&&film.file)||(kind==="generate"&&motion.prompt)){
      return modal("<h3>"+L("恢复上次任务？")+"</h3><p>"+L("当前页面的文稿或结果将被替换，请先保存需要的内容。")+"</p>"+
        dialogEnd(button("confirmSaved",L("继续"),"","primary",'data-key="'+esc(key)+'"')));
    }
    post("restoreTask",{key});
  },
  confirmSaved:b=>{$("dialog").close();post("restoreTask",{key:b.dataset.key});},
  deleteSaved:b=>modal("<h3>"+L("删除这项进度？")+"</h3><p>"+L("已暂存的输入和计算结果会一起删除。原始文件和已安装模型不受影响。")+"</p>"+
    dialogEnd(button("confirmDeleteSaved",L("删除"),"","destructive",'data-key="'+esc(b.dataset.key)+'"'))),
  confirmDeleteSaved:b=>{$("dialog").close();post("discardTask",{key:b.dataset.key});}
};
