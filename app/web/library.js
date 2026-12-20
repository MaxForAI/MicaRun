"use strict";
let apiInstall=null;
let storeState={items:{}, partial:{}, transfer:null, error:"", failed:""};
const packInfo = id=>state.precisionLibrary?.[id]||{choices:[],versions:{},estimates:{},damaged:[]};
const fixedModel=m=>packInfo(m.id).choices.length===1;
function selectedMode(m){
  if(fixedModel(m))return String(m.bits);
  return packInfo(m.id).mode || (m.kind==="chat" && state.adaptive===false ?
    (m.localOnly?"source":String(m.bits)) : "auto");
}
function bitsLabel(m, bits){
  if(m.localOnly)return ({source:"完整",light:"轻量",compact:"极简"})[bits]||"2–4 位";
  if(m.kind==="generate")return String(bits)==="6"?"末步局部 6 位":bits+" 位";
  if(m.kind==="asr" && String(bits)!=="16")return `Q${bits}_0`;
  return bits+" 位";
}
function modelLabel(id,actual){
  const m=modelBy(id);
  if(!m)return systemModel(id)?.title||id||"";
  const mode=selectedMode(m);
  const bits=actual!=null?(actual||m.bits):(["auto","auto4"].includes(mode)?m.bits:mode);
  return m.title+" · "+bitsLabel(m,bits);
}
function choiceLabel(m){
  const mode=selectedMode(m);
  let prefix=m.title;
  if(m.title==="Qwen3 0.6B" && models.filter(x=>x.title===m.title && state.installed.includes(x.id)).length>1){
    prefix+=`（源 ${m.bits} 位）`;
  }
  return prefix+" · "+(["auto","auto4"].includes(mode)?"Auto":bitsLabel(m,mode));
}
function autoLabel(){
  const available=models.filter(m=>m.kind==="chat"&&!m.manualOnly&&state.installed.includes(m.id));
  if(!ready)return "准备中";
  if(!available.length)return "暂无可用模型";
  return available.length>1?"自动选择模型":choiceLabel(available[0]);
}
function receiveStore(e){
  if(e.event==="progress"){
    storeState.transfer=e;
    refreshProgress();
    if(route==="generate")syncMotion();
    return;
  }
  if(!e.result&&!e.message&&sameData(storeState.items,e.items)&&
     sameData(storeState.partial,e.partial||{})&&sameData(storeState.transfer,e.transfer))return;
  storeState.items=e.items;
  storeState.partial=e.partial||{};
  storeState.transfer=e.transfer;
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
      e.message=modelName(e.name)+" 已设为 API 默认模型";
    }
  }
  if(e.message)toast(e.message);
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
  $("installBytes").textContent=percent>=100?"正在校验文件…":mb(f.bytes)+" / "+mb(f.total)+" · "+percent+"%";
}
const planned=new Map();
function planPicker(m,dialog=false){
  if(!dialog&&fixedModel(m))return fixedLabel(m);
  const info=packInfo(m.id),value=planned.get(m.id)||selectedMode(m);
  const choices=info.choices.map(v=>`<option value="${v}" ${v===value?"selected":""}
    ${info.damaged.includes(v)?"disabled":""}>${esc(modeTitle(m,v).replace("生成…","量化"))}</option>`);
  const attrs=dialog?'id="installMode"':`id="plan-${m.id}" data-plan="${m.id}"`;
  return `<span class="precisionPicker"><select ${attrs} aria-label="安装 ${esc(m.title)} 的推理精度"
    ${fixedModel(m)||!info.choices.length||storeState.transfer?.name===m.id?"disabled":""}>${choices.join("")}</select></span>`;
}
function modeTitle(m,mode){
  const info=packInfo(m.id);
  if(mode==="auto")return "Auto · 自动";
  if(mode==="auto4")return "Auto · 按需量化";
  const title=bitsLabel(m,mode);
  if(info.damaged.includes(mode))return title+" · 需检查";
  if(mode==="3")return title+(info.versions[mode]?" · 实验":" · 实验…");
  if(info.versions[mode])return title+" · 本地";
  if(info.estimates[mode])return title+" · 生成…";
  if(m.localOnly||m.kind==="generate")return title;
  return title+" · 原始";
}
function fixedLabel(m){
  return '<span class="systemPrecision">'+esc(bitsLabel(m,m.bits))+' · 固定</span>';
}
function precisionPicker(m,locked=false){
  if(fixedModel(m))return fixedLabel(m);
  const info=packInfo(m.id),current=selectedMode(m);
  const choices=info.choices.map(v=>`<option value="${v}" ${current===v?"selected":""}
    ${info.damaged.includes(v)||state.paused&&info.estimates[v]&&!info.versions[v]?"disabled":""}>${esc(modeTitle(m,v))}</option>`);
  return `<div class="precisionPicker"><select aria-label="${esc(m.title)} 源 ${esc(m.bits)} 位推理精度"
      id="precision-${m.id}" data-precision="${m.id}" ${locked||!info.choices.length?"disabled":""}>${choices.join("")}</select>
      </div>`;
}
function actualPrecision(m){
  const job=state.tasks.find(j=>j.kind===m.kind&&j.running&&j.model===m.id);
  if(m.kind==="chat"&&state.warm===m.id){
    const p=state.precision;
    const value=p?.level?(p.scope==="experts"?bitsLabel(m,p.level===2?"compact":"light"):`${state.warmBits} / ${p.bits} 位混合`):
      bitsLabel(m,m.localOnly?"source":state.warmBits||m.bits);
    return (job?"推理中":"已加载")+" · "+value;
  }
  if(job&&m.kind!=="chat")return "运行中 · "+bitsLabel(m,job.finalBits||job.bits||m.bits);
  return "";
}
function modelTile(kind){
  return `<span class="modelTile ${kind}">${icon(kind==="chat"?"models":kind,19)}</span>`;
}
function installedRow(m){
  const system=!m,kind=m?.kind||"tts",id=m?.id||"system";
  const title=m?.title||"macOS 系统语音";
  const attr=`data-id="${id}"`;
  const q=state.tasks.find(t=>t.kind==="quantize"&&t.model===id);
  const loaded=m&&actualPrecision(m);
  const tool={chat:"用于对话",asr:"开始转写",tts:"开始朗读",generate:"生成短片"}[kind];
  const type={chat:"对话",asr:"语音转写",tts:"语音合成",generate:"视频生成"}[kind];
  let meta="语音合成 · 使用本机声音";
  if(m){
    const versions=packInfo(id).versions;
    const copies=Object.keys(versions).sort((a,b)=>Number(b)-Number(a));
    const total=copies.reduce((sum,v)=>sum+versions[v],m.bytes);
    const list=kind==="asr"?copies.map(v=>bitsLabel(m,v)).join("、"):copies.join("、")+" 位";
    const details=copies.length?"副本 "+list+" · 共 "+mb(total):mb(m.bytes);
    meta=vendorInfo(id).vendor+" · "+type+" · "+(fixedModel(m)?"":(m.localOnly?"混合":"原始")+" "+m.bits+" 位 · ")+details+(m.bundled?" · 内置":"");
  }
  const picker=system?'<span class="systemPrecision" title="精度由 macOS 决定">系统管理</span>':precisionPicker(m,!!q);
  const status=loaded?`<span class="loaded"><i class="dot"></i>${esc(loaded)}</span>`:"";
  const more=system?'<span class="moreSpace"></span>':button("modelInfo","","info","infoButton",
      attr+` title="管理精度和文件" aria-label="管理 ${esc(title)} 的精度和文件"`);
  const progress=q?`<div class="quantProgress" data-progress="${id}" role="status">
     <span>${esc(q.stage)}</span><div class="track"><i style="width:${q.percent}%"></i></div>
     ${button("cancel","取消","","flat",`data-id="${q.id}"`)}</div>`:"";
  return `<div class="modelUnit"><div class="installedRow">
      <div class="modelName">${modelTile(kind)}<div><div class="nameLine"><strong>${system?esc(title):modelTitle(m)}</strong>${status}</div><small>${esc(meta)}</small></div></div>
      ${picker}<div class="model-actions">${button(system?"goTts":"use",tool,"","useModel",attr)}${more}</div>
    </div>${progress}</div>`;
}
function modelRow(m){
  const name=m.id, audio=m.kind==="asr", motion=m.kind==="generate";
  const managed=storeState.items[name]==="managed", attr=`data-id="${name}"`;
  const active=storeState.transfer?.name===name;
  const unavailable=storeState.transfer||state.paused||!ready;
  let detail=(motion?"视频生成 · 含文字编码与视频解码":audio?"语音转写 · 多语种":
    name===voiceQwen?"语音合成 · 九种音色 · 含北京话和四川话":
    name===voiceKokoro?"语音合成 · 8 种普通话与 2 种英语音色":
    name===voiceVox?"语音合成 · 声音描述 · 本地 MLX":name===voiceFish?"语音合成 · 研究及非商用许可":
    m.localOnly?"对话 · 2–4 位混合 · 需 P14 分片和分词器":
    `对话 · 原始 ${m.bits} 位${name==="qwen35-9b-8bit"?" · 仅文本":""}`);
  if(m.manualOnly&&!m.localOnly)detail+=" · 手动选用";
  let tools="";
  if(m.bundled){
    detail="内置文件缺失或损坏";
    tools='<small>请重新安装应用</small>';
  }else if(storeState.items[name]==="external"){
    detail="目标目录含其他文件";
    tools=button("modelFolder","查看目录","folder");
  }else if(active){
    detail='<span id="installBytes"></span><span class="track install"><i id="installProgress"></i></span>';
    tools=(storeState.transfer.pausable?button("pauseDownload","暂停","pause"):"")+button("stopDownload","取消","x");
  }else if(Object.hasOwn(storeState.partial,name)){
    detail=(storeState.failed===name?esc(storeState.error)+" · ":"")+"已保留 "+mb(storeState.partial[name])+"，继续时重新校验";
    tools=button("discardDownload","清除","x","flat",attr+(storeState.transfer?" disabled":""))+
      button("resumeDownload","继续下载","download","getModel",attr+(unavailable?" disabled":""));
  }else{
    if(storeState.failed===name)detail+='<br><span class="danger">'+esc(storeState.error)+'</span>';
    const action=m.localOnly?"导入":managed?"修复":storeState.failed===name?"重试":"下载";
    tools=`<small>${mb(m.localOnly?m.bytes:remaining(m))}</small>`+button(m.localOnly?"importBank":"download",action,m.localOnly?"folder":"download","getModel",attr+(unavailable?" disabled":""));
  }
  if(["tts","asr","video"].includes(route)){
    if(!m.bundled&&!active&&storeState.items[name]!=="external"&&storeState.failed!==name&&!Object.hasOwn(storeState.partial,name))
      detail=managed?"模型文件有误，可重新下载。":"尚未安装。下载或导入后即可离线使用。";
    return `<div class="downloadRow"><small>${detail}</small><div class="model-actions">${tools}</div></div>`;
  }
  const recommended=profile.recommended===name?'<span class="recommended">推荐</span>':"";
  const allowPlan=route==="models"&&!m.bundled&&storeState.items[name]!=="external";
  return `<div class="modelUnit downloadRow ${allowPlan?"plannedRow":""}"><div class="modelName">${modelTile(m.kind)}
    <div><div class="nameLine"><strong>${modelTitle(m)}</strong>${recommended}</div><small>${detail}</small></div></div>
    ${allowPlan?planPicker(m):""}<div class="model-actions">${tools}</div></div>`;
}
function hardwareSummary(){
  const sample=profile.sample||{};
  const summary=profile.current?"检测中…":sample.tps?`270M 实测 ${Math.round(sample.tps)} tok/s`:"检测性能";
  const chip=esc(profile.chip||state.chip||"Apple Silicon");
  return button("hardware",`${chip} · ${GiB(profile.total||state.total)}<i></i>${summary}${icon("info",15)}`,"chip","hardwareLink");
}
function library(){
  const scroll=$("page").querySelector(".scroll")?.scrollTop||0;
  const focus=document.activeElement?.dataset?.precision;
  if(!$("libraryResults")){
    panel(`<section class="library">
        <div class="box controls libraryPolicy"></div>
        ${catalogBar()}<div id="libraryResults"></div></section>`);
    bindCatalog();
  }
  setMarkup(document.querySelector(".libraryPolicy"),field("自动选择模型",policyNote(),prefs()));
  preferences();
  renderLibraryResults();
  if(focus)$("precision-"+focus)?.focus({preventScroll:true});
  $("page").querySelector(".scroll").scrollTop=scroll;
}
function renderLibraryResults(){
  $("libraryResults").innerHTML=libraryContent();
  document.querySelectorAll("[data-plan]").forEach(select=>{
    select.onchange=()=>planned.set(select.dataset.plan,select.value);
  });
  document.querySelectorAll("[data-precision]").forEach(select=>{
    select.onchange=()=>changeMode(modelBy(select.dataset.precision),select);
  });
  refreshProgress();
}
function syncLibraryProgress(){
  for(const q of state.tasks.filter(j=>j.kind==="quantize")){
    const area=document.querySelector(`[data-progress="${q.model}"]`);
    if(!area)continue;
    area.querySelector("span").textContent=q.stage;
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
function dialogEnd(confirm,close="取消"){
  return `<div class="row dialogEnd"><div class="spacer"></div>${button("close",close)}${confirm}</div>`;
}
function reservationRow(m,bits,automatic=false){
  const charges=packInfo(m.id).reservations;
  const amount=charges?.[bits];
  if(!amount)return "";
  const range=automatic&&amount!==charges[m.bits]?` – ${mb(charges[m.bits])}`:"";
  const voice=m.kind==="chat"?(state.asrReserve??(modelBy("whisper-base")?.estimateMiB||0)*1048576):0;
  const insufficient=state.cap && amount+voice>state.cap;
  return `<div title="用于任务调度的估算值，实际占用请查看运行状态">推理内存预算<span>约 ${mb(amount)}${range}</span></div>`+
    (insufficient?`<div><small class="danger">当前档位超出本机预算，建议选择更小的模型或更低精度。</small></div>`:"");
}
function riskMessage(m,bits){
  if(m.kind==="asr")return "低精度可能影响嘈杂环境下的识别准确率。";
  if(Number(bits)!==3)return "再次量化可能影响回答质量。";
  return m.id.startsWith("qwen3-06")?"0.6B 降到 3 位后容易答错或重复，建议保留 4 位或更高精度。":
    "3 位为实验选项，可能出现答非所问、中英混答或重复。";
}
function demandDialog(m){
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>${esc(m.title)}</small><h3>让 Auto 按需生成 4 位副本？</h3></div></div>
    <div class="quantSummary"><div>最多新增磁盘空间<span>约 ${mb(packInfo(m.id).estimates["4"])}</span></div>
      ${reservationRow(m,4,true)}</div>
    <p>只有原模型放不下或内存持续紧张时，才会在本机安排一次量化。系统压力恢复正常后执行，首次对话可能要等一会儿。原文件会保留，回答可能变化。</p>
    <p>在开始前选回普通 Auto 可关闭此选项。量化可以取消。</p>
    ${dialogEnd(button("allowDemand","允许按需生成","","primary",`data-id="${m.id}"`))}`);
}
function quantDialog(m,v){
  const info=packInfo(m.id),voice=m.kind==="asr";
  const risk=riskMessage(m,v);
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>${esc(m.title)}</small><h3>生成 ${esc(bitsLabel(m,v))}${voice?" ":""}副本</h3></div></div>
    <div class="quantSummary"><div>源文件<span>${esc(bitsLabel(m,m.bits))} · ${mb(m.bytes)}</span></div>
      <div>新增磁盘空间<span>约 ${mb(info.estimates[v])}</span></div>${reservationRow(m,v)}</div>
    <p>在本机转换，原文件会保留。${risk}</p>
    <label class="autoOption"><input type="checkbox" id="useAuto">生成后交给 Auto 按需使用</label>
    ${dialogEnd(button("createPrecision","生成并使用","","primary",'data-id="'+m.id+'" data-bits="'+v+'"'))}`);
  $("useAuto").onchange=e=>{
    $("dialog").querySelector('[data-action="createPrecision"]').textContent=e.target.checked?"生成并启用 Auto":"生成并使用";
  };
}
function infoDialog(m){
  const info=packInfo(m.id);
  const note=fixedModel(m)?esc(modelNotes[m.id]||"使用模型原始精度。"):
    m.localOnly?"这是 2–4 位混合专家权重。轻量和极简档只减少专家补偿位，可恢复到完整档。":
    m.kind==="generate"?"Auto 在内存吃紧时可将最后一次去噪的部分前馈层降至 6 位。其余步骤保持原精度。":
    m.kind==="asr"?"可从原始权重生成本地语音识别副本。Auto 在转写开始时按内存选择版本。":
    "Auto 按内存选用已有版本。"+(m.id==="qwen3-06-4bit"?"均衡模式会尽量保持 4 位。":
    ["qwen3-06-8bit","qwen3-4b-instruct","qwen35-9b-8bit"].includes(m.id)?"使用源文件时可动态调整部分前馈层。":"")+
    "内存持续紧张时可换用已生成的轻量副本，回答会短暂停顿。手动选择后将固定精度。";
  const attr=`data-id="${m.id}"`;
  const busy=state.tasks.some(t=>t.kind==="quantize"&&t.model===m.id);
  const entries=Object.entries(info.estimates).reverse().map(([bits,size])=>{
    const local=info.versions[bits],data=`${attr} data-bits="${bits}"`;
    const control=info.damaged.includes(bits)?'<small class="danger">文件异常</small>':
      button(local?"askDropPrecision":"askQuantize",local?"移除":"生成…","",local?"flat danger":"flat link",data+(busy||!local&&state.paused?" disabled":""));
    return `<div><span>${esc(bitsLabel(m,bits))} · ${local?mb(local):"约 "+mb(size)}</span>${control}</div>`;
  });
  const managed=storeState.items[m.id]==="managed";
  const hasCopies=Object.keys(info.versions).length>0;
  const source=managed?button("remove","移除模型","","flat danger",attr+(hasCopies||busy||storeState.transfer?" disabled":"")):
    `<small>${m.bundled?"内置模型":"本地文件"}</small>`;
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>模型管理</small><h3>${esc(m.title)}</h3></div></div>
    <div class="versionFiles"><div><span>源文件 · ${esc(bitsLabel(m,m.bits))} · ${mb(m.bytes)}</span>${source}</div>${entries.join("")}</div>
    <p>${note}${managed&&hasCopies?" 移除模型前请先移除副本。":""}</p>
    <div class="model-source">${esc(m.repository)} · ${esc(m.license.toUpperCase())}</div>${repoLinks(m)}
    <div class="row"><div class="spacer"></div>${button("close","完成","","primary")}</div>`);
}
function dropDialog(m,bits){
  const info=packInfo(m.id),switching=info.mode===bits;
  modal(`<h3>移除 ${esc(bitsLabel(m,bits))}${m.kind==="asr"?" ":""}副本？</h3>
    <p>将移除 ${esc(m.title)} 的本地副本，释放约 ${mb(info.versions[bits])}。${switching?"精度改为 Auto。":""}源文件和其他副本都会保留。</p>
    ${dialogEnd(button("dropPrecision","移除副本","","destructive",`data-id="${m.id}" data-bits="${bits}"`))}`);
}
function hardwareDialog(){
  const sample=profile.sample||{}, name=profile.recommended;
  const summary=profile.current?"正在测试内置模型…":sample.tps?`270M · ${sample.tokens} tokens · ${Math.round(sample.tps)} tok/s`:"尚未完成测速";
  const action=profile.current?button("skipProbe","停止检测","","control"):
    button("measure","重新检测","refresh","control",state.paused?"disabled":"");
  modal(`<h3>${esc(profile.chip||state.chip)} · ${GiB(profile.total||state.total)}</h3>
    <div class="quantSummary"><div>本机实测<span>${summary}</span></div>
    ${sample.tps?`<div>首字耗时<span>${sample.ms} ms</span></div><div>MLX 峰值<span>${mb(sample.peak)}</span></div>`:""}
    </div><p>${name?"建议使用 "+esc(modelLabel(name,modelBy(name)?.bits))+"。":""}${esc(profile.message||profile.reason||"")}</p>
    <div class="row">${action}<div class="spacer"></div>${button("close","完成","","primary")}</div>`);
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
  const sourceLabel=m.localOnly?"导入文件":"源文件";
  const summary=`<div>${sourceLabel}<span>${esc(bitsLabel(m,m.bits))} · ${mb(m.bytes)}</span></div>`+
    (target?`<div>${later?"按需生成":"本地副本"}<span>${esc(bitsLabel(m,target))} · 约 ${mb(size)}</span></div>
        <div>${later?"磁盘合计上限":"磁盘合计"}<span>约 ${mb(size+m.bytes)}</span></div>`:"")+
    reservationRow(m,target || (p.mode==="auto"?m.bits:p.mode),later||p.mode==="auto");
  $("installSizes").innerHTML=summary+(m.localOnly?"":`<div>还需下载约<span>${mb(remaining(m))}</span></div>`);
  const risk=riskMessage(m,target);
  const format=m.id==="qwen35-9b-8bit"?"当前仅用于文本对话。":"";
  const note=later?"仅当源模型放不下或内存持续紧张时，Auto 才会安排一次 4 位量化。系统压力恢复正常后执行，保留源文件。回答可能变化。":target?`校验后在本机生成 ${target} 位副本，保留源文件。${risk}`:
    m.localOnly?"仅兼容本地 P14 分片和匹配的 Qwen3.6 分词器。原始目录不会改变。":
    m.id===voiceFish?"仅研究及非商用用途免费，商业使用须另获 Fish Audio 授权。":
    m.id===voiceVox?"在本机运行，支持用文字描述声音。":
    m.kind==="generate"?"已安装其他视频模型时，自动复用相同的编码器和解码器。"+(fixedModel(m)?"使用 16 位去噪。":"6 位选项只影响最后一步的部分前馈层。"):"";
  const from=m.localOnly?"":(!$("dialog").querySelector("[data-action=importModel]")?"从 Hugging Face 下载固定版本。":"可从 Hugging Face 下载，也可导入同一版本的本地文件。");
  const api=$("beginInstall").dataset.apiSlot;
  $("installDetails").textContent=from+format+note+(api?"校验完成后会设为此接口的默认模型，桌面选择保持不变。":"");
  $("beginInstall").textContent=api?(m.localOnly?"导入并设为 API 默认":"下载并设为 API 默认"):m.localOnly?"选择目录":later?"下载并允许量化":target?"下载并量化":"开始下载";
}
function modelDialog(name,remove,apiSlot=""){
  const m=modelBy(name);
  if(!m||m.bundled)return;
  const attr=`data-id="${name}"`;
  if(remove){
    const note=m.localOnly?"原始目录不会改变，需要时可再次导入。":"需要时可以重新下载。";
    modal(`<h3>移除 ${esc(m.title)}？</h3><p>从本机移除 ${mb(m.bytes)} 的源文件，已有对话会保留。${note}</p>
      ${dialogEnd(button("confirmRemove","移除模型","","destructive",attr))}`);
    return;
  }
  const info=packInfo(name);
  const options=Object.keys(info.estimates).reverse().filter(v=>!info.versions[v]&&!info.damaged.includes(v));
  const auto=options.length?`<label id="planExtra">为 Auto 预备轻量版
        ${opt("autoCopy","",[["","暂不生成"],...options.map(v=>[v,`${bitsLabel(m,v)} · ${mb(info.estimates[v])}`])])}</label>`:"";
  const repo=m.repository+(m.kind==="generate"?" + PandacatAI/umt5-xxl-enc-mlx-q8":"");
  const license=m.id===voiceFish?button("fishLicense","查看许可","","flat link"):"";
  const local=m.localOnly?"":button("importModel","本地导入","folder","flat link",attr+' title="仅导入与当前仓库版本一致的文件"');
  modal(`<div class="dialogHeading">${modelTile(m.kind)}<div><small>${m.localOnly?"本地导入":"安装模型"}</small><h3>${esc(m.title)}</h3></div></div>
    <div class="installPlan" ${fixedModel(m)?"hidden":""}><label>推理精度${planPicker(m,true)}</label>${auto}</div>
    <div class="quantSummary" id="installSizes"></div><p id="installDetails"></p>
    <div class="model-source">${esc(repo)} · ${esc(m.license.toUpperCase())} ${license}</div>${repoLinks(m)}
    <div class="row">${local}<div class="spacer"></div>${button("close","取消")}
    ${button(m.localOnly?"chooseBank":"confirmInstall","继续","","primary",attr+' id="beginInstall"')}</div>`);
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
    planned.set(name,e.target.value);
    if($("plan-"+name))$("plan-"+name).value=e.target.value;
    refresh();
  };
  if($("autoCopy"))$("autoCopy").onchange=refresh;
  refresh();
}
const modelActions={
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
  discardDownload:b=>modal(`<h3>清除下载进度？</h3><p>只移除 ${esc(modelBy(b.dataset.id).title)} 未安装的缓存，下次将重新下载。</p>${dialogEnd(button("confirmDiscard","清除","","destructive",'data-id="'+b.dataset.id+'"'))}`),
  confirmDiscard:b=>{$("dialog").close();post("discardDownload",{model:b.dataset.id});},
  confirmInstall:b=>acceptInstall(b,"download"),
  confirmRemove:b=>{$("dialog").close();post("removeModel",{model:b.dataset.id});},
  modelFolder:()=>post("modelFolder")
};
