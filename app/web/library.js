"use strict";
let storeState={items:{}, transfer:null, error:"", failed:""};
function modelLabel(id) {
  const model=modelBy(id);
  if(!model) return id||"";
  return model.title+(model.kind==="chat"?" · "+model.bits+" bit":"");
}
function autoLabel(){
  const available=models.filter(m=>m.kind==="chat"&&!m.manualOnly&&state.installed.includes(m.id));
  if(!ready)return "准备中";
  if(!available.length)return "暂无可用模型";
  return available.length>1?"按内存和偏好自动选择":modelLabel(available[0].id);
}
function receiveStore(e){
  if(e.event==="progress"){
    storeState.transfer=e;
    refreshProgress();
    if(route==="generate")syncMotion();
    return;
  }
  storeState.items=e.items;
  storeState.transfer=e.transfer;
  if(e.result==="failed"){
    storeState.error=e.message;
    storeState.failed=e.name;
  }else if(e.result||e.transfer){
    storeState.error=storeState.failed="";
  }
  if(e.message)toast(e.message);
  if(e.result==="installed"||e.result==="removed")post("refreshProfile");
  renderProfile();
  if(route==="models")library();
  if(route==="generate")syncMotion();
}
function refreshProgress(){
  const f=storeState.transfer;
  if(!f||!$("installProgress"))return;
  const percent=Math.floor(f.bytes/f.total*100);
  $("installProgress").style.width=percent+"%";
  $("installBytes").textContent=percent>=100?"正在校验文件…":mb(f.bytes)+" / "+mb(f.total)+" · "+percent+"%";
}
function modelRow(m){
  const name=m.id, readyHere=state.installed.includes(name), audio=m.kind==="asr", motion=m.kind==="generate";
  const managed=storeState.items[name]==="managed", attr='data-id="'+name+'"';
  const active=storeState.transfer?.name===name;
  const unavailable=storeState.transfer||state.paused||!ready;
  let detail=(motion?"视频生成 · MLX · 8 bit DiT":audio?"语音转写 · CPU · 多语种":"对话 · MLX · "+m.bits+" bit")+" · "+mb(m.bytes);
  let tools="";
  if(readyHere){
    detail+=" · "+(m.bundled?"内置":"已安装")+(state.warm===name?" · 已加载":"");
    if(managed)tools+=button("remove","移除","","flat danger",attr+(storeState.transfer?" disabled":""));
    tools+=button("use",motion?"生成短片":audio?"开始转写":"用于对话","right","control",attr);
  }else if(m.bundled){
    detail+=" · 内置文件缺失或损坏";
    tools='<small>请重新安装应用</small>';
  }else if(storeState.items[name]==="external"){
    detail+=" · 目标目录含其他文件";
    tools=button("modelFolder","查看目录","folder");
  }else if(active){
    detail='<span id="installBytes"></span><span class="track install"><i id="installProgress"></i></span>';
    tools=button("stopDownload","取消","x");
  }else{
    if(m.localOnly){
      detail+=" · 实验版 · 选择 P14 分片和分词器目录";
      if(storeState.failed===name)detail+='<br><span class="danger">'+esc(storeState.error)+'</span>';
      tools=button("importBank","本地导入","folder","control",attr+(unavailable?" disabled":""));
    }else{
    detail+=" · "+(motion?"含文字编码器、去噪和解码模型":name==="qwen3-06-8bit"?"同尺寸，更高精度":m.manualOnly?
      (profile.alternatives?.includes(name)?"内存匹配，手动启用":"优先检查内存，手动启用"):"更大的指令模型");
    if(storeState.failed===name)detail+='<br><span class="danger">'+esc(storeState.error)+'</span>';
    const action=managed?"重新安装":storeState.failed===name?"重试":"下载";
    tools=button("download",action,"download","control",attr+(unavailable?" disabled":""));
    }
  }
  return field('<span class="modelicon">'+icon(motion?"generate":audio?"asr":"models")+'</span>'+esc(m.title),detail,
               '<div class="row model-actions">'+tools+'</div>');
}
function library(){
  const scroll=$("page").querySelector(".scroll")?.scrollTop||0;
  const available=models.filter(m=>m.bundled||state.installed.includes(m.id));
  const extra=models.filter(m=>!m.bundled&&!state.installed.includes(m.id));
  const note=models.filter(m=>!m.localOnly&&!m.optional).every(m=>m.bundled)?
      (models.some(m=>m.kind==="generate"&&m.bundled)?"已内置三个对话版本、语音识别和视频生成。":"已内置三个对话版本和语音识别。"):
      "可选模型从 Hugging Face 下载，校验后保存在本机。";
  panel(detailBar("本机模型","选择对话精度，管理语音和视频模型。")+
    deviceCard()+'<div class="box controls">'+field("自动选择","按可用内存选择已安装的版本。手动指定后不自动切换。",prefs())+
    '</div><h3 class="sectionTitle">本机可用</h3><div class="box controls">'+
    available.map(modelRow).join("")+
    field('<span class="modelicon">'+icon("tts")+'</span>macOS 系统语音',"语音合成 · 使用本机声音",button("goTts","开始朗读","right","control"))+
    '</div>'+(extra.length?'<h3 class="sectionTitle">可选下载与导入</h3><div class="box controls">'+extra.map(modelRow).join("")+'</div>':"")+
    '<p class="description">'+note+'切换版本会重新加载模型，并重新处理当前对话的历史内容。</p>');
  preferences();
  refreshProgress();
  $("page").querySelector(".scroll").scrollTop=scroll;
}
function modelDialog(name,remove){
  const m=modelBy(name);
  if(!m||m.bundled)return;
  const message=remove?
    (m.localOnly?"移除本应用管理的 "+mb(m.bytes)+" 副本。原始目录不会改变。需要时可再次导入。":"从本机删除此版本的 "+mb(m.bytes)+" 模型文件。需要时可以重新下载，已有对话仍会保留。"):
    "将从 Hugging Face 下载约 "+mb(m.bytes)+" 的文件至本机。仅下载目录中固定的版本，不发送对话。取消后再次下载会重新开始。";
  $("dialog").innerHTML='<h3>'+esc(modelLabel(name))+'</h3><p>'+message+
    '</p><div class="model-source">'+esc(m.repository)+(m.kind==="generate"?" + PandacatAI/umt5-xxl-enc-mlx-q8":"")+" · "+esc(m.license.toUpperCase())+
    '</div><div class="row"><div class="spacer"></div>'+button("close","取消")+
    button(remove?"confirmRemove":"confirmInstall",remove?"移除模型":"开始下载",remove?"":"download",
           remove?"control danger":"primary",'data-id="'+name+'"')+'</div>';
  $("dialog").showModal();
}
const modelActions={
  importBank:()=>{
    $("dialog").innerHTML='<h3>导入 35B 弹性权重</h3><p>仅兼容本地 P14 分片和匹配的 Qwen3.6 分词器。将校验并复制约 14 GB 数据。原始文件不变。需手动选择模型，自动调度不会加载它。</p><div class="row"><div class="spacer"></div>'+button("close","取消")+button("chooseBank","选择目录","folder","primary")+'</div>';
    $("dialog").showModal();
  },
  chooseBank:()=>{$("dialog").close();post("importBank");},
  download:b=>modelDialog(b.dataset.id,false),
  remove:b=>modelDialog(b.dataset.id,true),
  stopDownload:()=>post("stopDownload"),
  confirmInstall:b=>{$("dialog").close();post("download",{model:b.dataset.id});},
  confirmRemove:b=>{$("dialog").close();post("removeModel",{model:b.dataset.id});},
  modelFolder:()=>post("modelFolder")
};
