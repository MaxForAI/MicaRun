"use strict";
let apiState={enabled:false}, apiPort="11439";
function receiveAPI(e){
  apiState=e;
  if(route==="api")apiView();
}
function apiExample(){
  return "curl -s "+apiState.base+"/chat/completions \\\n"+
    '  -H "Authorization: Bearer $MICARUN_API_KEY" \\\n'+
    "  -H 'Content-Type: application/json' \\\n"+
    "  -d '{\"model\":\"auto\",\"messages\":[{\"role\":\"user\",\"content\":\"你好\"}]}'";
}
function apiView(){
  const on=apiState.enabled;
  const scroll=$("page").querySelector(".scroll")?.scrollTop||0;
  const intro=detailBar("本地 API","让这台 Mac 上的其他应用使用相同的模型、任务队列和内存预算。");
  const control=field('<span class="dot '+(on?"":"idle")+'"></span> '+(on?"已开启":"未开启"),
    on?"仅监听本机。关闭时取消接口任务，桌面任务继续。":"默认关闭。开启后生成临时密钥，退出应用后失效。",
    button(on?"apiOff":"apiOn",on?"关闭接口":"开启接口",on?"stop":"play",on?"control":"primary",ready?"":"disabled"));
  const endpoint=on?field("服务地址",'<code>'+esc(apiState.base)+'</code>',button("copyBase","复制地址","copy"))+
    field("访问密钥","Bearer · ••••••••"+esc(apiState.hint),
      '<div class="row model-actions">'+button("newKey","更换","refresh","flat")+button("copyKey","复制密钥","copy")+'</div>'):
    field("监听端口","仅 127.0.0.1，留空时自动分配可用端口。",
      '<input id="port" aria-label="端口" type="text" inputmode="numeric" maxlength="5" placeholder="自动" value="'+esc(apiPort)+'">');
  const modelsDesc=state.installed.filter(id=>modelBy(id)?.kind==="chat");
  const requests=[["对话与流式生成","chat/completions",["auto",...modelsDesc].join("、")],
                  ["上传音频转写","audio/transcriptions","whisper-base"],["语音合成","audio/speech","macos-speech"]];
  const paths=requests.map(([name,path,ids])=>field(name,'<code>POST /v1/'+path+'</code>',
    '<small class="api-models">'+esc(ids)+'</small>')).join("");
  const example=on?'<div class="row sectionTitle"><strong>调用示例</strong><div class="spacer"></div>'+
    button("copyExample","复制命令","copy","flat")+'</div><pre class="command">'+esc(apiExample())+
    '</pre><p class="description">先将访问密钥设置为环境变量 MICARUN_API_KEY。复制的命令不包含实际密钥。</p>':"";
  panel(intro+'<div class="box controls">'+control+endpoint+'</div>'+
    '<h3 class="sectionTitle">可用接口与模型 ID</h3><div class="box controls">'+paths+
    '</div><p class="description">兼容部分 OpenAI 请求格式。GET /v1/models 列出当前模型。所有请求均需密钥，暂停后无法提交推理任务。</p>'+example);
  $("page").querySelector(".scroll").scrollTop=scroll;
  if($("port"))$("port").oninput=e=>apiPort=e.target.value.trim();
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
  copyExample:()=>post("copy",{text:apiExample()}),
  copyBase:()=>post("copy",{text:apiState.base}), copyKey:()=>post("copyKey")
};
