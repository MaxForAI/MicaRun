"use strict";
function workerDetails(){
  const rows=Object.entries(state.workers||{});
  if(!rows.length)return "";
  const clients={asr:"Whisper Base · CPU",tts:"macOS 本地语音",video:"Vision · AVFoundation",
                 generate:"FastMetal 1.3B QAD",chat:modelLabel(state.warm,state.warmBits)||"正在加载"};
  return '<div class="box workerTable">'+rows.map(([kind,pid])=>{
    const job=state.tasks.find(t=>t.kind===kind&&t.running);
    const info=state.precision;
    let label=clients[kind]||names[kind], note=job?.stage||"准备退出";
    if(kind==="chat"&&state.warm){
      if(info?.level){
        const base=modelBy(state.warm)?.title||state.warm;
        label=base+(info.scope==="experts"?(info.level===2?" · 极简档":" · 轻量档"):" · 部分前馈 "+info.bits+" 位");
      }
      if(!job)note="空闲 · 约 "+Math.max(0,state.idle-state.idleFor)+" 秒后卸载";
    }
    if(kind==="asr"&&job?.bits)label=modelLabel("whisper-base",job.bits)+" · CPU";
    if(kind==="quantize"&&job?.model)label="本地量化 · "+modelLabel(job.model,job.bits);
    if(kind==="generate"&&job?.cursor===3&&job?.finalBits===6)label+=" · 末步局部 6 位";
    const charge=job?.charge?" · 预留 "+mb(job.charge):"";
    return `<div class="workerRow">${icon(kind,18)}<div><strong>${esc(label)}</strong><small>${esc(note)}${charge}</small></div>
       <div><strong>${mb(state.footprints[kind])}</strong><small>PID ${esc(pid)}</small></div></div>`;
  }).join("")+"</div>";
}
