"use strict";
const starter="gemma3-270m-dwq";
let recommendLanguage="";
const profileLanguage=()=>recommendLanguage||(language.active==="zh-Hans"?"zh":language.active);
let profile={sample:{},first:true,current:"",recommended:"",alternatives:[]};

function deviceCard(compact=false){
  if(!ready||!profile.chip)return "";
  const sample=profile.sample, name=profile.recommended, model=modelBy(name);
  const here=state.installed.includes(name), busy=profile.current;
  const measured=!!sample.tps;
  const label=esc(profile.chip)+" · "+GiB(profile.total);
  const action=busy?button("skipProbe",L("跳过"),"","control"):
    !measured||(compact&&profile.provisional)?button("measure",L("重新检测"),"chip","control",state.paused?"disabled":""):
    !here&&model?button("download",(L("下载")+" ")+mb(model.bytes),"download","primary compact",
                         'data-id="'+name+'" '+(storeState.transfer||state.paused?"disabled":"")):
    name!==starter?button("use",L("用于对话"),"right","control",'data-id="'+name+'"'):
    compact?button("openModels",L("查看模型"),"right","control"):"";
  const summary=busy?L("正在用内置 270M 实测…"):
    measured?((L("270M 实测")+" ")+Math.round(sample.tps)+" tok/s"):L("暂未测速");
  const title=busy?L("检测本机推理性能"):!measured?L("内置模型随时可用"):
    name===starter?L("建议继续使用内置模型"):(L("推荐")+" ")+esc(modelLabel(name,profile.recommendedBits));
  const detail=busy?L("全程离线，可直接发送消息。"):
    esc(L(profile.message||profile.reason||""));
  const info=!compact&&measured?("<div class=\"deviceMore\"><span>"+L("最近一次检测 ·")+" ")+sample.tokens+
    (" "+L("tokens · 首字")+" ")+sample.ms+(" "+L("ms · MLX 峰值")+" ")+mb(sample.peak)+'</span>'+
    button("measure",L("重新检测"),"chip","flat",state.paused||busy?"disabled":"")+'</div>':"";
  return '<section class="deviceCard'+(compact?' smallCard':'')+'"><div class="deviceRow"><div class="deviceText">'+
    '<div class="deviceFacts">'+icon("chip",15)+label+'<i></i>'+summary+'</div><strong>'+title+
    '</strong><div class="deviceDetail">'+detail+'</div></div>'+action+'</div>'+info+'</section>';
}
function renderProfile(){
  const card=$("recommend");
  if(!card)return;
  const onlyStarter=chat.selected===starter||chat.selected==="auto"&&state.installed.includes(starter)&&
    (profile.first||!models.some(m=>m.id!==starter&&m.kind==="chat"&&autoMember(m)&&usable(m.id)));
  setMarkup(card,profile.first&&chat.selected==="auto"?deviceCard(true):"");
  const tools=onlyStarter&&ready?
    button("sayHello",L("打个招呼"),"chat","prompt")+
    button("hardware",L("查看本机性能"),"chip","prompt")+
    button("openModels",L("浏览模型"),"models","prompt"):
    prompts.map(([g,l],i)=>button("prompt",l,g,"prompt",'data-preset="'+i+'"')).join("");
  setMarkup($("quickStart"),tools);
}
function receiveProfile(e){
  profile=e;
  if($("dialog").open&&$("hardwareSuggestion"))refreshSuggestion();
  if(route==="models")refreshPage();
  if(route==="chat"){renderProfile();syncComposer();}
}
const profileActions={
  measure:()=>{$("dialog").close();post("profile",{force:true});},
  skipProbe:()=>{$("dialog").close();post("cancel",{id:profile.current});},
  openModels:()=>go("models")
};
