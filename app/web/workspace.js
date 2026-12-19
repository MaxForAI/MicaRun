"use strict";
const policies=[
  ["balanced","均衡","任务相近时复用已加载的模型。"],
  ["quality","智能优先","优先考虑与任务相近的中英文样例表现。"],
  ["speed","性能优先","根据首字和生成速度估算耗时，优先用本机记录。"]
];
function prefs(){
  const current=policies.find(([k])=>k===state.preference)||policies[0];
  const choices=policies.map(([id,label,hint])=>
    `<button type="button" title="${hint}" data-action="policy" data-policy="${id}" aria-pressed="${id===current[0]}" ${state.conserve?"disabled":""}>${label}</button>`);
  return `<div class="policy"><div class="segments" id="preference" role="group" aria-label="自动选择策略">${choices.join("")}</div>
    <label><input type="checkbox" id="conserve" ${state.conserve?"checked":""}> 优先节省内存</label></div>`;
}
function policyNote(){
  return (state.conserve?"优先选择占用更小的版本。":policies.find(([id])=>id===state.preference)?.[2]||"")+"仅从已安装的自动候选中选择，手动指定优先。";
}
function pause(){
  const models=Object.keys(state.workers).filter(k=>!state.tasks.some(t=>t.kind===k&&t.running)).length;
  const busy=!!(recording||requesting);
  modal(`<h3>内存管理</h3><p>${state.tasks.length} 项任务 · ${models} 个闲置进程 · 工作进程占用 ${mb(totalUsed())}</p>
    <div class="memoryChoices">
      ${button("idleOnly","只释放闲置模型","minus","control")}<small>保持接单，继续正在进行的任务。</small>
      ${button("holdQueue","暂停并保留进度","pause","control",busy?"disabled":"")}
      <small>${busy?"请先结束录音。":"仅本次会话有效。转写、系统语音和量化可能重跑。下载可单独继续。"}</small>
      ${button("askStop","停止任务并释放","stop","flat danger")}<small>取消本次任务、录音和进行中的下载，停止接单。</small>
    </div>${dialogEnd("","关闭")}`);
}
function releaseReport(r){
  const title=({idleOnly:"已释放闲置模型",idle:"空闲自动释放",pressure:"内存压力释放",suspended:"暂停并释放"})[r.cause]||"已停止任务";
  const kinds=Object.keys(r.before).map(k=>names[k]||k).join("、");
  const free=r.availableBefore!=null&&r.availableAfter!=null?" · 整机可用估算 "+mb(r.availableBefore)+" → "+mb(r.availableAfter):"";
  return `<div class="receipt">${icon("check",17)}<span>${esc(title)} · 退出 ${r.exited} 个进程${kinds?"（"+esc(kinds)+"）":""}，停止前占用 ${mb(footprint(r.before))}，耗时 ${r.elapsedMs} ms${free}</span></div>`;
}
let waitingIdle=false;
const workspaceActions={
  policy:b=>post("settings",{preference:b.dataset.policy}),
  idleOnly:()=>{$("dialog").close();waitingIdle=true;post("releaseIdle");},
  holdQueue:()=>{$("dialog").close();post("suspend");},
  askStop:()=>modal(`<h3>停止任务并释放内存？</h3>
    <p>正在执行和排队的任务、录音及进行中的下载都会取消。已显示的回答、已安装的模型与已保存的音色保留。未完成的任务需要重新运行。</p>
    ${dialogEnd(button("confirm","停止并释放","stop","destructive"),"继续运行")}`)
};
