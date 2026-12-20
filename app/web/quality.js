"use strict";
let qualityState={items:{},current:null};
const autoMember=m=>!!m&&(qualityState.items[m.id]?.enabled??m.autoCandidate??!m.manualOnly);
const qualityBits=m=>Number.isInteger(m.bits)?m.bits:0;
function qualityLabel(m){
  const current=qualityState.current;
  const label=current?.model===m.id?L("检查中 {0}/{1}",current.completed,current.total):
    autoMember(m)?L("自动候选"):L("仅手动");
  return button("qualityPanel",label,"","qualityEntry"+(autoMember(m)?" enrolled":""),
    `data-id="${m.id}" aria-label="${esc(m.title)} · ${label} · ${L("本机质量检查")}"`);
}
function qualityDialog(m){
  const source=qualityBits(m), current=Number(selectedMode(m));
  const bits=qualityState.current?.model===m.id?qualityState.current.bits:current||source;
  const choices=[source,...Object.keys(packInfo(m.id).versions||{}).map(Number)];
  const label=b=>b?bitsLabel(m,b):L("混合精度");
  const picker=choices.length<2?esc(label(source)):`<select id="probeBits" aria-label="${L("检查精度")}">${choices.map(b=>
    `<option value="${b}" ${b===bits?"selected":""}>${esc(label(b))}</option>`).join("")}</select>`;
  modal(`<section id="qualityPanel" data-id="${m.id}" data-bits="${bits}">
    <div class="dialogHeading">${modelTile(m.kind)}<div><small>${L("本机质量检查")}</small><h3>${esc(m.title)}</h3></div>
      <div class="spacer"></div>${picker}</div>
    <small class="qualityRevision">${esc(state.chip)} · ${esc(m.revision.slice(0,10))} · ${esc(calibrationNote(m,true)||L("使用模型原始精度。"))}</small>
    <div id="qualityBody"></div>
    <small class="qualityFoot">${m.starter?L("入门模型用于首次对话和测速。保留在自动候选时，即使检查分数较低也能作为备用。"):L("每种语言用 5 个内置任务检查提取、计算、追问、代码和改写。通过至少 2 项才参与该语言的自动选择。")}</small>
    <small class="qualityFoot">${L("只记录分数和性能。首字为热启动中位数，峰值为推理进程采样值。手动指定始终优先。")}</small>
    <div class="row dialogEnd"><div id="qualityControls" class="row"></div><div class="spacer"></div>${button("close",L("完成"))}</div>
  </section>`);
  if($("probeBits"))$("probeBits").onchange=refreshQuality;
  refreshQuality();
}
function refreshQuality(){
  const panel=$("qualityPanel");
  if(!panel||!$("dialog").open)return;
  const id=panel.dataset.id,m=modelBy(id),loaded=qualityState.items[id];
  if(!m||!loaded){$("dialog").close();return;}
  const bits=Number($("probeBits")?.value??panel.dataset.bits);
  const report=loaded.reports?.[bits], active=qualityState.current;
  const attr=`data-id="${id}" data-bits="${bits}"`;
  const labels={zh:"中文",en:"English",ja:"日本語",ko:"한국어"};
  const task={instruction:L("提取"),general:L("计算"),follow:L("追问"),code:L("代码"),writing:L("改写")};
  const busy=active?.model===id;
  const line=busy?`<div class="qualityProgress" role="status">${active.language?labels[active.language]+" · "+task[active.task]:L("正在校验文件…")}
    <span>${active.completed} / ${active.total}</span></div><progress value="${active.completed}" max="${active.total}"></progress>`:"";
  const table=report?`<table><thead><tr><th>${L("语言")}</th><th>${L("通过")}</th><th>${L("首字")}</th><th>tok/s</th><th>${L("内存峰值")}</th></tr></thead>
    <tbody>${Object.entries(report.languages).map(([lang,x])=>`<tr>
      <td>${labels[lang]}</td><td class="${x.eligible?"pass":""}">${x.score}/${x.tested.length}</td>
      <td>${x.firstMs==null?"—":Math.round(x.firstMs)+" ms"}</td><td>${x.tps?x.tps.toFixed(1):"—"}</td>
      <td>${x.peak?mb(x.peak):"—"}</td></tr>`).join("")}</tbody></table>
    <details><summary>${L("查看未通过的项目")} · ${esc(new Date(report.time*1000).toLocaleDateString(languageTag()))}</summary>
    ${Object.entries(report.languages).map(([lang,x])=>`<small>${labels[lang]} · ${x.tested.filter(t=>!x.passed.includes(t)).map(t=>task[t]).join(" / ")||L("全部通过")}${x.coldMs==null?"":" · "+L("冷启动 {0} ms",Math.round(x.coldMs))}</small>`).join("")}</details>`:
    busy?"":`<p>${L("还没有这个精度的实测数据。可在后台运行检查，不会下载模型。")}</p>`;
  const note=loaded.problem?`<p class="danger">${esc(statusText(loaded.problem))}</p>`:"";
  setMarkup($("qualityBody"),line+table+note);
  const valid=modelBy(id)?.starter||report&&Object.values(report.languages).some(lang=>lang.eligible);
  const lock=state.paused||active?" disabled":"";
  const toggle=loaded.enabled?L("移出自动候选"):valid?L("加入自动候选"):L("检查并加入");
  const tools=busy?button("stopQuality",L("停止检查"),"","control",attr):
    button("toggleCandidate",toggle,"",loaded.enabled?"control":"primary",attr+(busy||!loaded.enabled&&lock?" disabled":""))+
    (loaded.enabled||valid?button("testModel",report?L("重新检查"):L("运行检查"),"","flat link",attr+lock):"");
  setMarkup($("qualityControls"),tools);
  if($("probeBits"))setDisabled($("probeBits"),busy);
}
function receiveQuality(e){
  const changed=!sameData(e.items,qualityState.items),previous=qualityState.current;
  qualityState=e;
  if(route==="models"&&(changed||!!previous!==!!e.current))refreshPage();
  if(route==="models"&&e.current){
    const el=document.querySelector('.qualityEntry[data-id="'+e.current.model+'"]');
    if(el)setText(el,L("检查中 {0}/{1}",e.current.completed,e.current.total));
  }
  if(route==="chat"&&changed){renderProfile();syncComposer();}
  if(previous&&!e.current)post("refreshProfile");
  refreshQuality();
}
const qualityActions={
  qualityPanel:b=>qualityDialog(modelBy(b.dataset.id)),
  testModel:b=>post("checkQuality",{model:b.dataset.id,bits:Number(b.dataset.bits)}),
  stopQuality:()=>post("stopQuality"),
  toggleCandidate:b=>post("autoCandidate",{model:b.dataset.id,bits:Number(b.dataset.bits),
    enabled:!autoMember(modelBy(b.dataset.id))})
};
