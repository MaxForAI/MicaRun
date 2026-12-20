"use strict";
let software = {phase:"idle", automatic:true, version:"", edition:language.edition||"full"};
let updateDeferred = false;
const installingUpdate = () => ["verifying","downloading","extracting"].includes(software.phase);

function updateBadge(){
  let tag = "";
  if (software.phase==="available") tag="有更新";
  if (installingUpdate()) tag=software.phase==="downloading"?software.progress+"%":"更新中";
  if (software.phase==="waiting") tag="待重启";
  return tag;
}

function lastChecked(){
  if (!software.checked) return "";
  const when=new Date(software.checked*1000);
  const short=when.toDateString()===new Date().toDateString();
  return "上次检查 "+when.toLocaleString("zh-CN",{
    ...(short?{}:{month:"numeric",day:"numeric"}), hour:"2-digit",minute:"2-digit",hour12:false
  });
}

function updateDetails(){
  const u=software, name=esc(u.remote), size=Math.ceil(u.bytes/1048576)+" MiB";
  let title="MicaRun "+esc(u.version||version), detail="", primary="", secondary="";
  const blocked=u.phase==="checking"||installingUpdate()||u.phase==="restarting";
  const inspect=button("checkUpdate","检查更新","refresh");
  switch(u.phase){
    case "checking": detail="正在向 GitHub 检查正式版…";break;
    case "current": detail="已是最新版本";break;
    case "ahead": detail="当前版本高于 GitHub 公开版 "+name;break;
    case "incomplete": detail="已发现 "+name+"，完整更新包尚未就绪。";break;
    case "available":
      if (u.edition!=="full"){
        detail="已发现 "+name+"。此构建只支持手动更新，请保留原有的内置模型。";
        primary=button("viewRelease","查看发布页","right");
      } else {
        title="可更新至 MicaRun "+name;
        detail="当前版本 "+esc(u.version)+" · "+size+" · 更新后保留模型和设置";
        secondary=u.message?button("checkUpdate","重新检查","","flat"):button("viewRelease","版本说明","","flat");
        primary=button("installUpdate","更新并重启","download","primary");
      }
      break;
    case "verifying": detail="正在验证更新清单…";break;
    case "downloading": detail="正在下载 "+name+" · "+u.progress+"% · 共 "+size;break;
    case "extracting": detail="正在验证并准备安装 "+name+"…";break;
    case "waiting":
      title="MicaRun "+name+" 已就绪";
      primary=button("installUpdate","安装并重启","refresh","primary");break;
    case "restarting":
      detail="即将重新打开 MicaRun…";
      if(u.retry)primary=button("installUpdate","重试重启","refresh");
      break;
    case "idle": detail="尚未检查更新";break;
  }
  if(u.cancellable) secondary=button("cancelUpdate",u.phase==="waiting"?"取消安装":"取消");
  if(!primary&&!blocked&&u.phase!=="waiting")primary=inspect;
  const date=!blocked && u.phase!=="waiting" && u.phase!=="available" && lastChecked();
  const hint=[detail,esc(u.message),date].filter(Boolean).join(" · ");
  const progress=["downloading","extracting"].includes(u.phase)
    ?'<progress aria-label="更新进度" max="100" '+(u.progress?'value="'+u.progress+'"':'')+'></progress>':"";
  return '<div class="versionInfo"><img src="mark.svg" alt="" width="38" height="38"><div><strong>'+
    title+'</strong><p>'+hint+'</p>'+progress+'</div></div><div class="updateActions">'+secondary+primary+'</div>';
}
function updateBox(){
  if(software.edition==="preview")return '<div class="box controls updates">'+
    field("MicaRun Preview "+esc(software.version),"模型和设置单独保存。预览版不检查或安装更新。","")+'</div>';
  return '<div class="box controls updates"><div class="field" id="releaseInfo" role="status">'+updateDetails()+'</div>'+
    field("自动检查更新","每天在应用打开时向 GitHub 检查一次。仅在你确认后下载并安装。",
      '<button role="switch" aria-checked="'+software.automatic+'" aria-label="自动检查更新" id="updateSwitch" data-action="toggleUpdates"></button>')+'</div>';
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
    if(u.phase==="available"&&!u.message)toast("MicaRun "+u.remote+" 可用，请在设置中更新。");
    if(u.phase==="waiting")toast("更新已准备好，请在设置中重启安装。");
    if(u.message&&before!=="checking"&&u.phase==="available")toast(u.message);
  }
}

function updateBusy(){
  return !ready||state.tasks.length||state.releasing||recording||requesting||
    storeState.transfer||jobs.some(running)||profile.current||audioPlaying||livePlaying(speech.task)||!!reading||!!turn;
}
function beginInstall(confirmed=false){
  if(software.retry)return post("installUpdate",{version:software.remote});
  if(!["available","waiting"].includes(software.phase))return;
  if(updateBusy())return toast("请先结束任务、模型下载或录音播放，再更新。");
  const hasWork=chats.some(c=>c.history.length||c.draft.trim())||recognition.file||speech.text.trim()||
    speech.task||film.file||motion.prompt.trim()||motion.clips.length||apiState.enabled;
  if(hasWork&&!confirmed){
    modal('<h3>保存工作后重启更新？</h3><p>已下载的模型和设置都会保留。重启会清除当前对话、文稿和临时音视频，请先保存需要的内容。'+
      (apiState.enabled?"本地 API 也会关闭。":"")+'</p><div class="row"><div class="spacer"></div>'+
      button("close","稍后")+button("confirmUpdate","继续更新并重启","refresh","primary")+'</div>');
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
