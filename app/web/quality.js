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
  const label=b=>b||m.system?bitsLabel(m,b):L("混合精度");
  const picker=choices.length<2?esc(label(source)):`<select id="probeBits" aria-label="${L("检查精度")}">${choices.map(b=>
    `<option value="${b}" ${b===bits?"selected":""}>${esc(label(b))}</option>`).join("")}</select>`;
  modal(`<section id="qualityPanel" data-id="${m.id}" data-bits="${bits}">
    <div class="dialogHeading">${modelTile(m.kind)}<div><small>${L("本机质量检查")}</small><h3>${esc(m.title)}</h3></div>
      <div class="spacer"></div>${picker}</div>
    <div class="qualityScroll" tabindex="0">
    <small class="qualityRevision">${esc(state.chip)} · ${esc(m.revision.slice(0,10))} · ${esc(calibrationNote(m,true)||L("使用模型原始精度。"))}</small>
    <div id="qualityBody"></div>
    <div id="calibrationInfo"></div>
    <details class="gradeHelp"><summary>${L("检查方法")}</summary>
    ${m.system?`<small class="qualityFoot">${L("加入自动候选后，系统模型可能接管实时对话。这些回答中断后无法续写。")}</small>`:""}
    <small class="qualityFoot">${m.starter?L("入门模型用于首次对话和测速。保留在自动候选时，即使检查分数较低也能作为备用。"):L("每种语言用 5 个内置任务检查提取、计算、追问、代码和改写。通过至少 2 项才参与该语言的自动选择。")}</small>
    <small class="qualityFoot">${L("只记录分数和性能。首字为热启动中位数，峰值为推理进程采样值。手动指定始终优先。")}</small>
    </details></div>
    <div class="row dialogEnd"><div id="qualityControls" class="row"></div><div class="spacer"></div>${button("close",L("完成"))}</div>
  </section>`);
  if($("probeBits"))$("probeBits").onchange=refreshQuality;
  refreshQuality();
  if(ready&&!qualityState.items[m.id])post("status");
}
function comparisonTable(pair,bits,labels,tasks,action){
  const modes=["source","regular","compact"].filter(k=>pair.profiles[k]), columns={source:L("源权重")+" · KV16",regular:bits+" bit · KV16",compact:bits+" bit · KV8"};
  const entries=Object.keys(labels).map(lang=>{
    const probe=mode=>pair.profiles[mode]?.[lang];
    const lost=(a,b)=>probe(a)&&probe(b)?probe(a).passed.filter(k=>!probe(b).passed.includes(k)):[];
    const drops=[...lost("source","regular").map(k=>L("本地副本")+" · "+tasks[k]),
      ...lost("regular","compact").map(k=>"KV8 · "+tasks[k])];
    return {lang,drops,probe};
  });
  const table=`<table><thead><tr><th>${L("语言")}</th>${modes.map(k=>`<th>${esc(columns[k])}</th>`).join("")}</tr></thead><tbody>
    ${entries.map(({lang,probe})=>`<tr><td>${labels[lang]}</td>${modes.map(k=>`<td>${probe(k).score}/${probe(k).tested.length}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  const alerts=entries.filter(x=>x.drops.length).map(({lang,drops})=>`<small class="guardNote">${esc(L("{0} · Auto 避开 {1}",labels[lang],drops.join(" / ")))}</small>`).join("");
  const summary=entries.map(({lang,probe})=>`<small>${labels[lang]} · ${modes.map(k=>{
    const x=probe(k);
    return esc(columns[k])+" "+(x.tps?x.tps.toFixed(1)+" tok/s":"—")+" · "+(x.peak?mb(x.peak):"—");
  }).join("<br>")}</small>`).join("");
  return `<div class="comparison"><div class="row"><div><strong>${L("同题精度对照")}</strong>
    <small>${pair.context} tokens · ${new Date(pair.time*1000).toLocaleDateString(languageTag())}</small></div><div class="spacer"></div>${action}</div>
    ${table}${alerts||`<small>${L("这组题未发现原本通过的项目失分。")}</small>`}
    <details><summary>${L("速度与进程峰值")}</summary>${summary}</details></div>`;
}
function refreshQuality(){
  const panel=$("qualityPanel");
  if(!panel||!$("dialog").open)return;
  const id=panel.dataset.id,m=modelBy(id),loaded=qualityState.items[id];
  // Installation and the quality snapshot arrive separately. Keep the
  // sheet open until the matching row arrives, including after an import.
  if(!ready||!m||!loaded||!usable(id)){
    const message=!ready?engineStatus():!m||!usable(id)?L("模型未安装"):L("正在读取本机质量检查结果…");
    setMarkup($("qualityBody"),`<p role="status">${esc(message)}</p>`);
    setMarkup($("qualityControls"),"");
    setMarkup($("calibrationInfo"),"");
    if($("probeBits"))setDisabled($("probeBits"),true);
    return;
  }
  const bits=Number($("probeBits")?.value??panel.dataset.bits);
  const report=loaded.reports?.[bits], active=qualityState.current;
  const attr=`data-id="${id}" data-bits="${bits}"`;
  const labels={zh:"中文",en:"English",ja:"日本語",ko:"한국어"};
  const task={instruction:L("提取"),general:L("计算"),follow:L("追问"),code:L("代码"),writing:L("改写"),lookup:L("查表")};
  const busy=active?.model===id;
  const line=busy?`<div class="qualityProgress" role="status">${active.language?labels[active.language]+" · "+task[active.task]+(active.kvBits?` · ${active.weightBits} bit · KV${active.kvBits}`:""):L("正在校验文件…")}
    <span>${active.completed} / ${active.total}</span></div><progress value="${active.completed}" max="${active.total}"></progress>`:"";
  const table=report?`<table><thead><tr><th>${L("语言")}</th><th>${L("通过")}</th><th>${L("首字")}</th><th>tok/s</th><th>${L("内存峰值")}</th></tr></thead>
    <tbody>${Object.keys(labels).map(lang=>[lang,report.languages[lang]]).map(([lang,x])=>`<tr>
      <td>${labels[lang]}</td><td class="${x.eligible?"pass":""}">${x.score}/${x.tested.length}</td>
      <td>${x.firstMs==null?"—":Math.round(x.firstMs)+" ms"}</td><td>${x.tps?x.tps.toFixed(1):"—"}</td>
      <td>${x.peak?mb(x.peak):"—"}</td></tr>`).join("")}</tbody></table>
    <details><summary>${L("查看未通过的项目")} · ${esc(new Date(report.time*1000).toLocaleDateString(languageTag()))}</summary>
    ${Object.keys(labels).map(lang=>[lang,report.languages[lang]]).map(([lang,x])=>`<small>${labels[lang]} · ${x.tested.filter(t=>!x.passed.includes(t)).map(t=>task[t]+(x.errors.includes(t)?" · "+L("检查未完成"):"")).join(" / ")||L("全部通过")}${x.coldMs==null?"":" · "+L("冷启动 {0} ms",Math.round(x.coldMs))}</small>`).join("")}</details>`:
    busy?"":`<p>${L("还没有这个精度的实测数据。可在后台运行检查，不会下载模型。")}</p>`;
  const note=loaded.problem?`<p class="danger">${esc(statusText(loaded.problem))}</p>`:"";
  const pair=loaded.comparisons?.[bits],copy=bits!==qualityBits(m);
  const paired=(!m.system&&(m.trainedContext||m.context||0)>=2048&&(m.kv8||copy));
  const count=24*(1+Number(copy)+Number(!!m.kv8));
  const action=paired&&!busy?button("pairPrecision",L("对比精度"),"","control",attr+(state.paused||active?" disabled":"")):"";
  const detail=paired&&!busy?`<small class="qualityFoot">${esc(L("四种语言各 6 题，共 {0} 次推理。Auto 会避开出现退步的精度组合。",count))}</small>`:"";
  const prompt=action?`<div class="compareAction">${detail}${action}</div>`:"";
  const summary=pair?comparisonTable(pair,bits,labels,task,action)+
    `<details><summary>${L("基础检查 · 每种语言 5 题")}</summary>${table}</details>`+detail:prompt+table;
  const progressKey=String(bits)+"/"+(busy?"run":pair?"pair":"basic");
  setMarkup($("qualityBody"),line+note+summary);
  if(panel.dataset.stage!==progressKey){
    panel.dataset.stage=progressKey;
    panel.querySelector(".qualityScroll").scrollTop=0;
  }
  setMarkup($("calibrationInfo"),calibrationDetails(m,bits)+referenceSummary(m,bits));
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
  qualityReference:()=>showReference(),
  referenceChecks:b=>{
    const panel=$(b.getAttribute("aria-controls"));
    if(!panel)return;
    panel.hidden=!panel.hidden;
    b.setAttribute("aria-expanded",String(!panel.hidden));
    if(!panel.hidden)panel.scrollIntoView({block:"nearest"});
  },
  referenceLang:b=>refreshReference(b.dataset.lang),
  qualityPanel:b=>qualityDialog(modelBy(b.dataset.id)),
  testModel:b=>post("checkQuality",{model:b.dataset.id,bits:Number(b.dataset.bits)}),
  pairPrecision:b=>post("checkQuality",{model:b.dataset.id,bits:Number(b.dataset.bits),compare:true}),
  stopQuality:()=>post("stopQuality"),
  toggleCandidate:b=>post("autoCandidate",{model:b.dataset.id,bits:Number(b.dataset.bits),
    enabled:!autoMember(modelBy(b.dataset.id))})
};

const reportLanguages={zh:"中文",en:"English",ja:"日本語",ko:"한국어"};
function applicableReports(){
  return referenceReports.filter(r=>{
    const m=modelBy(r.model);
    return m&&r.revision===m.revision&&r.bits===qualityBits(m);
  });
}
function qualityRules(){
  return {
    instruction:L("提取 · 只返回已送达的包裹编号"),
    general:L("计算 · 只返回正确的剩余数量"),
    follow:L("追问 · 原样返回上一轮的取件码"),
    code:L("代码 · 只返回程序的输出值"),
    writing:L("改写 · 仅检查星期、时间、地点及句长等约束")
  };
}
function reportChecks(r,x){
  const rules=qualityRules(), date=new Date(r.time*1000).toLocaleDateString(languageTag());
  return `<div class="reportChecks"><small>${L("判定条件")} · ${esc(date)} · ${esc(r.revision.slice(0,10))}</small>
    ${x.tested.map(t=>`<small class="reportRule"><span class="${x.passed.includes(t)?"pass":""}">${x.passed.includes(t)?L("通过"):L("未通过")}</span>${rules[t]}</small>`).join("")}
    ${x.coldMs==null?"":`<small>${L("冷启动 {0} ms",Math.round(x.coldMs))}</small>`}
    </div>`;
}
function referenceSummary(m,bits=qualityBits(m)){
  const r=applicableReports().find(rec=>rec.model===m.id&&rec.bits===bits);
  if(!r)return "";
  const locale=language.active==="zh-Hans"?"zh":language.active;
  const x=r.languages[locale]||r.languages.zh;
  return `<details class="referenceSummary"><summary>${L("参考实测")} · ${esc(r.device)} · ${GiB(r.total)} · ${reportLanguages[locale]} ${x.score}/5</summary>
    <small>${L("首字")} ${Math.round(x.firstMs)} ms · ${x.tps.toFixed(1)} tok/s · ${L("内存峰值")} ${mb(x.peak)}</small>
    <small>${L("仅供比较。自动选择使用这台 Mac 的检查结果。")}</small></details>`;
}
function calibrationDetails(m,bits){
  const info=packInfo(m.id), c=info.calibration;
  if(bits!==qualityBits(m))return `<small class="qualityFoot">${L("本地副本按所选精度检查，原始模型的逐层校准不适用于此副本。")}</small>`;
  if(m.planes)return `<small class="qualityFoot">${L("使用预制专家补偿层，质量检查固定为完整档。")}</small>`;
  if(!c)return "";
  if(c.reason==="probe_failed")return `<small class="qualityFoot">${L("无法完成校准试算，继续使用原始精度。")}</small>`;
  if(c.status==="deferred"&&c.required)return `<small class="qualityFoot">${L("还需预留 {0} 校准空间，下次加载时重试。",mb(c.required))}</small>`;
  if(!c.quality?.length)return "";
  const entries=c.quality.map((row,i)=>{
    if(i===1&&c.counts?.[2]===c.counts?.[1])return `<small>${L("极简档未通过更大范围试算，沿用轻量档。")}</small>`;
    const limit=c.limits?.[i];
    const ok=c.status==="calibrated"&&(!limit||(row.kl<=limit[0]&&row.agreement>=limit[1]));
    const diff=limit?` / ${limit[0]}`:"";
    const same=limit?` / ${Math.round(limit[1]*100)}%`:"";
    return `<small>${i?L("极简档"):L("轻量档")} · ${ok?L("通过"):L("保留原精度")} · KL ${row.kl.toFixed(3)}${diff}
      · ${L("首选词一致率")} ${(100*row.agreement).toFixed(1)}%${same}</small>`;
  });
  return `<details class="referenceSummary"><summary>${L("逐层校准保护")}</summary>
    <small>${L("数值为试算值与限值。KL 越小越好，一致率越高越好。超出范围时不启用该方案。")}</small>
    ${entries.join("")}</details>`;
}
function showReference(){
  const ref=applicableReports()[0];
  if(!ref){
    const message=ready?L("当前目录中没有与模型版本和精度匹配的实测报告。"):engineStatus();
    return modal(`<h3>${L("实测对比")}</h3><p id="waitingReference" role="status">${esc(message)}</p>
      ${dialogEnd(libraryRetryButton(),L("关闭"))}`);
  }
  modal(`<section id="referencePanel"><div class="dialogHeading">${icon("chart",22)}<div>
    <small>${esc(ref.device)} · ${GiB(ref.total)}</small><h3>${L("实测对比")}</h3></div></div>
    <div class="row reportLangs">${Object.entries(reportLanguages).map(([id,title])=>button("referenceLang",title,"","flat",`data-lang="${id}"`)).join("")}</div>
    <div id="referenceRows"></div><p>${L("每种语言各 5 个短任务。首字为热启动中位数，内存为推理进程物理峰值采样。")}</p>
    <p>${L("仅供比较。自动选择使用这台 Mac 的检查结果。")}</p>
    <div class="row dialogEnd"><div class="spacer"></div>${button("close",L("完成"),"","primary")}</div></section>`);
  refreshReference(language.active==="zh-Hans"?"zh":language.active);
}
function refreshReference(lang){
  if(!Object.hasOwn(reportLanguages,lang))return;
  const el=$("referenceRows");
  document.querySelectorAll("#referencePanel [data-lang]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.lang===lang)));
  const rows=applicableReports().map((r,i)=>{
    const x=r.languages[lang],m=modelBy(r.model),id="checks-"+i;
    const label=esc(m.title), precision=r.bits||m.system?bitsLabel(m,r.bits):L("混合精度");
    return `<tbody class="referenceItem"><tr>
      <th scope="row">${button("referenceChecks",`<span>${label}<small>${precision}</small></span>`,"right","referenceName",
        `aria-controls="${id}" aria-expanded="false" aria-label="${label} · ${esc(precision)} · ${L("判定条件")}"`)}</th>
      <td>${x.score} / 5</td><td>${Math.round(x.firstMs)} ms</td><td>${x.tps.toFixed(1)}</td><td>${mb(x.peak)}</td></tr>
      <tr id="${id}" hidden><td colspan="5">${reportChecks(r,x)}</td></tr></tbody>`;
  }).join("");
  setMarkup(el,`<table aria-label="${L("实测对比")} · ${reportLanguages[lang]}">
    <thead><tr><th scope="col">${L("模型")}</th><th scope="col">${L("通过")}</th>
      <th scope="col">${L("首字")}</th><th scope="col">tok/s</th><th scope="col">${L("内存峰值")}</th>
    </tr></thead>${rows}</table>`);
  el.scrollTop=0;
}
