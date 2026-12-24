"use strict";
let storageReport=null;
function diskSize(value){
  if(!Number.isFinite(value))return "—";
  const units=["B","KiB","MiB","GiB","TiB"];
  let i=0;
  while(value>=1024&&i<units.length-1){value/=1024;i++;}
  return value.toLocaleString(languageTag(),{maximumFractionDigits:value<10?2:1})+" "+units[i];
}
function openStorage(){
  storageReport=null;
  modal(`<section id="storageSheet"><h3>${L("管理存储空间")}</h3><p role="status">${L("正在统计本机文件…")}</p>
    ${dialogEnd("",L("完成"))}</section>`);
  post("storageStatus");
}
function receiveStorage(report){
  if(!$("storageSheet")||!$("dialog").open)return;
  const end=`<div class="row dialogEnd">${button("openStorage",L("刷新清单"),"","flat link")}
    <div class="spacer"></div>${report.candidates?.length?button("reviewCleanup",L("预览清理"),"","control","disabled"):""}
    ${button("close",L("完成"))}</div>`;
  if(report.problem){
    storageReport=null;
    modal(`<section id="storageSheet"><h3>${L("管理存储空间")}</h3>
        <p class="danger" role="alert">${esc(statusText(report.problem))}</p>${end}</section>`);
    return;
  }
  storageReport=report;
  const titles={models:L("模型文件"),copies:L("量化副本"),downloads:L("下载与导入暂存"),
    unfinished:L("未完成任务"),jobs:L("已保存的作业"),media:L("媒体与笔记"),cache:L("缓存与校准"),other:L("其他文件")};
  const sizes=report.sizes,total=report.totalBytes,limit=report.limitMiB;
  const sorted=Object.keys(titles).sort((a,b)=>sizes[b]-sizes[a]);
  const breakdown=sorted.map(k=>`<div class="storageLine"><span><i class="disk-${k}"></i>${titles[k]}</span>
      <span>${diskSize(sizes[k])}</span></div>`).join("");
  const options=[...new Set([0,5120,10240,20480,40960,81920,163840,327680,limit])].sort((a,b)=>a-b)
      .map(n=>[n,n?diskSize(n*1048576):L("不限")]);
  const rows=report.candidates.map(r=>`<label class="storageLine">
    <input type="checkbox" value="${esc(r.model)}"><span>${esc(modelBy(r.model)?.title||r.model)}</span>
    <span>${diskSize(r.bytes)}</span></label>`).join("");
  const note=report.transferActive?L("传输期间暂停清理。"):L("暂无可清理的下载分片。");
  const badge=report.saved?L("预算已保存"):report.removedBytes!=null?L("已移除 {0} 下载分片",diskSize(report.removedBytes)):"";
  const reserved=report.pendingBytes?L("另有 {0} 正在准备。",diskSize(report.pendingBytes)):"";
  modal(`<section id="storageSheet" data-loaded="true">
    <div class="row"><h3>${L("管理存储空间")}</h3><div class="spacer"></div><small role="status">${esc(badge)}</small></div>
    <div class="storageScroll" tabindex="0">
    <div class="diskTotals"><strong>${diskSize(total)}</strong><small>${esc(L("磁盘可用 {0}",diskSize(report.freeBytes)))}</small></div>
    <div class="diskChart" aria-hidden="true">${sorted.filter(k=>sizes[k]).map(k=>`<i class="disk-${k}" style="width:${100*sizes[k]/total}%"></i>`).join("")}</div>
    <div class="diskGrid">${breakdown}</div>
    <small>${L("按文件大小统计，不含应用随附模型。实际可回收空间由系统决定。")}</small>
    ${report.skipped||report.incomplete?`<small class="danger">${L("统计已跳过链接或无法读取的文件。")}</small>`:""}
    <section class="diskGroup"><div class="row">
      <strong>${L("模型存储预算")}</strong><div class="spacer"></div>${opt("diskQuota",limit,options)}${button("saveDiskBudget",L("保存"),"","control",report.budgetInvalid?"":"disabled")}</div>
      <small>${esc(L("模型、副本与下载已用 {0}。预算只限制新增文件。",diskSize(report.modelBytes)))} ${esc(reserved)}</small>
      <small id="diskWarning" class="danger" role="status"></small>
    </section>
    <section class="diskGroup"><div class="row"><strong>${L("清理下载分片")}</strong>
      <div class="spacer"></div><small id="diskSelection" aria-live="polite"></small></div>
      ${rows?`<div id="diskItems">${rows}</div>`:`<small>${note}</small>`}
    </section></div>${end}</section>`);
  const change=()=>{
    const value=Number($("diskQuota").value);
    const save=$("storageSheet").querySelector('[data-action="saveDiskBudget"]');
    setDisabled(save,!report.budgetInvalid&&value===limit);
    $("diskWarning").textContent=report.budgetInvalid?L("请重新保存模型存储预算。"):
      value&&value*1048576<report.modelBytes+report.pendingBytes?L("已超出预算，已有文件将保留。"):"";
  };
  $("diskQuota").onchange=change;
  change();
  if(rows){$("diskItems").onchange=storageSelection;storageSelection();}
}
function storageSelection(){
  const selected=Array.from($("diskItems").querySelectorAll("input:checked"),box=>box.value);
  const rows=storageReport.candidates.filter(item=>selected.includes(item.model));
  const total=rows.reduce((sum,item)=>sum+item.bytes,0);
  $("diskSelection").textContent=L("已选 {0} 项 · {1}",rows.length,diskSize(total));
  setDisabled($("storageSheet").querySelector('[data-action="reviewCleanup"]'),!rows.length||rows.length>128);
  return {rows,total};
}
function reviewCleanup(){
  const {rows,total}=storageSelection();
  if(!rows.length)return;
  const list=rows.map(r=>`<div class="storageLine"><span>${esc(modelBy(r.model)?.title||r.model)}</span><span>${diskSize(r.bytes)}</span></div>`).join("");
  modal(`<section id="storageSheet"><h3>${L("清除下载进度？")}</h3>
    <p>${L("仅移除选中的下载分片，重新下载时将从头开始。已安装模型、任务和个人文件都会保留。")}</p>
    <div class="diskReview">${list}</div>
    ${dialogEnd(button("eraseParts",esc(L("清理 {0}",diskSize(total))),"","destructive"))}</section>`);
  storageReport.selection=rows.map(r=>r.model);
}
const storageActions={
  openStorage,reviewCleanup,
  saveDiskBudget:b=>{b.disabled=true;post("storageBudget",{limitMiB:Number($("diskQuota").value),approved:true});},
  eraseParts:b=>{b.disabled=true;post("storageClean",{ticket:storageReport.ticket,models:storageReport.selection,approved:true});}
};
