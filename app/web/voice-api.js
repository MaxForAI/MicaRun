"use strict";
function sharedVoices(){
  return voiceBook.presets.filter(p=>p.shared&&(!apiVoiceFilter||apiVoiceFilter===p.model));
}
function voiceCurl(list=false){
  const base=apiState.base||"http://127.0.0.1:"+(apiPort||"PORT")+"/v1";
  const headers='  -H "Authorization: Bearer $MICARUN_API_KEY"';
  if(list)return [`curl -fsS "${base}/audio/voices${apiVoiceFilter?"?model="+apiVoiceFilter:""}"`,headers].join(" \\\n");
  const params={voice:apiVoice,input:L("欢迎收听今天的节目。"),response_format:apiStream?"pcm":"wav"};
  return [`curl -fsS "${base}/audio/speech"`,headers,"  -H 'Content-Type: application/json'",`  -d '${JSON.stringify(params)}'`,
    apiStream?"  --no-buffer -D - -o speech.pcm":"  -o speech.wav"].join(" \\\n");
}
function apiVoicesPanel(){
  const all=voiceBook.presets.filter(p=>p.shared),list=sharedVoices();
  const filter=opt("apiVoiceFilter",apiVoiceFilter,[["",L("所有模型")],...[...new Set(all.map(p=>p.model))].map(m=>[m,modelName(m)])]);
  const selected=voiceBy(apiVoice);
  const call=selected&&selected.shared&&hasVoice(selected)&&list.includes(selected);
  const choices=opt("apiPreset",apiVoice,[["",L("选择要调用的音色")],...list.map(p=>[p.id,p.name+(hasVoice(p)?"":(" "+L("· 未就绪")))])]);
  const follow=`<label class="precisionCheck"><input id="followPrecision" type="checkbox" ${state.followPrecision?"checked":""}> ${L("跟随桌面精度")}</label>`;
  return `<div class="box controls apiPrecision">${field(L("对话推理精度"),L("默认使用源模型。跟随后只使用已有副本，不自动生成。"),follow)}</div>
    <div class="row sectionTitle apiHeading"><h3>${L("我的音色")}</h3><div class="spacer"></div>
      ${button("apiManageVoices",L("去语音合成"),"tts","flat link")}</div>
    <div class="box controls apiVoicePanel">
      ${field(L("音色列表"),"<code>GET /v1/audio/voices</code>",`<div class="row">${filter}${button("copyVoiceList",L("复制命令"),"copy","flat link")}</div>`)}
      ${all.length?field(L("按 ID 合成"),"<code>POST /v1/audio/speech</code>",choices):
         ("<p class=\"description emptyVoices\">"+L("在「语音合成」中保存音色并勾选「允许本地 API 调用」后，可在这里复制调用命令。")+"</p>")}
      ${call?`<div class="row voiceExample"><code>${apiVoice}</code><div class="spacer"></div>
       ${opt("voiceFormat",apiStream?"pcm":"wav",[["wav",L("完整 WAV")],["pcm",L("流式 PCM")]])}
       ${button("copyVoiceSpeech",L("复制命令"),"copy","flat link")}</div><pre class="command voiceCommand">${esc(voiceCurl())}</pre>`:
       selected&&list.includes(selected)?("<p>"+L("请先安装对应模型或恢复本机声音。")+"</p>"):""}
      </div>`;
}
function bindApiVoices(){
  setDisabled($("followPrecision"),!ready);
  $("followPrecision").onchange=e=>post("settings",{followPrecision:e.target.checked});
  $("apiVoiceFilter").onchange=e=>{apiVoiceFilter=e.target.value;apiVoice="";apiView();};
  if($("apiPreset")){
    if(apiVoice)$("apiPreset").title=$("apiPreset").selectedOptions[0]?.text||"";
    $("apiPreset").onchange=e=>{apiVoice=e.target.value;apiView();};
  }
  if($("voiceFormat"))$("voiceFormat").onchange=e=>{apiStream=e.target.value==="pcm";apiView();};
}
const apiVoiceActions={
  apiManageVoices:()=>go("tts"),
  copyVoiceList:()=>post("copy",{text:voiceCurl(true)}),
  copyVoiceSpeech:()=>{if(voiceBy(apiVoice)?.shared)post("copy",{text:voiceCurl()});}
};
