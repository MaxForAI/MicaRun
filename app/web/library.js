"use strict";
let apiInstall=null;
let storeState={items:{}, partial:{}, transfer:null, error:"", failed:""};
const packInfo = id=>state.precisionLibrary?.[id]||{choices:[],versions:{},estimates:{},damaged:[]};
const fixedModel=m=>!!m.system||m.engine==="llama.cpp"||packInfo(m.id).choices.length===1;
function selectedMode(m){
  if(fixedModel(m))return String(m.bits);
  return packInfo(m.id).mode || (m.kind==="chat" && state.adaptive===false ?
    (m.localOnly?"source":String(m.bits)) : "auto");
}
function bitsLabel(m, bits){
  if(m.system)return L("系统管理");
  if(m.format==="GGUF")return (m.quantization||"GGUF").replace(/^(Q\d_K) - (Small|Medium|Large)$/,(_,q,size)=>q+"_"+size[0]);
  if(m.precisionLabel&&String(bits)===String(m.bits))return m.precisionLabel;
  if(m.localOnly)return ({source:L("完整"),light:L("轻量"),compact:L("极简")})[bits]||L("2–4 位");
  if(m.kind==="generate")return String(bits)==="6"?L("末步局部 6 位"):bits+(" "+L("位"));
  if(m.kind==="asr" && String(bits)!=="16")return `Q${bits}_0`;
  return bits+(" "+L("位"));
}
function modelLabel(id,actual){
  const m=modelBy(id);
  if(!m)return systemModel(id)?.title||id||"";
  const mode=selectedMode(m);
  const bits=actual!=null?(actual||m.bits):(["auto","auto4"].includes(mode)?m.bits:mode);
  return m.title+" · "+bitsLabel(m,bits);
}
function multipleSources(m){
  return models.some(x=>x.id!==m.id&&x.title===m.title&&state.installed.includes(x.id));
}
function choiceLabel(m){
  const mode=selectedMode(m);
  let prefix=m.title;
  if(m.system)return m.title;
  if(m.format==="GGUF")return prefix+" · GGUF · "+bitsLabel(m,m.bits);
  if(multipleSources(m)){
    prefix+=`${wordSpace()}${L("（源")} ${m.bits} ${L("位）")}`;
  }
  return prefix+" · "+(["auto","auto4"].includes(mode)?"Auto":bitsLabel(m,mode))+
    (overBudget(m)?" · "+L("超出预算"):"");
}
function receiveStore(e){
  if(e.event==="progress"){
    storeState.transfer=e;
    refreshOpenScene();
    refreshProgress();
    if(route==="generate")syncMotion();
    return;
  }
  if(!e.result&&!e.message&&sameData(storeState.items,e.items)&&
     sameData(storeState.partial,e.partial||{})&&sameData(storeState.transfer,e.transfer))return;
  storeState.items=e.items;
  storeState.partial=e.partial||{};
  storeState.transfer=e.transfer;
  refreshOpenScene();
  if(e.result==="failed"){
    storeState.error=e.message;
    storeState.failed=e.name;
  }else if(e.result||e.transfer){
    storeState.error=storeState.failed="";
  }
  if(e.result==="installed")planned.delete(e.name);
  if(e.result&&apiInstall?.model===e.name){
    const {slot,previous}=apiInstall;
    apiInstall=null;
    if(e.result==="installed"&&current(slot,true)===previous){
      remember(slot,e.name,true);
      apiTab=slot==="videoAsr"?"video":slot;
      e.message=modelName(e.name)+(" "+L("已设为 API 默认模型"));
    }
  }
  if(e.message)toast(statusText(e.message));
  if(e.result==="installed"||e.result==="removed")post("refreshProfile");
  renderProfile();
  if(route==="models")refreshPage();
  refreshModelControls();
}
function refreshProgress(){
  const f=storeState.transfer;
  if(!f||!$("installProgress"))return;
  const percent=Math.floor(f.bytes/f.total*100);
  $("installProgress").style.width=percent+"%";
  $("installBytes").textContent=percent>=100?L("正在校验文件…"):mb(f.bytes)+" / "+mb(f.total)+" · "+percent+"%";
}
const planned=new Map();
function planPicker(m,dialog=false){
  if(!dialog&&fixedModel(m))return fixedLabel(m);
  const info=packInfo(m.id),value=planned.get(m.id)||selectedMode(m);
  const choices=info.choices.map(v=>`<option value="${v}" ${v===value?"selected":""}
    ${info.damaged.includes(v)?"disabled":""}>${esc(modeTitle(m,v).replace(L("生成…"),L("量化")))}</option>`);
  const attrs=dialog?'id="installMode"':`id="plan-${m.id}" data-plan="${m.id}"`;
  return `<span class="precisionPicker"><select ${attrs} aria-label="${L("安装")} ${esc(m.title)} ${L("的推理精度")}"
    ${fixedModel(m)||!info.choices.length||storeState.transfer?.name===m.id?"disabled":""}>${choices.join("")}</select></span>`;
}
function modeTitle(m,mode){
  const info=packInfo(m.id);
  if(mode==="auto")return L("Auto · 自动");
  if(mode==="auto4")return L("Auto · 按需量化");
  const title=bitsLabel(m,mode);
  if(info.damaged.includes(mode))return title+(" "+L("· 需检查"));
  if(info.manualCopies?.includes(mode))return title+" · "+L("仅手动");
  if(mode==="3")return title+(info.versions[mode]?(" "+L("· 实验")):(" "+L("· 实验…")));
  if(info.versions[mode])return title+(" "+L("· 本地"));
  if(info.estimates[mode])return title+(" "+L("· 生成…"));
  if(m.localOnly||m.kind==="generate")return title;
  return title+(" "+L("· 原始"));
}
function fixedLabel(m){
  if(m.system)return `<span class="systemPrecision">${L("系统管理")}</span>`;
  return '<span class="systemPrecision">'+esc(bitsLabel(m,m.bits))+(" "+L("· 固定")+"</span>");
}
function precisionPicker(m,locked=false){
  if(fixedModel(m))return fixedLabel(m);
  const info=packInfo(m.id),current=selectedMode(m);
  const choices=info.choices.map(v=>`<option value="${v}" ${current===v?"selected":""}
    ${info.damaged.includes(v)||state.paused&&info.estimates[v]&&!info.versions[v]?"disabled":""}>${esc(modeTitle(m,v))}</option>`);
  return `<div class="precisionPicker"><select aria-label="${esc(m.title)} ${L("源")} ${esc(m.bits)} ${L("位推理精度")}"
      id="precision-${m.id}" data-precision="${m.id}" ${locked||!info.choices.length?"disabled":""}>${choices.join("")}</select>
      </div>`;
}
function actualPrecision(m){
  const job=state.tasks.find(j=>j.kind===m.kind&&j.running&&j.model===m.id);
  if(m.kind==="chat"&&state.warm===m.id){
    const p=state.precision;
    const value=p?.level?(p.scope==="experts"?bitsLabel(m,p.level===2?"compact":"light"):`${state.warmBits} / ${p.bits} ${L("位混合")}`):
      bitsLabel(m,m.localOnly?"source":state.warmBits||m.bits);
    return (job?L("推理中"):L("已加载"))+" · "+value;
  }
  if(job&&m.kind!=="chat")return (L("运行中 ·")+" ")+bitsLabel(m,job.finalBits||job.bits||m.bits);
  return "";
}
function modelTile(kind){
  return `<span class="modelTile ${kind}">${icon(kind==="chat"?"models":kind,19)}</span>`;
}
function installedRow(m){
  const system=!m,kind=m?.kind||"tts",id=m?.id||"system";
  const title=m?.title||L("macOS 系统语音");
  const attr=`data-id="${id}"`;
  const q=state.tasks.find(t=>t.kind==="quantize"&&t.model===id);
  const loaded=m&&actualPrecision(m);
  const tool={chat:L("用于对话"),asr:L("开始转写"),tts:L("开始朗读"),generate:L("生成短片")}[kind];
  const type={chat:L("对话"),asr:L("语音转写"),tts:L("语音合成"),generate:L("视频生成")}[kind];
  let meta=L("语音合成 · 使用本机声音");
  if(m){
    const versions=packInfo(id).versions;
    const copies=Object.keys(versions).sort((a,b)=>Number(b)-Number(a));
    const total=copies.reduce((sum,v)=>sum+versions[v],m.bytes);
    const list=kind==="asr"?copies.map(v=>bitsLabel(m,v)).join("、"):copies.join("、")+(" "+L("位"));
    const details=copies.length?(L("副本")+" ")+list+(" "+L("· 共")+" ")+mb(total):mb(m.bytes);
    meta=vendorInfo(id).vendor+" · "+type+" · "+(fixedModel(m)?"":(m.localOnly?L("混合"):L("原始"))+" "+m.bits+(" "+L("位 ·")+" "))+details+(m.bundled?(" "+L("· 内置")):"");
  }
  if(m?.system)meta=L("本机系统模型 · 仅实时对话");
  else if(m?.format==="GGUF")meta="GGUF · llama.cpp · "+mb(m.bytes);
  const picker=system?("<span class=\"systemPrecision\" title=\""+L("精度由 macOS 决定")+"\">"+L("系统管理")+"</span>"):precisionPicker(m,!!q);
  const status=loaded?`<span class="loaded"><i class="dot"></i>${esc(loaded)}</span>`:"";
  const more=system?'<span class="moreSpace"></span>':button("modelInfo","","info","infoButton",
      attr+` title="${L("管理精度和文件")}" aria-label="${L("管理")} ${esc(title)} ${L("的精度和文件")}"`);
  const progress=q?`<div class="quantProgress" data-progress="${id}" role="status">
     <span>${esc(statusText(q.stage))}</span><div class="track"><i style="width:${q.percent}%"></i></div>
     ${button("cancel",L("取消"),"","flat",`data-id="${q.id}"`)}</div>`:"";
  return `<div class="modelUnit"><div class="installedRow">
      <div class="modelName">${modelTile(kind)}<div><div class="nameLine"><strong>${system?esc(title):modelTitle(m)}</strong>${kind==="chat"?qualityLabel(m):""}${status}</div><small>${esc(meta)}${memoryHint(m)}</small>${m&&packInfo(m.id).inspection?.layers?`<small class="modelCalibration">${esc(calibrationNote(m))}</small>`:""}</div></div>
      ${picker}<div class="model-actions">${button(system?"goTts":"use",tool,"","useModel",attr)}${more}</div>
    </div>${progress}</div>`;
}
function modelRow(m){
  const name=m.id, audio=m.kind==="asr", motion=m.kind==="generate";
  const managed=storeState.items[name]==="managed", attr=`data-id="${name}"`;
  const active=storeState.transfer?.name===name;
  const unavailable=storeState.transfer||state.paused||!ready;
  let detail=(motion?L("视频生成 · 含文字编码与视频解码"):audio?L("语音转写 · 多语种"):
    name===voiceQwen?L("语音合成 · 九种音色 · 含北京话和四川话"):
    name===voiceKokoro?L("语音合成 · 8 种普通话与 2 种英语音色"):
    name===voiceVox?L("语音合成 · 声音描述 · 本地 MLX"):name===voiceFish?L("语音合成 · 研究及非商用许可"):
    m.localOnly?L("对话 · 2–4 位混合 · 需 P14 分片和分词器"):
    `${modelPurpose(m)} · ${esc(bitsLabel(m,m.bits))}${m.moe?" · MoE":""}${m.textOnly?(" "+L("· 仅文本")):""}`);
  detail+=memoryHint(m);
  let tools="";
  if(m.bundled){
    detail=L("内置文件缺失或损坏");
    tools=("<small>"+L("请重新安装应用")+"</small>");
  }else if(storeState.items[name]==="external"){
    detail=L("目标目录含其他文件");
    tools=button("modelFolder",L("查看目录"),"folder");
  }else if(active){
    detail='<span id="installBytes"></span><span class="track install"><i id="installProgress"></i></span>';
    tools=(storeState.transfer.pausable?button("pauseDownload",L("暂停"),"pause"):"")+button("stopDownload",L("取消"),"x");
  }else if(Object.hasOwn(storeState.partial,name)){
    detail=(storeState.failed===name?esc(statusText(storeState.error))+" · ":"")+(L("已保留")+" ")+mb(storeState.partial[name])+L("，继续时重新校验");
    tools=button("discardDownload",L("清除"),"x","flat",attr+(storeState.transfer?" disabled":""))+
      button("resumeDownload",L("继续下载"),"download","getModel",attr+(unavailable?" disabled":""));
  }else{
    if(storeState.failed===name)detail+='<br><span class="danger">'+esc(statusText(storeState.error))+'</span>';
    const action=m.localOnly?L("导入"):managed?L("修复"):storeState.failed===name?L("重试"):L("下载");
    tools=`<small>${mb(m.localOnly?m.bytes:remaining(m))}</small>`+button(m.localOnly?"importBank":"download",action,m.localOnly?"folder":"download","getModel",attr+(unavailable?" disabled":""));
  }
  if(["tts","asr","video"].includes(route)){
    if(!m.bundled&&!active&&storeState.items[name]!=="external"&&storeState.failed!==name&&!Object.hasOwn(storeState.partial,name))
      detail=managed?L("模型文件有误，可重新下载。"):L("尚未安装。下载或导入后即可离线使用。");
    return `<div class="downloadRow"><small>${detail}</small><div class="model-actions">${tools}</div></div>`;
  }
  const recommended=profile.recommended===name?("<span class=\"recommended\">"+L("推荐")+"</span>"):"";
  const allowPlan=route==="models"&&!m.bundled&&storeState.items[name]!=="external";
  return `<div class="modelUnit downloadRow ${allowPlan?"plannedRow":""}"><div class="modelName">${modelTile(m.kind)}
    <div><div class="nameLine"><strong>${modelTitle(m)}</strong>${recommended}</div><small>${detail}</small></div></div>
    ${allowPlan?planPicker(m):""}<div class="model-actions">${tools}</div></div>`;
}
function hardwareSummary(){
  const sample=profile.sample||{};
  const summary=profile.current?L("检测中…"):sample.tps?`${L("270M 实测")} ${Math.round(sample.tps)} tok/s`:L("检测性能");
  const chip=esc(profile.chip||state.chip||"Apple Silicon");
  return button("hardware",`${chip} · ${GiB(profile.total||state.total)}<i></i>${summary}${icon("info",15)}`,"chip","hardwareLink");
}
function library(){
  const scroll=$("page").querySelector(".scroll")?.scrollTop||0;
  const focus=document.activeElement?.dataset?.precision;
  if(!$("libraryResults")||$("libraryResults").dataset.connected!==String(ready)){
    panel(`<section class="library">
        <div class="box controls libraryPolicy"></div>
        <div class="localImport"><span>${L("本机模型")}</span>
         <div class="row importTools">${button("importLegacy",L("从旧版应用导入…"),"","flat link",storeState.transfer||state.paused?"disabled":"")}${button("importMLX",L("导入 MLX 或 GGUF…"),"folder","flat link")}${button("qualityReference",L("实测对比"),"chart","flat link")}</div></div>
        ${foundationNote()}${catalogBar()}<div id="libraryResults"></div></section>`);
    $("libraryResults").dataset.connected=String(ready);
    bindCatalog();
  }
  setMarkup(document.querySelector(".libraryPolicy"),field(L("自动选择模型"),policyNote(),prefs()));
  preferences();
  const legacy=document.querySelector('.importTools button:first-child');
  if(legacy){
    const active=storeState.transfer?.name==="legacy-app";
    legacy.dataset.action=active?"stopDownload":"importLegacy";
    setText(legacy,active?L("取消导入"):L("从旧版应用导入…"));
    setDisabled(legacy,!ready||!active&&(!!storeState.transfer||state.paused));
    setDisabled(document.querySelector('.importTools [data-action="importMLX"]'),!ready||storeState.transfer||state.paused);
  }
  renderLibraryResults();
  if(focus)$("precision-"+focus)?.focus({preventScroll:true});
  $("page").querySelector(".scroll").scrollTop=scroll;
}
function updatePlan(id,value){
  planned.set(id,value);
  const select=$("plan-"+id);
  if(!select)return;
  const m=modelBy(id);
  if(libraryFilters.fits&&overBudget(m))return renderLibraryResults();
  select.value=value;
  const hint=select.closest(".modelUnit").querySelector("[data-memory]");
  if(hint)hint.outerHTML=memoryHint(m);
}
function renderLibraryResults(){
  const bar=$("catalogSizes");
  bar.hidden=!!libraryFilters.kind&&libraryFilters.kind!=="chat";
  bar.querySelectorAll("[data-scale]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.scale===libraryFilters.scale)));
  $("fits").checked=libraryFilters.fits;
  const results=$("libraryResults");
  results.innerHTML=libraryContent();
  if(!ready){
    for(const el of results.querySelectorAll('select,[data-action="hardware"],[data-action="use"],[data-action="modelInfo"],[data-action="qualityPanel"],[data-action="discardDownload"]'))
      setDisabled(el,true);
  }
  document.querySelectorAll("[data-plan]").forEach(select=>{
    select.onchange=()=>updatePlan(select.dataset.plan,select.value);
  });
  document.querySelectorAll("[data-precision]").forEach(select=>{
    select.onchange=()=>changeMode(modelBy(select.dataset.precision),select);
  });
  refreshProgress();
}
function syncLibraryProgress(){
  for(const node of document.querySelectorAll("[data-fit]")){
    const item=modelBy(node.dataset.fit);
    if(item)setText(node,memoryNote(item));
  }
  for(const q of state.tasks.filter(j=>j.kind==="quantize")){
    const area=document.querySelector(`[data-progress="${q.model}"]`);
    if(!area)continue;
    area.querySelector("span").textContent=statusText(q.stage);
    area.querySelector("i").style.width=q.percent+"%";
  }
}
function changeMode(m,select){
  const v=select.value,info=packInfo(m.id);
  select.value=selectedMode(m);
  if(v==="auto4")return demandDialog(m);
  if(info.estimates[v]&&!info.versions[v])return quantDialog(m,v);
  post("setPrecision",{model:m.id,mode:v});
}
function modal(content){
  const dialog=$("dialog");
  dialog.innerHTML=content;
  const heading=dialog.querySelector("h3,h2");
  if(heading){
    if(!heading.id)heading.id="dialogTitle";
    dialog.setAttribute("aria-labelledby",heading.id);
  }else dialog.removeAttribute("aria-labelledby");
  if(!dialog.open)dialog.showModal();
  dialog.scrollTop=0;
  // Keep the safe action focused. A hidden file link inside <details>
  // must never receive focus ahead of the cancel button.
  (dialog.querySelector('[data-action="close"]')||dialog.querySelector("button:enabled"))?.focus({preventScroll:true});
}
function dialogEnd(confirm,close=L("取消")){
  return `<div class="row dialogEnd"><div class="spacer"></div>${button("close",close)}${confirm}</div>`;
}
function reservationRow(m,bits,automatic=false){
  const charges=packInfo(m.id).reservations;
  const amount=charges?.[bits];
  if(!amount)return "";
  const range=automatic&&amount!==charges[m.bits]?` – ${memorySize(charges[m.bits])}`:"";
  const insufficient=m.kind==="chat"?overBudget(m,amount):state.cap&&amount>state.cap;
  return `<div title="${L("用于任务调度的估算值，实际占用请查看运行状态")}">${L("推理内存预算")}<span>${L("约")} ${memorySize(amount)}${range}</span></div>`+
    (insufficient?`<div><small class="danger">${L("当前档位超出本机预算，建议选择更小的模型或更低精度。")}</small></div>`:"");
}
function riskMessage(m,bits){
  if(m.kind==="asr")return L("低精度可能影响嘈杂环境下的识别准确率。");
  if(Number(bits)!==3)return L("再次量化可能影响回答质量。");
  return L("3 位为实验选项，可能出现答非所问、中英混答或重复。");
}
function demandDialog(m){
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>${esc(m.title)}</small><h3>${L("让 Auto 按需生成 4 位副本？")}</h3></div></div>
    <div class="quantSummary"><div>${L("最多新增磁盘空间")}<span>${L("约")} ${mb(packInfo(m.id).estimates["4"])}</span></div>
      ${reservationRow(m,4,true)}</div>
    <p>${L("只有原模型放不下或内存持续紧张时，才会在本机安排一次量化。系统压力恢复正常后执行，首次对话可能要等一会儿。原文件会保留，回答可能变化。")}</p>
    <p>${L("在开始前选回普通 Auto 可关闭此选项。量化可以取消。")}</p>
    ${dialogEnd(button("allowDemand",L("允许按需生成"),"","primary",`data-id="${m.id}"`))}`);
}
function quantDialog(m,v){
  const info=packInfo(m.id),voice=m.kind==="asr";
  const risk=riskMessage(m,v)+(voice?"":wordSpace()+L("副本会先做中英文试答。偏差较大的副本仅可手动选择。"));
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>${esc(m.title)}</small><h3>${L("生成")} ${esc(bitsLabel(m,v))}${voice?" ":""}${L("副本")}</h3></div></div>
    <div class="quantSummary"><div>${L("源文件")}<span>${esc(bitsLabel(m,m.bits))} · ${mb(m.bytes)}</span></div>
      <div>${L("新增磁盘空间")}<span>${L("约")} ${mb(info.estimates[v])}</span></div>${reservationRow(m,v)}</div>
    <p>${L("在本机转换，原文件会保留。")}${risk}</p>
    <label class="autoOption"><input type="checkbox" id="useAuto">${L("生成后交给 Auto 按需使用")}</label>
    ${dialogEnd(button("createPrecision",L("生成并使用"),"","primary",'data-id="'+m.id+'" data-bits="'+v+'"'))}`);
  $("useAuto").onchange=e=>{
    $("dialog").querySelector('[data-action="createPrecision"]').textContent=e.target.checked?L("生成并启用 Auto"):L("生成并使用");
  };
}
function calibrationNote(m,detail=false){
  const {inspection:a,calibration:c}=packInfo(m.id);
  if(!a?.architecture)return "";
  const status=c?.status||a.status;
  const steps={calibrated:()=>c.counts[1]===c.counts[2]?L("已校准 {0} 层，自动调整 {1} 层",c.checked,c.counts[1]):
      L("已校准 {0} 层，自动调整 {1} 或 {2} 层",c.checked,c.counts[1],c.counts[2]),
    protected:()=>c.reason==="probe_failed"?L("校准未完成，保留原始层精度"):L("试算波动较大，保留原始层精度"),deferred:()=>L("内存充足时再校准"),
    fixed:()=>L("当前格式保留原始层精度"),pending:()=>L("首次 Auto 推理时校准"),
    ready:()=>L("支持本地量化")};
  const summary=steps[status]?.()||"";
  if(!detail)return summary;
  const space=c?.savings?.[2]?L("预计最多减少 {0} 权重占用",mb(c.savings[2])):"";
  return [a.architecture,a.group?L("每组 {0} 个值",a.group):"",summary,space].filter(Boolean).join(" · ");
}
function infoDialog(m){
  if(m.system)return providerDialog(m.id);
  const info=packInfo(m.id);
  const note=fixedModel(m)?esc(modelNotes[m.id]||L("使用模型原始精度。")):
    m.localOnly?L("这是 2–4 位混合专家权重。轻量和极简档只减少专家补偿位，可恢复到完整档。"):
    m.kind==="generate"?L("Auto 在内存吃紧时可将最后一次去噪的部分前馈层降至 6 位。其余步骤保持原精度。"):
    m.kind==="asr"?L("可从原始权重生成本地语音识别副本。Auto 在转写开始时按内存选择版本。"):
    L("Auto 按内存选用已有版本。")+(info.inspection?.layers?L("使用源文件时可动态调整部分前馈层。"):"")+
    L("内存持续紧张时可换用已生成的轻量副本，回答会短暂停顿。手动选择后将固定精度。");
  const attr=`data-id="${m.id}"`;
  const busy=state.tasks.some(t=>t.kind==="quantize"&&t.model===m.id);
  const entries=Object.entries(info.estimates).reverse().map(([bits,size])=>{
    const local=info.versions[bits],data=`${attr} data-bits="${bits}"`;
    const control=info.damaged.includes(bits)?("<small class=\"danger\">"+L("文件异常")+"</small>"):
      button(local?"askDropPrecision":"askQuantize",local?L("移除"):L("生成…"),"",local?"flat danger":"flat link",data+(busy||!local&&state.paused?" disabled":""));
    return `<div><span>${esc(bitsLabel(m,bits))} · ${local?mb(local):(L("约")+" ")+mb(size)}</span>${control}</div>`;
  });
  const managed=storeState.items[m.id]==="managed";
  const hasCopies=Object.keys(info.versions).length>0;
  const source=managed?button("remove",L("移除模型"),"","flat danger",attr+(hasCopies||busy||storeState.transfer?" disabled":"")):
    `<small>${m.bundled?L("内置模型"):L("本地文件")}</small>`;
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>${L("模型管理")}</small><h3>${esc(m.title)}</h3></div></div>
    <div class="versionFiles"><div><span>${L("源文件 ·")} ${esc(bitsLabel(m,m.bits))} · ${mb(m.bytes)}</span>${source}</div>${entries.join("")}</div>
    ${info.inspection?.architecture?`<p class="calibrationNote">${esc(calibrationNote(m,true))}</p>`:""}
    ${m.kind==="chat"?`<div class="modelFacts">${memoryFacts(m)}</div>`:""}
    <p>${note}${managed&&hasCopies?(" "+L("移除模型前请先移除副本。")):""}</p>
    <div class="model-source">${esc(m.repository)} · ${esc(m.license.toUpperCase())}</div>${repoLinks(m)}
    <div class="row"><div class="spacer"></div>${button("close",L("完成"),"","primary")}</div>`);
}
function dropDialog(m,bits){
  const info=packInfo(m.id),switching=info.mode===bits;
  modal(`<h3>${L("移除")} ${esc(bitsLabel(m,bits))}${m.kind==="asr"?" ":""}${L("副本？")}</h3>
    <p>${L("将移除")} ${esc(m.title)} ${L("的本地副本，释放约")} ${mb(info.versions[bits])}${sentenceEnd()}${switching?L("精度改为 Auto。")+wordSpace():""}${L("源文件和其他副本都会保留。")}</p>
    ${dialogEnd(button("dropPrecision",L("移除副本"),"","destructive",`data-id="${m.id}" data-bits="${bits}"`))}`);
}
function refreshSuggestion(){
  const slot=$("hardwareSuggestion");
  if(!slot)return;
  const name=profile.recommended, model=modelBy(name);
  if(!model||profile.language!==$("recommendLang").value||profile.purpose!==$("recommendUse").value){
    setText(slot,L("正在匹配…"));
    return;
  }
  const score=profile.passed==null?"":" · "+profile.passed+"/5";
  const extra=state.installed.includes(name)?
    button("qualityPanel",L("本机质量检查"),"","flat link",`data-id="${name}"`):
    button("download",L("下载")+" "+mb(model.bytes),"download","control",`data-id="${name}" ${storeState.transfer||state.paused?"disabled":""}`);
  slot.innerHTML=`<div class="row"><strong>${esc(modelLabel(name,profile.recommendedBits))}${score}</strong><div class="spacer"></div>${extra}</div>
    <p>${esc(L(profile.message||profile.reason||""))}</p>`;
}
function hardwareDialog(){
  const sample=profile.sample||{};
  const purposes=[["all",L("综合")],["follow",L("多轮对话")],["writing",L("改写")],["code",L("代码")],
    ["instruction",L("信息提取")],["general",L("计算")]];
  const summary=profile.current?L("正在测试内置模型…"):sample.tps?`270M · ${sample.tokens} tokens · ${Math.round(sample.tps)} tok/s`:L("尚未完成测速");
  const action=profile.current?button("skipProbe",L("停止检测"),"","control"):
    button("measure",L("重新检测"),"refresh","control",state.paused?"disabled":"");
  modal(`<h3>${esc(profile.chip||state.chip)} · ${GiB(profile.total||state.total)}</h3>
    <div class="quantSummary"><div>${L("本机实测")}<span>${summary}</span></div>
    ${sample.tps?`<div>${L("首字耗时")}<span>${sample.ms} ms</span></div><div>${L("MLX 峰值")}<span>${mb(sample.peak)}</span></div>`:""}
    </div>
    <div class="hardwarePickers">
      <label>${L("主要语言")}${opt("recommendLang",profileLanguage(),Object.entries(reportLanguages))}</label>
      <label>${L("模型用途")}${opt("recommendUse",profile.purpose||"all",purposes)}</label>
    </div>
    <section id="hardwareSuggestion" aria-live="polite"></section>
    <div class="row">${action}<div class="spacer"></div>${button("close",L("完成"),"","primary")}</div>`);
  function suggest(){
    post("refreshProfile",{language:$("recommendLang").value,purpose:$("recommendUse").value});
  }
  $("recommendLang").onchange=e=>{recommendLanguage=e.target.value;suggest();};
  $("recommendUse").onchange=suggest;
  refreshSuggestion();
  suggest();
}
function installIntent(m){
  const mode=planned.get(m.id)||selectedMode(m);
  const prepare=$("autoCopy")?.value;
  return mode==="auto"&&prepare?{mode,prepare:Number(prepare)}:{mode};
}
function acceptInstall(b,operation){
  const model=b.dataset.id,precision=installIntent(modelBy(model));
  const slot=b.dataset.apiSlot;
  apiInstall=slot?{slot,model,previous:current(slot,true)}:null;
  $("dialog").close();
  post(operation,{model,precision});
}
function refreshInstall(m){
  const p=installIntent(m),info=packInfo(m.id);
  const later=p.mode==="auto4";
  const target=later?4:p.prepare || (info.estimates[p.mode]&&!info.versions[p.mode]?Number(p.mode):0);
  const size=target?info.estimates[String(target)]:0;
  const sourceLabel=m.localOnly?L("导入文件"):L("源文件");
  const summary=`<div>${sourceLabel}<span>${esc(bitsLabel(m,m.bits))} · ${mb(m.bytes)}</span></div>`+
    (target?`<div>${later?L("按需生成"):L("本地副本")}<span>${esc(bitsLabel(m,target))} ${L("· 约")} ${mb(size)}</span></div>
        <div>${later?L("磁盘合计上限"):L("磁盘合计")}<span>${L("约")} ${mb(size+m.bytes)}</span></div>`:"")+
    reservationRow(m,target || (p.mode==="auto"?m.bits:p.mode),later||p.mode==="auto");
  const disk=(m.localOnly?m.bytes:remaining(m))+(later?0:size)+512*1048576;
  const shortage=Number.isFinite(profile.disk)&&disk>profile.disk;
  const over=Number.isFinite(profile.modelRoom)&&disk-512*1048576>profile.modelRoom;
  $("installSizes").innerHTML=summary+(m.localOnly?"":`<div>${L("还需下载约")}<span>${mb(remaining(m))}</span></div>`)+
    (shortage?`<div><small class="overBudget">${L("上次检测可用磁盘约 {0}，安装前请腾出空间。",mb(profile.disk))}</small></div>`:"")+
    (over?`<div><small class="overBudget">${L("超出模型存储预算，请调整预算或在模型库中释放空间。")}</small></div>`:"");
  const risk=riskMessage(m,target);
  const format=m.textOnly?L("当前仅用于文本对话。"):"";
  const note=later?L("仅当源模型放不下或内存持续紧张时，Auto 才会安排一次 4 位量化。系统压力恢复正常后执行，保留源文件。回答可能变化。"):target?`${L("校验后在本机生成")} ${target} ${L("位副本，保留源文件。")}${risk?wordSpace()+risk:""}`:
    m.kind==="chat"&&m.bits===3?riskMessage(m,3):
    m.localOnly?L("仅兼容本地 P14 分片和匹配的 Qwen3.6 分词器。原始目录不会改变。"):
    m.id===voiceFish?L("仅研究及非商用用途免费，商业使用须另获 Fish Audio 授权。"):
    m.id===voiceVox?L("在本机运行，支持用文字描述声音。"):
    m.kind==="generate"?L("已安装其他视频模型时，自动复用相同的编码器和解码器。")+wordSpace()+(fixedModel(m)?L("使用 16 位去噪。"):L("6 位选项只影响最后一步的部分前馈层。")):"";
  const from=m.localOnly?"":(!$("dialog").querySelector("[data-action=importModel]")?L("从 Hugging Face 下载固定版本。"):L("可从 Hugging Face 下载，也可导入同一版本的本地文件。"));
  const api=$("beginInstall").dataset.apiSlot;
  $("installDetails").textContent=[from,format,note,api?L("校验完成后会设为此接口的默认模型，桌面选择保持不变。"):""].filter(Boolean).join(wordSpace());
  $("beginInstall").textContent=api?(m.localOnly?L("导入并设为 API 默认"):L("下载并设为 API 默认")):m.localOnly?L("选择目录"):later?L("下载并允许量化"):target?L("下载并量化"):L("开始下载");
}
function modelDialog(name,remove,apiSlot=""){
  const m=modelBy(name);
  if(!m||m.bundled)return;
  const attr=`data-id="${name}"`;
  if(remove){
    const note=m.localOnly||m.imported?L("原始目录不会改变，需要时可再次导入。"):L("需要时可以重新下载。");
    modal(`<h3>${L("移除")} ${esc(m.title)}？</h3><p>${L("从本机移除")} ${mb(m.bytes)} ${L("的源文件，已有对话会保留。")}${note}</p>
      ${dialogEnd(button("confirmRemove",L("移除模型"),"","destructive",attr))}`);
    return;
  }
  const info=packInfo(name);
  const options=Object.keys(info.estimates).reverse().filter(v=>!info.versions[v]&&!info.damaged.includes(v));
  const auto=options.length?`<label id="planExtra">${L("为 Auto 预备轻量版")}
        ${opt("autoCopy","",[["",L("暂不生成")],...options.map(v=>[v,`${bitsLabel(m,v)} · ${mb(info.estimates[v])}`])])}</label>`:"";
  const repo=m.repository+(m.kind==="generate"?" + PandacatAI/umt5-xxl-enc-mlx-q8":"");
  const license=m.id===voiceFish?button("fishLicense",L("查看许可"),"","flat link"):"";
  const local=m.localOnly?"":button("importModel",L("本地导入"),"folder","flat link",attr+(" title=\""+L("仅导入与当前仓库版本一致的文件")+"\""));
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>${m.localOnly?L("本地导入"):L("安装模型")}</small><h3>${esc(m.title)}</h3></div></div>
    <div class="installPlan" ${fixedModel(m)?"hidden":""}><label>${L("推理精度")}${planPicker(m,true)}</label>${auto}</div>
    <div class="quantSummary" id="installSizes"></div><p id="installDetails"></p>
    ${referenceSummary(m)}
    <div class="model-source">${esc(repo)} · ${esc(m.license.toUpperCase())} ${license}</div>${repoLinks(m)}
    <div class="row">${local}<div class="spacer"></div>${button("close",L("取消"))}
    ${button(m.localOnly?"chooseBank":"confirmInstall",L("继续"),"","primary",attr+' id="beginInstall"')}</div>`);
  if(apiSlot){
    $("beginInstall").dataset.apiSlot=apiSlot;
    const picker=$("dialog").querySelector("[data-action=importModel]");
    if(picker)picker.dataset.apiSlot=apiSlot;
  }
  function refresh(){
    if($("planExtra"))$("planExtra").hidden=$("installMode").value!=="auto";
    refreshInstall(m);
  }
  $("installMode").onchange=e=>{
    updatePlan(name,e.target.value);
    refresh();
  };
  if($("autoCopy"))$("autoCopy").onchange=refresh;
  refresh();
}
const modelActions={
  importMLX:()=>post("importMLX"),
  allowDemand:b=>{
    $("dialog").close();
    post("setPrecision",{model:b.dataset.id,mode:"auto4"});
  },
  fishLicense:()=>post("fishLicense"),
  hardware:hardwareDialog,
  modelInfo:b=>infoDialog(modelBy(b.dataset.id)),
  askQuantize:b=>quantDialog(modelBy(b.dataset.id),b.dataset.bits),
  askDropPrecision:b=>dropDialog(modelBy(b.dataset.id),b.dataset.bits),
  dropPrecision:b=>{
    $("dialog").close();
    post("removePrecision",{model:b.dataset.id,bits:Number(b.dataset.bits)});
  },
  createPrecision:b=>{
    const model=b.dataset.id,bits=Number(b.dataset.bits),useAuto=$("useAuto").checked;
    $("dialog").close();
    submit("quantize",{model,bits,useAuto},{model,bits},true);
  },
  importBank:b=>modelDialog(b.dataset.id,false),
  chooseBank:b=>acceptInstall(b,"importBank"),
  importModel:b=>acceptInstall(b,"importModel"),
  download:b=>modelDialog(b.dataset.id,false),
  remove:b=>modelDialog(b.dataset.id,true),
  stopDownload:()=>post("stopDownload"),
  pauseDownload:()=>post("pauseDownload"),
  resumeDownload:b=>post("download",{model:b.dataset.id}),
  discardDownload:b=>modal(`<h3>${L("清除下载进度？")}</h3><p>${L("只移除")} ${esc(modelBy(b.dataset.id).title)} ${L("未安装的缓存，下次将重新下载。")}</p>${dialogEnd(button("confirmDiscard",L("清除"),"","destructive",'data-id="'+b.dataset.id+'"'))}`),
  confirmDiscard:b=>{$("dialog").close();post("discardDownload",{model:b.dataset.id});},
  confirmInstall:b=>acceptInstall(b,"download"),
  confirmRemove:b=>{$("dialog").close();post("removeModel",{model:b.dataset.id});},
  modelFolder:()=>post("modelFolder")
};
