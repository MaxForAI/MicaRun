"use strict";
let software = {phase:"idle", automatic:true, version:"", edition:language.edition||"full"};
let updateDeferred = false;
const installingUpdate = () => ["verifying","downloading","extracting"].includes(software.phase);

function updateBadge(){
  let tag = "";
  if (software.phase==="available") tag=L("有更新");
  if (installingUpdate()) tag=software.phase==="downloading"?software.progress+"%":L("更新中");
  if (software.phase==="waiting") tag=L("待重启");
  return tag;
}

function lastChecked(){
  if (!software.checked) return "";
  const when=new Date(software.checked*1000);
  const short=when.toDateString()===new Date().toDateString();
  return (L("上次检查")+" ")+when.toLocaleString(languageTag(),{
    ...(short?{}:{month:"numeric",day:"numeric"}), hour:"2-digit",minute:"2-digit",hour12:false
  });
}

function updateDetails(){
  const u=software, name=esc(u.remote), size=Math.ceil(u.bytes/1048576)+" MiB";
  let title="MicaRun "+esc(u.version||version), detail="", primary="", secondary="";
  const blocked=u.phase==="checking"||installingUpdate()||u.phase==="restarting";
  const inspect=button("checkUpdate",L("检查更新"),"refresh");
  switch(u.phase){
    case "checking": detail=L("正在向 GitHub 检查正式版…");break;
    case "current": detail=L("已是最新版本");break;
    case "ahead": detail=(L("当前版本高于 GitHub 公开版")+" ")+name;break;
    case "incomplete": detail=(L("已发现")+" ")+name+L("，完整更新包尚未就绪。");break;
    case "available":
      if (u.edition!=="full"){
        detail=(L("已发现")+" ")+name+L("。此构建只支持手动更新，请保留原有的内置模型。");
        primary=button("viewRelease",L("查看发布页"),"right");
      } else {
        title=(L("可更新至 MicaRun")+" ")+name;
        detail=(L("当前版本")+" ")+esc(u.version)+" · "+size+(" "+L("· 更新后保留模型和设置"));
        secondary=u.message?button("checkUpdate",L("重新检查"),"","flat"):button("viewRelease",L("版本说明"),"","flat");
        primary=button("installUpdate",L("更新并重启"),"download","primary");
      }
      break;
    case "verifying": detail=L("正在验证更新清单…");break;
    case "downloading": detail=(L("正在下载")+" ")+name+" · "+u.progress+(L("% · 共")+" ")+size;break;
    case "extracting": detail=(L("正在验证并准备安装")+" ")+name+"…";break;
    case "waiting":
      title="MicaRun "+name+(" "+L("已就绪"));
      primary=button("installUpdate",L("安装并重启"),"refresh","primary");break;
    case "restarting":
      detail=L("即将重新打开 MicaRun…");
      if(u.retry)primary=button("installUpdate",L("重试重启"),"refresh");
      break;
    case "idle": detail=L("尚未检查更新");break;
  }
  if(u.cancellable) secondary=button("cancelUpdate",u.phase==="waiting"?L("取消安装"):L("取消"));
  if(!primary&&!blocked&&u.phase!=="waiting")primary=inspect;
  const date=!blocked && u.phase!=="waiting" && u.phase!=="available" && lastChecked();
  const hint=[detail,esc(L(u.message||"")),date].filter(Boolean).join(" · ");
  const progress=["downloading","extracting"].includes(u.phase)
    ?("<progress aria-label=\""+L("更新进度")+"\" max=\"100\" ")+(u.progress?'value="'+u.progress+'"':'')+'></progress>':"";
  return '<div class="versionInfo"><img src="mark.svg" alt="" width="38" height="38"><div><strong>'+
    title+'</strong><p>'+hint+'</p>'+progress+'</div></div><div class="updateActions">'+secondary+primary+'</div>';
}
function updateBox(){
  if(software.edition==="preview")return '<div class="box controls updates">'+
    field("MicaRun Preview "+esc(software.version),L("模型和设置单独保存。预览版不检查或安装更新。"),"")+'</div>';
  return '<div class="box controls updates"><div class="field" id="releaseInfo" role="status">'+updateDetails()+'</div>'+
    field(L("自动检查更新"),L("每天在应用打开时向 GitHub 检查一次。仅在你确认后下载并安装。"),
      '<button role="switch" aria-checked="'+software.automatic+("\" aria-label=\""+L("自动检查更新")+"\" id=\"updateSwitch\" data-action=\"toggleUpdates\"></button>"))+'</div>';
}

function receiveUpdate(u){
  const before=software.phase, oldEdition=software.edition;
  software=u;
  if(oldEdition!==u.edition&&route==="settings")refreshPage();
  if(!installingUpdate())updateDeferred=false;
  if($("releaseInfo"))setMarkup($("releaseInfo"),updateDetails());
  $("updateSwitch")?.setAttribute("aria-checked",String(u.automatic));
  syncWindow();
  if(route!=="settings"&&u.phase!==before){
    if(u.phase==="available"&&!u.message)toast("MicaRun "+u.remote+(" "+L("可用，请在设置中更新。")));
    if(u.phase==="waiting")toast(L("更新已准备好，请在设置中重启安装。"));
    if(u.message&&before!=="checking"&&u.phase==="available")toast(statusText(u.message));
  }
}

function updateBusy(){
  return !ready||state.tasks.length||state.releasing||recording||requesting||
    storeState.transfer||jobs.some(running)||profile.current||audioPlaying||livePlaying(speech.task)||!!reading||!!turn;
}
function beginInstall(confirmed=false){
  if(software.retry)return post("installUpdate",{version:software.remote});
  if(!["available","waiting"].includes(software.phase))return;
  if(updateBusy())return toast(L("请先结束任务、模型下载或录音播放，再更新。"));
  const hasWork=chats.some(c=>c.history.length||c.draft.trim())||recognition.file||speech.text.trim()||
    speech.task||film.file||motion.prompt.trim()||motion.clips.length||apiState.enabled;
  if(hasWork&&!confirmed){
    modal(("<h3>"+L("保存工作后重启更新？")+"</h3><p>"+L("已下载的模型和设置都会保留。重启会清除当前对话、文稿和临时音视频，请先保存需要的内容。"))+
      (apiState.enabled?L("本地 API 也会关闭。"):"")+'</p><div class="row"><div class="spacer"></div>'+
      button("close",L("稍后"))+button("confirmUpdate",L("继续更新并重启"),"refresh","primary")+'</div>');
    return;
  }
  post("installUpdate",{version:software.remote});
}
function deferForActivity(){
  if(installingUpdate()&&!updateDeferred){
    updateDeferred=true;
    post("postponeUpdate");
  }
}
document.addEventListener("input",deferForActivity,true);
document.addEventListener("click",event=>{
  if(!event.target.closest("#releaseInfo"))deferForActivity();
},true);
const updateActions={
  checkUpdate:()=>post("checkUpdate"),
  toggleUpdates:()=>post("setAutomaticUpdates",{enabled:!software.automatic}),
  installUpdate:()=>beginInstall(),
  confirmUpdate:()=>{$("dialog").close();beginInstall(true);},
  cancelUpdate:()=>post("cancelUpdate"),
  viewRelease:()=>post("viewRelease")
};
