"use strict";
const starter="gemma3-270m-dwq";
let profile={sample:{},first:true,current:"",recommended:"",alternatives:[]};

function deviceCard(compact=false){
  if(!profile.chip)return "";
  const sample=profile.sample, name=profile.recommended, model=modelBy(name);
  const here=state.installed.includes(name), busy=profile.current;
  const measured=!!sample.tps;
  const label=esc(profile.chip)+" · "+GiB(profile.total);
  const action=busy?button("skipProbe","跳过","","control"):
    !measured||(compact&&profile.provisional)?button("measure","重新检测","chip","control",state.paused?"disabled":""):
    !here&&model?button("download","下载 "+mb(model.bytes),"download","primary compact",
                         'data-id="'+name+'" '+(storeState.transfer||state.paused?"disabled":"")):
    name!==starter?button("use","用于对话","right","control",'data-id="'+name+'"'):
    compact?button("openModels","查看模型","right","control"):"";
  const summary=busy?"正在用内置 270M 实测…":
    measured?("270M 实测 "+Math.round(sample.tps)+" tok/s"):"暂未测速";
  const title=busy?"检测本机推理性能":!measured?"内置模型随时可用":
    name===starter?"建议继续使用内置模型":"推荐 "+esc(modelLabel(name));
  const detail=busy?"全程离线，可直接发送消息。":
    profile.message?esc(profile.message):esc(profile.reason);
  const info=!compact&&measured?'<div class="deviceMore"><span>最近一次检测 · '+sample.tokens+
    ' tokens · 首字 '+sample.ms+' ms · MLX 峰值 '+mb(sample.peak)+'</span>'+
    button("measure","重新检测","chip","flat",state.paused||busy?"disabled":"")+'</div>':"";
  return '<section class="deviceCard'+(compact?' smallCard':'')+'"><div class="deviceRow"><div class="deviceText">'+
    '<div class="deviceFacts">'+icon("chip",15)+label+'<i></i>'+summary+'</div><strong>'+title+
    '</strong><div class="deviceDetail">'+detail+'</div></div>'+action+'</div>'+info+'</section>';
}
function renderProfile(){
  const card=$("recommend");
  if(card)setMarkup(card,profile.first&&chat.selected==="auto"?deviceCard(true):"");
}
function receiveProfile(e){
  profile=e;
  if(route==="models")refreshPage();
  if(route==="chat"){renderProfile();syncComposer();}
}
const profileActions={
  measure:()=>{$("dialog").close();post("profile",{force:true});},
  skipProbe:()=>{$("dialog").close();post("cancel",{id:profile.current});},
  openModels:()=>go("models")
};
