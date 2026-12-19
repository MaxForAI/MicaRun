"use strict";
let apiState={enabled:false}, apiPort="11439", apiTab="chat", apiStream=false, apiLite=false;
const endpoints={
  chat:["对话","chat/completions"],tts:["语音合成","audio/speech"],asr:["语音转写","audio/transcriptions"],
  video:["视频分析","videos/analysis"],generate:["视频生成","videos/generations"]
};
function receiveAPI(e){
  if(sameData(apiState,e))return;
  apiState=e;
  if(route==="api")refreshPage();
}
function apiExample(){
  const model=current(apiTab,true),path=endpoints[apiTab][1];
  const base=apiState.base||"http://127.0.0.1:"+(apiPort||"PORT")+"/v1";
  const args=[`curl -fsS "${base}/${path}"`,'  -H "Authorization: Bearer $MICARUN_API_KEY"'];
  const json=data=>args.push("  -H 'Content-Type: application/json'",`  -d '${JSON.stringify({model,...data})}'`);
  if(apiTab==="chat")json({messages:[{role:"user",content:"你好"}]});
  if(apiTab==="tts"){
    json({input:"你好，欢迎使用本地语音。",...(model===voiceQwen?{voice:"vivian"}:model===voiceKokoro?{voice:"zf_xiaobei"}:model===voiceMac?{voice:"auto"}:{instructions:"自然、轻松的语气",...(apiLite?{lightweight:true}:{})}),response_format:apiStream?"pcm":"wav"});
    args.push(apiStream?"  --no-buffer -D - -o speech.pcm":"  -o speech.wav");
  }
  if(apiTab==="asr")args.push("  -F model="+model,"  -F file=@speech.wav");
  if(apiTab==="video")args.push("  -F model="+model,"  -F audio_model="+current("videoAsr",true),"  -F file=@clip.mp4");
  if(apiTab==="generate"){
    json({prompt:"A paper boat on a quiet lake at sunset.",profile:"quick",seed:42});
    args.push("  -o clip.mp4");
  }
  return args.join(" \\\n");
}
function examplePanel(){
  const selected=current(apiTab,true), extra=apiTab==="video"?current("videoAsr",true):"";
  const valid=usable(selected)&&(!extra||usable(extra));
  const pick=opt("exampleKind",apiTab,Object.entries(endpoints).map(([k,v])=>[k,v[0]]));
  const format=apiTab==="tts"?opt("speechFormat",apiStream?"pcm":"wav",[["wav","完整 WAV"],["pcm","流式 PCM"]]):"";
  const lite=apiTab==="tts"&&[voiceFish,voiceVox].includes(selected)?`<label class="liveChoice"><input id="apiLite" type="checkbox" ${apiLite?"checked":""}>轻量推理</label>`:"";
  const copyId=(model)=>button("copyModel","复制 ID","copy","flat",`data-model="${esc(model)}"`);
  const ids=`<div class="row apiExampleRow"><code>${esc(selected)}</code>${copyId(selected)}
      ${extra?`<code>${esc(extra)}</code>${copyId(extra)}`:""}</div>`;
  return `<div class="row sectionTitle apiHeading"><label><strong>调用示例</strong>${pick}${format}</label>${lite}
     ${valid?button("copyExample","复制命令","copy","flat",apiState.enabled?"":"disabled"):""}</div>${ids}`+
     (valid?`<pre class="command">${esc(apiExample())}</pre>
        <p class="description apiHint">${apiState.enabled?"将访问密钥设置为环境变量 MICARUN_API_KEY。命令中不含实际密钥。":"开启接口后可复制命令。"}
        ${apiTab==="tts"&&apiStream?"流式 PCM 为单声道 16 位小端音频，采样率见 X-MicaRun-Sample-Rate。"+(selected===voiceMac?"系统声音需先完成合成。":""):""}
        ${apiTab==="video"||apiTab==="asr"?"请替换示例中的文件名，含表单最大 25 MiB。":""}</p>`:
      `<div class="box controls">${field("模型未安装","请先在模型库中下载，或选择已安装的版本。",button("openModels","模型库","models"))}</div>`);
}
function apiView(){
  const on=apiState.enabled;
  const scroll=$("page").querySelector(".scroll")?.scrollTop||0;
  const intro=detailBar("让其他应用调用本机模型","所有请求与桌面任务共用队列和内存预算。");
  const control=field('<span class="dot '+(on?"":"idle")+'"></span> '+(on?"已开启":"未开启"),
    on?"仅监听本机。关闭时取消接口任务，桌面任务继续。":"开启后生成临时密钥，退出应用后失效。",
    button(on?"apiOff":"apiOn",on?"关闭接口":"开启接口",on?"stop":"play",on?"control":"primary",ready?"":"disabled"));
  const endpoint=on?field("服务地址",'<code>'+esc(apiState.base)+'</code>',button("copyBase","复制地址","copy"))+
    field("访问密钥","Bearer · ••••••••"+esc(apiState.hint),
      '<div class="row model-actions">'+button("newKey","更换","refresh","flat")+button("copyKey","复制密钥","copy")+'</div>'):
    field("监听端口","仅 127.0.0.1，留空时自动分配可用端口。",
      '<input id="port" aria-label="端口" type="text" inputmode="numeric" maxlength="5" placeholder="自动" value="'+esc(apiPort)+'">');
  const installing=modelBy(storeState.transfer?.name);
  const progress=installing?'<div class="box controls apiTransfer">'+modelRow(installing)+'</div>':"";
  const fields=Object.entries(endpoints).map(([slot,[name,path]])=>{
    const model=current(slot,true);
    const unavailable=usable(model)?"":' <span class="muted">· 未安装</span>';
    return field(name+unavailable,`<code>POST /v1/${path}</code>`,modelMenu(slot,{api:true}))+
      (slot==="video"?field("视频字幕"+(usable(current("videoAsr",true))?"":' <span class="muted">· 未安装</span>'),'<code>audio_model</code>',modelMenu("videoAsr",{api:true})):"");
  }).join("");
  panel(intro+'<div class="box controls">'+control+endpoint+'</div>'+
    '<div class="row sectionTitle apiHeading"><h3>API 默认模型</h3>'+button("openModels","管理模型","models","flat")+'</div>'+
    '<p class="description apiHint">请求中指定的 <code>model</code> 优先，省略时使用下方选择。这里的设置独立于桌面。</p>'+
    progress+'<div class="box controls apiEndpoints">'+fields+'</div>'+apiVoicesPanel()+examplePanel()+
    '<p class="description apiHint">使用 <code>GET /v1/models</code> 查看已就绪模型，<code>GET /v1/openapi.json</code> 查看接口定义。均需密钥。</p>'+
    (on?button("copySchema","复制 OpenAPI 地址","copy","flat link"):""));
  bindApiVoices();
  refreshProgress();
  $("page").querySelector(".scroll").scrollTop=scroll;
  if($("port"))$("port").oninput=e=>{apiPort=e.target.value.trim();if(document.querySelector(".command:not(.voiceCommand)"))document.querySelector(".command:not(.voiceCommand)").textContent=apiExample();if(document.querySelector(".voiceCommand"))document.querySelector(".voiceCommand").textContent=voiceCurl();};
  if($("apiLite"))$("apiLite").onchange=e=>{apiLite=e.target.checked;apiView();};
  if($("speechFormat"))$("speechFormat").onchange=e=>{apiStream=e.target.value==="pcm";apiView();};
  $("exampleKind").onchange=e=>{apiTab=e.target.value;apiView();};
  document.querySelectorAll("select[data-slot]").forEach(select=>{
    select.onchange=()=>{
      const slot=select.dataset.slot,id=select.value;
      if(!usable(id)){
        select.value=current(slot,true);
        if(modelBy(id)?.bundled)return toast("内置文件缺失，请重新安装应用");
        if(storeState.transfer||state.paused)return toast("请先等待下载完成或恢复接单");
        if(storeState.items[id]==="external")return toast("模型目录中有其他文件，请先在模型库中检查");
        return modelDialog(id,false,slot);
      }
      remember(slot,id,true);
      apiTab=slot==="videoAsr"?"video":slot;
      apiView();
      $(select.id)?.focus({preventScroll:true});
    };
  });
}
function confirmAPI(rotate){
  const title=rotate?"更换访问密钥？":"关闭本地 API？";
  const note=rotate?"旧密钥将无法发起新请求，已在运行的任务可以完成。请为其他应用更新密钥。":
    "正在运行和排队的接口请求都会取消。再次开启会生成新密钥。";
  $("dialog").innerHTML='<h3>'+title+'</h3><p>'+note+'</p><div class="row"><div class="spacer"></div>'+
    button("close","取消")+button(rotate?"rotate":"disable",rotate?"更换密钥":"关闭接口","","primary")+'</div>';
  $("dialog").showModal();
}
const apiActions={
  apiOn:()=>{
    if(apiPort&&(!/^[0-9]+$/.test(apiPort)||Number(apiPort)<1024||Number(apiPort)>65535))
      return toast("请输入 1024 至 65535 的端口，或留空自动选择。");
    post("api",{enabled:true,port:Number(apiPort)});
  },
  apiOff:()=>confirmAPI(false), newKey:()=>confirmAPI(true),
  disable:()=>{$("dialog").close();post("api",{enabled:false});},
  rotate:()=>{$("dialog").close();post("rotateKey");},
  copyModel:b=>post("copy",{text:b.dataset.model}),
  copyExample:()=>post("copy",{text:apiExample()}),
  copySchema:()=>post("copy",{text:apiState.base+"/openapi.json"}),
  copyBase:()=>post("copy",{text:apiState.base}), copyKey:()=>post("copyKey")
};
