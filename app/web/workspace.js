"use strict";
let policies;
localized(()=>{policies=[
  ["balanced",L("均衡"),L("任务相近时复用已加载的模型。")],
  ["quality",L("智能优先"),L("优先参考当前语言和任务的本机检查结果。")],
  ["speed",L("性能优先"),L("根据首字和生成速度估算耗时，优先用本机记录。")]
];});
function prefs(){
  const current=policies.find(([k])=>k===state.preference)||policies[0];
  const choices=policies.map(([id,label,hint])=>
    `<button type="button" title="${hint}" data-action="policy" data-policy="${id}" aria-pressed="${id===current[0]}" ${!ready||state.conserve?"disabled":""}>${label}</button>`);
  return `<div class="policy"><div class="segments" id="preference" role="group" aria-label="${L("自动选择策略")}">${choices.join("")}</div>
    <label><input type="checkbox" id="conserve" ${state.conserve?"checked":""}> ${L("优先节省内存")}</label></div>`;
}
function policyNote(){
  return (state.conserve?L("优先选择占用更小的版本。"):policies.find(([id])=>id===state.preference)?.[2]||"")+wordSpace()+L("仅从已安装的自动候选中选择，手动指定优先。");
}
function pause(){
  const models=Object.keys(state.workers).filter(k=>!state.tasks.some(t=>t.kind===k&&t.running)).length;
  const busy=!!(recording||requesting);
  modal(`<h3>${L("内存管理")}</h3><p>${state.tasks.length} ${L("项任务 ·")} ${models} ${L("个闲置进程 · 工作进程占用")} ${mb(totalUsed())}</p>
    <div class="memoryChoices">
      ${button("idleOnly",L("只释放闲置模型"),"minus","control")}<small>${L("保持接单，继续正在进行的任务。")}</small>
      ${button("holdQueue",L("暂停并保留进度"),"pause","control",busy?"disabled":"")}
      <small>${busy?L("请先结束录音。"):L("按最近保存点继续。在运行状态中可查看哪些任务支持重启后恢复。")}</small>
      ${button("askStop",L("停止任务并释放"),"stop","flat danger")}<small>${L("取消本次任务、录音和进行中的下载，停止接单。")}</small>
    </div>${dialogEnd("",L("关闭"))}`);
}
function releaseReport(r){
  const title=({idleOnly:L("已释放闲置模型"),idle:L("空闲自动释放"),pressure:L("内存压力释放"),suspended:L("暂停并释放")})[r.cause]||L("已停止任务");
  const kinds=Object.keys(r.before).map(k=>names[k]||k).join("、");
  const free=r.availableBefore!=null&&r.availableAfter!=null?(" "+L("· 整机可用估算")+" ")+mb(r.availableBefore)+" → "+mb(r.availableAfter):"";
  return `<div class="receipt">${icon("check",17)}<span>${esc(title)} ${L("· 退出")} ${r.exited} ${L("个进程")}${kinds?"（"+esc(kinds)+"）":""}${L("，停止前占用")} ${mb(footprint(r.before))}${L("，耗时")} ${r.elapsedMs} ms${free}</span></div>`;
}
let waitingIdle=false;
const workspaceActions={
  policy:b=>post("settings",{preference:b.dataset.policy}),
  idleOnly:()=>{$("dialog").close();waitingIdle=true;post("releaseIdle");},
  holdQueue:()=>{$("dialog").close();post("suspend");},
  askStop:()=>modal(`<h3>${L("停止任务并释放内存？")}</h3>
    <p>${L("正在执行和排队的任务、录音及进行中的下载都会取消。已显示的回答、已安装的模型与已保存的音色保留。未完成的任务需要重新运行。")}</p>
    ${dialogEnd(button("confirm",L("停止并释放"),"stop","destructive"),L("继续运行"))}`)
};
