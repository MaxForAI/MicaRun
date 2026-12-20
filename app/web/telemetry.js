"use strict";
function workerDetails(){
  const rows=Object.entries(state.workers||{});
  if(!rows.length)return "";
  const clients={chat:modelLabel(state.warm,state.warmBits)||L("正在加载")};
  return '<div class="box workerTable">'+rows.map(([kind,pid])=>{
    const job=state.tasks.find(t=>t.kind===kind&&t.running);
    const info=state.precision;
    let label=clients[kind]||names[kind], note=statusText(job?.stage)||L("准备退出");
    if(kind==="chat"&&state.warm){
      if(info?.level){
        const base=modelBy(state.warm)?.title||state.warm;
        label=base+(info.scope==="experts"?(info.level===2?(" "+L("· 极简档")):(" "+L("· 轻量档"))):(" "+L("· 部分前馈")+" ")+info.bits+(" "+L("位")));
      }
      if(!job)note=(L("空闲 · 约")+" ")+Math.max(0,state.idle-state.idleFor)+(" "+L("秒后卸载"));
    }
    if(kind==="tts"&&state.warmVoice&&!job){
      label=modelBy(state.warmVoice)?.title||state.warmVoice;
      if(state.voiceLightweight&&state.warmVoice===voiceFish)label+=(" "+L("· 混合 4 位"));
      note=(L("可复用 · 约")+" ")+Math.max(0,state.voiceIdle-state.voiceIdleFor)+(" "+L("秒后卸载"));
    }
    if(job?.model&&kind!=="chat"){
      label=systemModel(job.model)?.title||modelLabel(job.model,job.finalBits||job.bits);
      if(kind==="tts"&&job.lightweight)label=job.model===voiceFish?
        (modelBy(job.model)?.title||job.model)+(" "+L("· 混合 4 位")):label+(" "+L("· 6 步"));
      if(kind==="asr")label+=" · CPU";
    }
    if(kind==="quantize"&&job?.model)label=(L("本地量化 ·")+" ")+modelLabel(job.model,job.bits);
    if(kind==="generate"&&job?.cursor===3&&job?.finalBits===6)label+=(" "+L("· 末步局部 6 位"));
    const charge=job?.charge?(" "+L("· 预留")+" ")+mb(job.charge):"";
    return `<div class="workerRow">${icon(kind,18)}<div><strong>${esc(label)}</strong><small>${esc(note)}${charge}</small></div>
       <div><strong>${mb(state.footprints[kind])}</strong><small>PID ${esc(pid)}</small></div></div>`;
  }).join("")+"</div>";
}
