"use strict";
const libraryFilters={query:"",vendor:"",kind:"",support:""};
const kindTitles={chat:"对话",tts:"语音合成",asr:"语音转写",generate:"视频生成"};
const localProvider={vendor:"本地导入",desc:"仅支持 P14 分片与匹配的分词器。",fmt:"P14 · 2–4 位混合"};
const vendorInfo=id=>providers[id]||localProvider;
const hf="https://huggingface.co/";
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
  const bits=selectedMode(m);
  return packInfo(id).reservations?.[bits]||m.estimateMiB*1048576||0;
}
function matchModel(id,provider,title,kind,support){
  const f=libraryFilters;
  if(f.vendor&&f.vendor!==provider.vendor||f.kind&&kind!==f.kind||f.support&&support!==f.support)return false;
  const words=[title,provider.vendor,id,modelBy(id)?.repository,provider.repo,provider.source,provider.fmt,kind,kindTitles[kind]].join(" ").toLowerCase();
  return f.query.toLowerCase().trim().split(/\s+/).every(term=>words.includes(term));
}
function modelTitle(m){
  return button("provider",esc(m.title),"","providerName",`data-id="${m.id}" title="查看模型详情与来源"`);
}
function catalogBar(){
  const f=libraryFilters;
  const vendors=[...new Set(Object.values(providers).map(o=>o.vendor))].sort((a,b)=>a.localeCompare(b,"zh"));
  return `<div class="catalogToolbar">
    <label class="searchModels">${icon("search",15)}<input type="search" id="modelQuery" maxlength="80" placeholder="搜索模型或厂商" aria-label="搜索模型或厂商" value="${esc(f.query)}"></label>
    ${opt("vendor",f.vendor,[["","所有厂商"],...vendors.map(v=>[v,v]),["Apple","Apple"],["本地导入","本地导入"]])}
    ${opt("kind",f.kind,[["","所有用途"],...Object.entries(kindTitles)])}
    ${opt("support",f.support,[["","全部状态"],["ready","本机可用"],["install","应用内安装"],["link","仅查看来源"],["import","本地导入"]])}
    ${button("scenes","场景","models","control")}
  </div>`;
}
function bindCatalog(){
  const input=$("modelQuery");
  $("vendor").setAttribute("aria-label","模型厂商");
  $("kind").setAttribute("aria-label","模型用途");
  $("support").setAttribute("aria-label","支持状态");
  const refresh=()=>{renderLibraryResults();$("page").querySelector(".scroll").scrollTop=0;};
  function search(e){
    if(e.isComposing||composing===input||input.value===libraryFilters.query)return;
    libraryFilters.query=input.value;refresh();
  }
  input.oninput=search;
  input.addEventListener("compositionend",search);
  for(const name of ["vendor","kind","support"])$(name).onchange=e=>{libraryFilters[name]=e.target.value;refresh();};
}
function libraryContent(){
  const installed=[],groups=new Map();
  const add=(vendor,html)=>{
    if(!groups.has(vendor))groups.set(vendor,[]);
    groups.get(vendor).push(html);
  };
  for(const m of models){
    const p=vendorInfo(m.id),have=usable(m.id);
    if(!matchModel(m.id,p,m.title,m.kind,have?"ready":m.localOnly?"import":"install"))continue;
    if(have)installed.push(installedRow(m));
    else add(p.vendor,modelRow(m));
  }
  if(matchModel(voiceMac,{vendor:"Apple"},"macOS 系统语音","tts","ready"))installed.push(installedRow(null));
  for(const [id,p] of Object.entries(providers)){
    if(!p.link||!matchModel(id,p,p.title,p.kind,"link"))continue;
    add(p.vendor,`<div class="modelUnit downloadRow"><div class="modelName">${modelTile(p.kind)}<div>
      <div class="nameLine"><strong>${modelTitle({id,...p})}</strong></div>
      <small>${kindTitles[p.kind]} · ${esc(p.fmt)} · 仅查看来源</small></div></div>
      ${button("provider","查看来源","right","useModel",`data-id="${id}"`)}</div>`);
  }
  const first=vendorInfo(profile.recommended).vendor;
  const keys=[...groups.keys()].sort((a,b)=>Number(b===first)-Number(a===first)||a.localeCompare(b,"zh"));
  const noResults=!groups.size&&!installed.length;
  return `${installed.length?`<div class="libraryHead"><h2>本机可用</h2><span>推理精度</span><div></div></div>
    <div class="box modelList">${installed.join("")}</div>
    <p class="libraryHint">Auto 按可用内存选择精度。新设置从下次任务生效。</p>`:""}
    ${noResults?`<div class="none">没有匹配的模型。${button("resetFilters","清除筛选","","flat link")}</div>`:""}
    ${groups.size?`<div class="libraryGroup"><h2>按厂商浏览</h2>${hardwareSummary()}</div>`:""}
    ${keys.map(v=>`<section class="vendorGroup"><h3>${esc(v)}</h3><div class="box modelList">${groups.get(v).join("")}</div></section>`).join("")}`;
}
function repoButton(url,title){
  if(!url?.startsWith(hf))return "";
  return button("modelLink",esc(title),"","flat link",`data-ref="${esc(url.slice(hf.length))}" aria-label="在浏览器打开${esc(title)}"`);
}
function repoLinks(m,p=vendorInfo(m.id)){
  if(m.localOnly)return "";
  const target=p.link||hf+m.repository+(m.kind==="asr"&&m.assets?.length===1?
    "/blob/"+m.revision+"/"+m.assets[0].name:"/tree/"+m.revision);
  return `<div class="repoLinks">${repoButton(p.source,"原作者主页")}${repoButton(target,"固定版本文件 ↗")}</div>`;
}
function providerDialog(id){
  const p=vendorInfo(id),m=modelBy(id),have=usable(id),direct=m&&!have&&!m.localOnly&&!m.bundled;
  const title=m?.title||p.title,repo=m?.repository||p.repo,revision=m?.revision||p.rev;
  const bytes=direct?remaining(m):0;
  const status=have?"本机可用":m?.localOnly?"本地导入":m?.bundled?"内置文件缺失":m?"应用内安装":"仅提供来源链接";
  const action=have?button("useProvider","使用","","primary",`data-id="${id}"`):
    !m||m.bundled?"":button("startProvider",m.localOnly?"导入…":"安装…","","primary",`data-id="${id}" ${state.paused||storeState.transfer?"disabled":""}`);
  const assets=m?.assets||[];
  const files=assets.length?`<details class="assetList"><summary>所需文件 · ${assets.length} 项</summary>
    ${assets.map(f=>`<div>${repoButton(hf+f.repo+"/blob/"+f.rev+"/"+f.name,f.name)} <small>${mb(f.bytes)}</small></div>`).join("")}</details>`:"";
  modal(`<div class="dialogHeading">${modelTile(m?.kind||p.kind)}<div><small>${p.vendor} · ${status}</small><h3>${esc(title)}</h3></div></div>
    <p>${esc(p.desc)}${!m?" 此版本尚未接入，不能在 MicaRun 内运行。":""}</p>
    <div class="modelFacts">
      <div>文件来源<span>${esc(repo)}</span></div>
      <div>格式<span>${esc(p.fmt)}</span></div>
      <div>许可<span>${esc(p.license||m?.license)}</span></div>
      ${revision?`<div>固定版本<code>${esc(revision)}</code></div>`:""}
      <div>${m?"所需文件":"仓库体积约"}<span>${mb(m?.bytes||p.size)}</span></div>
      ${m&&!m.localOnly?`<div>还需下载约<span>${mb(bytes)}</span></div>`:""}
      ${estimateFor(id)?`<div>调度预留约<span>${mb(estimateFor(id))}</span></div>`:""}
    </div>${files}${repoLinks(m||{id},p)}
    ${dialogEnd(action,"关闭")}`);
}
const modelScenes={
  talk:{title:"离线语音对话",target:"chat",description:"按住说话，松开发送，回答按句朗读。",routes:{asr:"whisper-base",chat:"gemma3-270m-dwq",tts:"macos-speech"}},
  radio:{title:"中文旁白",target:"tts",description:"用 Kokoro 对比普通话音色，朗读自己的文稿。",routes:{tts:"kokoro-82m"}},
  notes:{title:"会议整理",target:"asr",description:"先转写，再将选中段落带到对话中整理。",routes:{asr:"whisper-small",chat:"qwen3-4b-instruct"}},
  code:{title:"代码助手",target:"chat",description:"用指令模型解释和修改代码。",routes:{chat:"qwen3-4b-instruct"}},
  film:{title:"短片创作",target:"generate",description:"生成本地短片，可在语音合成中另配旁白。",routes:{generate:"fastmetal-1-3b-qad",tts:"macos-speech"}}
};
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
function sceneDialog(){
  const s=modelScenes[sceneID], rows=Object.entries(scenePicks);
  const required=[...new Set(Object.values(scenePicks))];
  const missing=required.filter(id=>!usable(id)),total=missing.reduce((n,id)=>n+remaining(modelBy(id)),0);
  const estimated=required.reduce((n,id)=>n+estimateFor(id),0);
  const unavailable=estimated>state.cap;
  const choices=rows.map(([k,id])=>{
    const items=[...systemModels,...models].filter(m=>m.kind===kindOf(k)&&(!m.localOnly||usable(m.id)));
    return `<div class="sceneChoice"><span>${slotNames[k]}</span>
      ${opt("scene-"+k,id,items.map(m=>[m.id,modelName(m.id)+(usable(m.id)?"":" · "+mb(remaining(m)))]))}
      ${usable(id)?icon("check",15):button("sceneDownload","安装…","","flat link",`data-id="${id}" ${storeState.transfer||state.paused?"disabled":""}`)}</div>`;
  });
  const busy=recording||requesting||rows.some(([k])=>k==="tts"&&running(speech.task)||k==="asr"&&running(recognition.task)||k==="generate"&&running(motion.task));
  modal(`<h3>按场景配置</h3>
    ${opt("scene",sceneID,Object.entries(modelScenes).map(([key,v])=>[key,v.title]))}
    <p>${s.description} 使用后只更新所列桌面模型，保留精度和 API 选择。</p>
    ${choices.join("")}
    <p>${missing.length?"还需下载约 "+mb(total):"已齐备 · 可离线运行"} · 合计预留约 ${mb(estimated)}，预算 ${mb(state.cap)}。${unavailable?"可能分阶段运行或需要更换小模型。":""}${busy?"请先结束当前任务。":""}</p>
    ${dialogEnd(button("applyScene","使用此配置","","primary",missing.length||busy||!ready?"disabled":""))}`);
  $("scene").onchange=e=>showScene(e.target.value);
  for(const [k] of rows)$("scene-"+k).onchange=e=>{scenePicks[k]=e.target.value;sceneDialog();};
}
const directoryActions={
  scenes:()=>showScene(sceneID),
  provider:b=>providerDialog(b.dataset.id),
  modelLink:b=>post("openModelLink",{ref:b.dataset.ref}),
  startProvider:b=>modelDialog(b.dataset.id,false),
  sceneDownload:b=>modelDialog(b.dataset.id,false),
  useProvider:b=>{$("dialog").close();const m=modelBy(b.dataset.id);selectModel(m.kind,m.id);},
  resetFilters:()=>{
    for(const k of Object.keys(libraryFilters)){
      libraryFilters[k]="";
      $(k==="query"?"modelQuery":k).value="";
    }
    renderLibraryResults();
  },
  applyScene:()=>{
    if(Object.values(scenePicks).some(id=>!usable(id)))return sceneDialog();
    if(scenePicks.tts&&current("tts")!==scenePicks.tts){stopReading();clearVoice();}
    Object.assign(localChoices,scenePicks);
    post("settings",{routes:scenePicks});
    $("dialog").close();
    if(scenePicks.chat){if(activeChat())newChat();chat.selected=scenePicks.chat;}
    go(modelScenes[sceneID].target);toast("场景已应用 · "+modelScenes[sceneID].title);
  }
};
