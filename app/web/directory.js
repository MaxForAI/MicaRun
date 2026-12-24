"use strict";
const libraryFilters={query:"",vendor:"",kind:"",support:"",scale:"",fits:false};
let kindTitles;
localized(()=>{kindTitles={chat:L("对话"),tts:L("语音合成"),asr:L("语音转写"),generate:L("视频生成")};});
let localProvider;
localized(()=>{localProvider={vendor:L("本地导入"),desc:L("仅支持 P14 分片与匹配的分词器。"),fmt:L("P14 · 2–4 位混合")};});
const hf="https://huggingface.co/";
function vendorInfo(id){
  if(providers[id])return providers[id];
  const m=modelBy(id);
  if(m?.system)return {vendor:"Apple",desc:L("本机系统模型 · 仅实时对话"),fmt:"Foundation Models"};
  if(m?.format==="GGUF")return {vendor:L("本地导入"),desc:L("使用内置 llama.cpp 读取 GGUF，保留文件原有精度。"),
    fmt:"GGUF · "+m.quantization};
  if(m?.publisher){
    const verified=m.generated?L("已在本机用中英文提示实测生成。"):L("已核对权重结构和对话模板，尚未实测生成。");
    return {vendor:m.publisher==="Qwen"?L("阿里通义"):m.publisher,source:hf+m.upstream,
      fmt:"MLX · "+bitsLabel(m,m.bits),license:m.license,
      desc:verified+" "+L("需在对话或本地 API 中手动指定，自动模式不会启动这个版本。")};
  }
  if(m?.imported)return {vendor:L("本地导入"),desc:L("由你从本机导入。首次使用 Auto 时检查可调整的层。"),fmt:"MLX · "+m.bits+" bit"};
  return localProvider;
}
function modelPurpose(m){
  if(m.specialty==="code")return L("代码");
  if(m.specialty==="reasoning")return L("推理");
  return L("对话");
}
function bySize(a,b){
  return (a.sizeB||Infinity)-(b.sizeB||Infinity)||a.title.localeCompare(b.title,languageTag())||(Number(a.bits)||0)-(Number(b.bits)||0)||a.id.localeCompare(b.id);
}
// Downloads use decimal GB. Match the machine's binary units for model memory.
const memorySize=bytes=>Number.isFinite(bytes)?(bytes/1073741824).toFixed(2).replace(/\.00$/,"")+" GiB":"—";
function chatBudget(){
  return Math.max(0,state.cap-(state.asrReserve||0));
}
function overBudget(m,bytes=estimateFor(m.id)){
  return !!state.cap&&m.kind==="chat"&&bytes>chatBudget();
}
function memoryHint(m){
  if(m?.kind!=="chat")return "";
  const amount=estimateFor(m.id), over=overBudget(m,amount);
  const fit=!usable(m.id)&&state.memoryPlans?.[m.id]?` · <span data-fit="${m.id}">${memoryNote(m)}</span>`:"";
  return `<span class="memoryHint${over?" overBudget":""}" data-memory="${m.id}" title="${L("用于任务调度的估算值，实际占用请查看运行状态")}"> · ${L("预留")} ${memorySize(amount)}${over?" · "+L("超出预算"):fit}</span>`;
}
function remaining(m){
  if(usable(m.id)||m.localOnly)return 0;
  const active=storeState.transfer;
  const downloaded=active?.name===m.id?active.bytes:storeState.partial[m.id];
  const shared=m.kind==="generate"?models.filter(x=>x.kind==="generate"&&usable(x.id)).flatMap(x=>x.assets||[]):[];
  const reused=(m.assets||[]).filter(f=>shared.some(g=>g.digest===f.digest&&g.name===f.name)).reduce((s,f)=>s+f.bytes,0);
  return Math.max(0,m.bytes-Math.max(reused,downloaded||0));
}
function estimateFor(id){
  if(id===voiceMac)return 192*1048576;
  const m=modelBy(id);
  if(!m)return 0;
  const bits=usable(id)?selectedMode(m):planned.get(id)||selectedMode(m);
  const info=packInfo(id), charges=info.reservations||{};
  const original=bits==="auto"||Number(bits)===m.bits||m.sourceOnly;
  const source=(original&&state.memoryPlans?.[id]?.bytes)||charges[bits]||m.estimateMiB*1048576||0;
  if(m.kind==="chat"&&usable(id)&&bits==="auto"&&source>chatBudget()){
    // Auto can use an existing calibrated copy. Exclude manual-only copies
    // and conversions the user has not made yet.
    const ready=Object.keys(info.versions).filter(key=>!info.manualCopies?.includes(key)&&charges[key]<=chatBudget());
    if(ready.length)return Math.max(...ready.map(key=>charges[key]));
  }
  return source;
}
// Filter values survive locale changes. Only their captions are localized.
const vendorKey=name=>name===L("阿里通义")?"qwen":name===L("本地导入")?"local":name;
// Inclusive upper bounds. Captions come from the actual parameter sizes in this catalog.
const scaleLimits=[1,4,10,20,40,Infinity];
const scaleOf=m=>m?.sizeB?String(scaleLimits.findIndex(n=>m.sizeB<=n)):"";
function scaleBar(){
  const choices=[["",L("全部规模")]];
  scaleLimits.forEach((_,i)=>{
    const sizes=models.filter(m=>scaleOf(m)===String(i)).map(m=>m.sizeB);
    if(!sizes.length)return;
    const low=Math.min(...sizes),high=Math.max(...sizes);
    choices.push([String(i),i===0?"≤1B":i===scaleLimits.length-1?">40B":low===high?high+"B":low+"–"+high+"B"]);
  });
  return `<div class="catalogSizes" id="catalogSizes">
    <div role="group" aria-label="${L("对话模型参数量")}">${choices.map(([key,title])=>
      `<button type="button" data-scale="${key}" aria-pressed="${libraryFilters.scale===key}">${esc(title)}</button>`).join("")}</div>
    <label><input type="checkbox" id="fits" ${libraryFilters.fits?"checked":""}>${L("仅预算内")}</label>
  </div>`;
}
function matchModel(id,provider,title,kind,support){
  const f=libraryFilters;
  if(f.vendor&&f.vendor!==vendorKey(provider.vendor)||f.kind&&kind!==f.kind||f.support&&support!==f.support)return false;
  const m=modelBy(id);
  if(f.scale&&scaleOf(m)!==f.scale||f.fits&&(!m||kind!=="chat"||overBudget(m)))return false;
  const words=[title,provider.vendor,id,m?.repository,m?.architecture,m?.publisher,m?.license,
    m?.sizeB?m.sizeB+"B":"",m?.moe?"MoE":"",m?.specialty,kind==="chat"&&m?modelPurpose(m):"",
    provider.repo,provider.source,provider.fmt,kind,kindTitles[kind]].join(" ").toLowerCase();
  return f.query.toLowerCase().trim().split(/\s+/).every(term=>words.includes(term));
}
function modelTitle(m){
  return button("provider",esc(m.title),"","providerName",`data-id="${m.id}" title="${L("查看模型详情与来源")}"`);
}
function catalogBar(){
  const f=libraryFilters;
  const vendors=[...new Set([...Object.values(providers).map(o=>o.vendor),...models.filter(m=>m.publisher).map(m=>vendorInfo(m.id).vendor)])].sort((a,b)=>a.localeCompare(b,languageTag()));
  return `<div class="catalogToolbar">
    <label class="searchModels">${icon("search",15)}<input type="search" id="modelQuery" maxlength="80" placeholder="${L("搜索模型或厂商")}" aria-label="${L("搜索模型或厂商")}" value="${esc(f.query)}"></label>
    ${opt("vendor",f.vendor,[["",L("所有厂商")],...vendors.map(v=>[vendorKey(v),v]),["Apple","Apple"],["local",L("本地导入")]])}
    ${opt("kind",f.kind,[["",L("所有用途")],...Object.entries(kindTitles)])}
    ${opt("support",f.support,[["",L("全部状态")],["ready",L("本机可用")],["install",L("应用内安装")],["link",L("仅查看来源")],["import",L("本地导入")]])}
    ${button("scenes",L("场景"),"models","control")}
  </div>${scaleBar()}`;
}
function bindCatalog(){
  const input=$("modelQuery");
  $("vendor").setAttribute("aria-label",L("模型厂商"));
  $("kind").setAttribute("aria-label",L("模型用途"));
  $("support").setAttribute("aria-label",L("支持状态"));
  const refresh=()=>{renderLibraryResults();$("page").querySelector(".scroll").scrollTop=0;};
  function search(e){
    if(e.isComposing||composing===input||input.value===libraryFilters.query)return;
    libraryFilters.query=input.value;refresh();
  }
  input.oninput=search;
  input.addEventListener("compositionend",search);
  $("fits").onchange=e=>{libraryFilters.fits=e.target.checked;refresh();};
  $("catalogSizes").querySelectorAll("[data-scale]").forEach(b=>b.onclick=()=>{
    libraryFilters.scale=b.dataset.scale;
    refresh();
  });
  for(const name of ["vendor","kind","support"])$(name).onchange=e=>{
    libraryFilters[name]=e.target.value;
    if(name==="kind"&&e.target.value&&e.target.value!=="chat"){
      libraryFilters.scale="";libraryFilters.fits=false;
    }
    refresh();
  };
}
function libraryContent(){
  const installed=[],groups=new Map();
  const add=(vendor,html)=>{
    if(!groups.has(vendor))groups.set(vendor,[]);
    groups.get(vendor).push(html);
  };
  for(const m of (ready||lastError?[...models]:[]).sort(bySize)){
    const p=vendorInfo(m.id),have=usable(m.id);
    if(!matchModel(m.id,p,m.title,m.kind,have?"ready":m.localOnly?"import":"install"))continue;
    if(have)installed.push(installedRow(m));
    else add(p.vendor,modelRow(m));
  }
  if(systemModel(voiceMac)&&matchModel(voiceMac,{vendor:"Apple"},L("macOS 系统语音"),"tts","ready"))installed.push(installedRow(null));
  for(const [id,p] of Object.entries(providers)){
    if(!p.link||!matchModel(id,p,p.title,p.kind,"link"))continue;
    add(p.vendor,`<div class="modelUnit downloadRow"><div class="modelName">${modelTile(p.kind)}<div>
      <div class="nameLine"><strong>${modelTitle({id,...p})}</strong></div>
      <small>${kindTitles[p.kind]} · ${esc(p.fmt)} ${L("· 仅查看来源")}</small></div></div>
      ${button("provider",L("查看来源"),"right","useModel",`data-id="${id}"`)}</div>`);
  }
  const first=vendorInfo(profile.recommended).vendor;
  const keys=[...groups.keys()].sort((a,b)=>Number(b===first)-Number(a===first)||a.localeCompare(b,languageTag()));
  const noResults=!groups.size&&!installed.length;
  const count=[...groups.values()].reduce((n,items)=>n+items.length,0);
  const badge=state.cap&&(!libraryFilters.kind||libraryFilters.kind==="chat")?
    `<span class="catalogBudget">${L("对话预算")} ${memorySize(chatBudget())}</span>`:"";
  return `${installed.length?`<div class="libraryHead"><h2>${L("本机可用")}</h2><span>${L("推理精度")}</span><div></div></div>
    <div class="box modelList">${installed.join("")}</div>
    <p class="libraryHint">${L("Auto 按可用内存选择精度。新设置从下次任务生效。")}</p>`:""}
    ${noResults?`<div class="none">${L("没有匹配的模型。")} ${button("resetFilters",L("清除筛选"),"","flat link")}</div>`:""}
    ${groups.size?`<div class="libraryGroup"><h2>${L("按厂商浏览")} <span class="modelCount">${count}</span></h2>${badge}${hardwareSummary()}</div>`:""}
    ${keys.map(v=>`<section class="vendorGroup"><h3>${esc(v)}</h3><div class="box modelList">${groups.get(v).join("")}</div></section>`).join("")}`;
}
function repoButton(url,title){
  if(!url?.startsWith(hf))return "";
  return button("modelLink",esc(title),"","flat link",`data-ref="${esc(url.slice(hf.length))}" aria-label="${L("在浏览器打开")}${esc(title)}"`);
}
function repoLinks(m,p=vendorInfo(m.id)){
  if(m.localOnly||m.imported||m.system)return "";
  const target=p.link||hf+m.repository+(m.kind==="asr"&&m.assets?.length===1?
    "/blob/"+m.revision+"/"+m.assets[0].name:"/tree/"+m.revision);
  return `<div class="repoLinks">${repoButton(p.source,L("原作者主页"))}${repoButton(target,L("固定版本文件 ↗"))}</div>`;
}
function providerDialog(id){
  const p=vendorInfo(id),m=modelBy(id),have=usable(id),direct=m&&!have&&!m.localOnly&&!m.bundled;
  const title=m?.title||p.title,repo=m?.repository||p.repo,revision=m?.revision||p.rev;
  const bytes=direct?remaining(m):0;
  const status=have?L("本机可用"):m?.localOnly?L("本地导入"):m?.bundled?L("内置文件缺失"):m?L("应用内安装"):L("仅提供来源链接");
  const action=!ready?"":have?button("useProvider",L("使用"),"","primary",`data-id="${id}"`):
    !m||m.bundled?"":button("startProvider",m.localOnly?L("导入…"):L("安装…"),"","primary",`data-id="${id}" ${state.paused||storeState.transfer?"disabled":""}`);
  const assets=m?.imported?[]:m?.assets||[];
  const files=assets.length?`<details class="assetList"><summary>${L("所需文件 ·")} ${assets.length} ${L("项")}</summary>
    ${assets.map(f=>`<div>${repoButton(hf+f.repo+"/blob/"+f.rev+"/"+f.name,f.name)} <small>${mb(f.bytes)}</small></div>`).join("")}</details>`:"";
  modal(`<div class="dialogHeading">${modelTile(m?.kind||p.kind)}<div><small>${p.vendor} · ${status}</small><h3>${esc(title)}</h3></div></div>
    <p>${esc(p.desc)}${!m?(" "+L("此版本尚未接入，不能在 MicaRun 内运行。")):""}</p>
    <div class="modelFacts">
      ${m?.kind==="chat"?`<div>${L("API 模型 ID")}<code>${esc(m.id)}</code></div>`:""}
      ${m?.architecture?`<div>${L("架构")}<span>${esc(m.architecture)}${m.sizeB?" · "+m.sizeB+"B":""}${m.moe?" · MoE":""}${m.textOnly?" "+L("· 仅文本"):""}</span></div>`:""}
      ${state.memoryPlans?.[id]?memoryFacts(m):m?.context?`<div>${L("应用上下文上限")}<span>${m.context} tokens</span></div>`:""}
      ${m?.system?"":`<div>${L("文件来源")}<span>${esc(repo)}</span></div>`}
      <div>${L("格式")}<span>${esc(p.fmt)}</span></div>
      <div>${L("许可")}<span>${esc(p.license||m?.license)}</span></div>
      ${revision?`<div>${L("固定版本")}<code>${esc(revision)}</code></div>`:""}
      <div>${m?L("所需文件"):L("仓库体积约")}<span>${m?.system?L("系统管理"):mb(m?.bytes||p.size)}</span></div>
      ${m&&!m.localOnly&&!m.system?`<div>${L("还需下载约")}<span>${mb(bytes)}</span></div>`:""}
      ${estimateFor(id)&&!state.memoryPlans?.[id]?`<div>${L("调度预留约")}<span>${memorySize(estimateFor(id))}</span></div>`:""}
    </div>${m&&overBudget(m)?`<p class="overBudget">${L("当前档位超出本机预算，建议选择更小的模型或更低精度。")}</p>`:""}${files}${repoLinks(m||{id},p)}
    ${dialogEnd(action,L("关闭"))}`);
}
let modelScenes;
localized(()=>{modelScenes={
  talk:{title:L("离线语音对话"),target:"chat",description:L("按住说话，松开发送，回答按句朗读。"),routes:{asr:"whisper-base",chat:"gemma3-270m-dwq",tts:"macos-speech"}},
  radio:{title:L("中文旁白"),target:"tts",description:L("用 Kokoro 对比普通话音色，朗读自己的文稿。"),routes:{tts:"kokoro-82m"}},
  notes:{title:L("会议整理"),target:"asr",description:L("先转写，再将选中段落带到对话中整理。"),routes:{asr:"whisper-small",chat:"qwen3-4b-instruct"}},
  code:{title:L("代码助手"),target:"chat",description:L("用指令模型解释和修改代码。"),routes:{chat:"qwen3-4b-instruct"}},
  film:{title:L("短片创作"),target:"generate",description:L("生成本地短片，可在语音合成中另配旁白。"),routes:{generate:"fastmetal-1-3b-qad",tts:"macos-speech"}}
};});
let sceneID="talk",scenePicks={};
function showScene(id){
  sceneID=id;
  const s=modelScenes[id];
  scenePicks={...s.routes};
  for(const k of Object.keys(scenePicks)){
    const existing=k==="chat"?chat.selected:current(k);
    if(id==="talk"&&existing!=="auto"&&usable(existing))scenePicks[k]=existing;
  }
  sceneDialog();
}
function sceneAvailable(){
  return ready&&Number.isFinite(state.cap);
}
function sceneBusy(){
  return !!(recording||requesting||scenePicks.tts&&running(speech.task)||
    scenePicks.asr&&running(recognition.task)||scenePicks.generate&&running(motion.task));
}
// Ignore scheduler ticks and per-byte progress. A real change should update
// the open sheet without resetting a user's choices to the preset defaults.
let sceneSnapshot="";
function sceneState(){
  return sceneAvailable()?JSON.stringify([state.installed,state.cap,!!state.paused,
    !!storeState.transfer,storeState.partial,sceneBusy()]):engineStatus();
}
function refreshOpenScene(){
  if(!$("dialog").open||!$("sceneBody")||sceneState()===sceneSnapshot)return;
  if(menuOpen()){scenePending=true;scheduleRefresh(100);return;}
  if(sceneAvailable()&&!$("sceneBody").querySelector(".sceneChoice"))showScene(sceneID);
  else sceneDialog();
}
function sceneDialog(){
  sceneSnapshot=sceneState();
  const s=modelScenes[sceneID],rows=Object.entries(scenePicks);
  const body=sceneAvailable()?sceneControls(s,rows):
    `<p>${s.description}</p><p>${rows.map(([k])=>names[k]||slotNames[k]).join(" → ")}</p>
     <p role="status">${esc(engineStatus())}</p>
     ${dialogEnd(libraryRetryButton(),L("关闭"))}`;
  // Keep the native scenario picker mounted if the catalog arrives while it is open.
  if($("dialog").open&&$("sceneBody")){
    const focused=document.activeElement, scroll=$("dialog").scrollTop;
    $("sceneBody").innerHTML=body;
    $("scene").value=sceneID;
    if(!focused.isConnected){
      const next=focused.id?$(focused.id):$("sceneBody").querySelector("[data-action='"+focused.dataset.action+"']:enabled");
      (next||$("scene")).focus({preventScroll:true});
    }
    $("dialog").scrollTop=scroll;
  }else{
    modal(`<h3>${L("按场景配置")}</h3>
      ${opt("scene",sceneID,Object.entries(modelScenes).map(([key,v])=>[key,v.title]))}
      <div id="sceneBody">${body}</div>`);
    $("scene").onchange=e=>showScene(e.target.value);
  }
  for(const [k] of rows){
    const menu=$("scene-"+k);
    if(!menu)continue;
    menu.disabled=menu.options.length===1&&!menu.value;
    menu.title=menu.selectedOptions[0]?.text||"";
    menu.onchange=e=>{scenePicks[k]=e.target.value;sceneDialog();};
  }
}
function sceneModel(k,id){
  const m=modelBy(id)||systemModel(id);
  return m?.kind===kindOf(k)&&(!m.localOnly||usable(id))?m:null;
}
function sceneControls(s,rows){
  const required=[...new Set(Object.values(scenePicks))];
  const unknown=rows.some(([k,id])=>!sceneModel(k,id));
  const missing=required.filter(id=>!usable(id)).map(modelBy).filter(Boolean);
  const total=missing.reduce((n,m)=>n+remaining(m),0);
  const estimated=required.reduce((n,id)=>n+estimateFor(id),0);
  const unavailable=estimated>state.cap;
  const choices=rows.map(([k,id])=>{
    const items=[...systemModels,...models].filter(m=>m.kind===kindOf(k)&&(!m.localOnly||usable(m.id)));
    if(kindOf(k)==="chat")items.sort((a,b)=>Number(usable(b.id))-Number(usable(a.id))||bySize(a,b));
    const options=items.map(m=>[m.id,modelName(m.id)+(usable(m.id)?"":" · "+mb(remaining(m)))]);
    const known=sceneModel(k,id);
    if(!known)options.unshift(["",items.length?L("另选模型"):L("暂无可用模型")]);
    return `<div class="sceneChoice"><span>${names[k]||slotNames[k]}</span>
      ${opt("scene-"+k,known?id:"",options)}
      ${!known?"":usable(id)?icon("check",15):button("sceneDownload",L("安装…"),"","flat link",`data-id="${esc(id)}" ${storeState.transfer||state.paused?"disabled":""}`)}</div>`;
  });
  const busy=sceneBusy();
  const summary=unknown?L("此预设中的模型不在目录中。请选择其他模型或切换场景。"):
    `${missing.length?(L("还需下载约")+" ")+mb(total):L("已齐备 · 可离线运行")} ${L("· 合计预留约")} ${memorySize(estimated)}${L("，预算")} ${memorySize(state.cap)}${sentenceEnd()}${[unavailable&&L("可能分阶段运行或需要更换小模型。"),busy&&L("请先结束当前任务。")].filter(Boolean).join(wordSpace())}`;
  return `<p>${s.description} ${L("使用后只更新所列桌面模型，保留精度和 API 选择。")}</p>
    ${choices.join("")}<p>${summary}</p>
    ${dialogEnd(button("applyScene",L("使用此配置"),"","primary",unknown||missing.length||busy?"disabled":""))}`;
}
const directoryActions={
  scenes:()=>showScene(sceneID),
  provider:b=>providerDialog(b.dataset.id),
  modelLink:b=>post("openModelLink",{ref:b.dataset.ref}),
  startProvider:b=>modelDialog(b.dataset.id,false),
  sceneDownload:b=>!sceneAvailable()||state.paused||storeState.transfer||usable(b.dataset.id)?
    sceneDialog():modelDialog(b.dataset.id,false),
  useProvider:b=>{$("dialog").close();const m=modelBy(b.dataset.id);selectModel(m.kind,m.id);},
  resetFilters:()=>{
    for(const k of Object.keys(libraryFilters)){
      libraryFilters[k]=k==="fits"?false:"";
      if(k!=="scale"&&k!=="fits")$(k==="query"?"modelQuery":k).value="";
    }
    renderLibraryResults();
  },
  applyScene:()=>{
    if(!sceneAvailable()||sceneBusy()||Object.entries(scenePicks).some(([k,id])=>!sceneModel(k,id)||!usable(id)))return sceneDialog();
    if(scenePicks.tts&&current("tts")!==scenePicks.tts){stopReading();clearVoice();}
    Object.assign(localChoices,scenePicks);
    post("settings",{routes:scenePicks});
    $("dialog").close();
    if(scenePicks.chat){if(activeChat())newChat();chat.selected=scenePicks.chat;}
    go(modelScenes[sceneID].target);toast((L("场景已应用 ·")+" ")+modelScenes[sceneID].title);
  }
};
