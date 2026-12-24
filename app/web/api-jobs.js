"use strict";
let savedAPIJobs=[];
function receiveAPIJobs(e){
  savedAPIJobs=e.items;
  const list=$("savedAPIJobs");
  if(list){
    setMarkup(list,jobRows());
    refreshJobProgress();
  }
}
function jobProgress(job){
  if(!Number.isInteger(job.cursor)||job.cursor<0||!["paused","queued","running"].includes(job.status))return "";
  const pos=job.cursor, total=job.total;
  const values=total?pos+" / "+total:String(pos);
  const audio=clockLabel(pos)+(total?" / "+clockLabel(total):"");
  const label=({tokens:pos+" tokens",milliseconds:job.kind==="video"?L("字幕")+" "+audio:audio,
    frames:L("{0} 帧",values),segments:L("{0} 段语音",values),steps:L("{0} 步",values)})[job.cursor_unit];
  return label?" · "+label:"";
}
function refreshJobProgress(){
  for(const item of savedAPIJobs){
    const el=$("progress-"+item.id);
    if(el)setText(el,jobProgress(item));
  }
}
function jobRows(){
  const labels={running:L("运行中"),queued:L("排队中"),paused:L("待恢复"),completed:L("已完成"),
    cancelled:L("已取消"),failed:L("未完成")};
  const reasons={schema_mismatch:L("输出未通过结构校验"),invalid_journal:L("进度文件不完整"),
    storage_or_inference_error:L("保存或推理失败"),inference_failed:L("推理失败"),
    retry_available:L("已保留进度，请检查模型后继续")};
  if(!ready)return `<p class="emptyJobs">${L(lastError?"未连接":"连接中")}</p>`;
  if(!savedAPIJobs.length)return `<p class="emptyJobs">${L("还没有保存的 API 作业。")}</p>`;
  return savedAPIJobs.map(job=>{
    const attrs=`data-key="${esc(job.id)}"`;
    const active=["queued","running"].includes(job.status);
    const name=endpoints[job.kind]?.[0]||L("作业");
    const when=job.expires_at?L("保留至 {0}",new Date(job.expires_at*1000).toLocaleDateString(languageTag())):"";
    const title=[name,labels[job.status],job.size?mb(job.size):""].filter(Boolean).join(" · ");
    const summary=[job.model,job.id.slice(4,12),reasons[job.error],when].filter(Boolean).map(esc).join(" · ");
    const buttons=button("copyJob",L("复制 ID"),"copy","flat",attrs)+
      (job.status==="paused"?button("resumeJob",L("继续"),"play","control",attrs+(state.paused?" disabled":"")):"")+
      (job.status==="completed"?button("saveJob",L("保存结果"),"download","control",attrs):"")+
      (active?button("cancelJob",L("取消"),"","control",attrs):button("clearJob",L("清除"),"","flat danger",attrs));
    return field(title,summary+`<span class="jobProgress" id="progress-${esc(job.id)}"></span>`,`<div class="row jobActions">${buttons}</div>`);
  }).join("");
}
function jobsPanel(){
  return `<section class="jobPanel">
    <div class="row sectionTitle apiHeading"><h3>${L("可恢复作业")}</h3>
      ${button("showJobExample",L("提交示例"),"api","flat")}</div>
    <p class="description apiHint">${L("只有提交到 /v1/jobs 的请求会在本机保存。退出后可继续，结果保留 7 天。持有当前密钥的应用可查看和管理这些作业。")}</p>
    <div class="box controls" id="savedAPIJobs">${jobRows()}</div>
  </section>`;
}
function jobExample(){
  const base=apiState.base||"http://127.0.0.1:"+(apiPort||"PORT")+"/v1";
  const request={kind:"chat",request:{model:current("chat",true),messages:[{role:"user",content:L("你好")}]}};
  return `base="${base}/jobs"
auth="Authorization: Bearer $MICARUN_API_KEY"
curl -fsS "$base" -H "$auth" -H 'Content-Type: application/json' -d '${JSON.stringify(request)}'
curl -fsS "$base/$JOB_ID" -H "$auth"
curl -fsS "$base/$JOB_ID/result" -H "$auth"`;
}
function jobOperation(b,action){
  const key=b.dataset.key;
  if(!/^job_[a-f0-9]{32}$/.test(key))return;
  if(action==="delete"||action==="cancel"){
    modal(`<h3>${action==="delete"?L("清除这个作业？"):L("取消这个作业？")}</h3>
      <p>${L("将移除本机保存的输入、进度或结果。已另存的文件不受影响。")}</p>
      <div class="row dialogEnd">${button("close",L("返回"))}<div class="spacer"></div>
      ${button("confirmJob",L("确认"),"","destructive",`data-key="${key}" data-mode="${action}"`)}</div>`);
  }else post("apiJob",{key,action});
}
const apiJobActions={
  saveJob:b=>jobOperation(b,"export"),resumeJob:b=>jobOperation(b,"resume"),
  clearJob:b=>jobOperation(b,"delete"),cancelJob:b=>jobOperation(b,"cancel"),
  confirmJob:b=>{$("dialog").close();post("apiJob",{key:b.dataset.key,action:b.dataset.mode});},
  copyJob:b=>post("copy",{text:b.dataset.key}),
  showJobExample:()=>modal(`<h3>${L("可恢复作业")}</h3>
    <p>${L("先运行提交命令，把返回的 id 设为 JOB_ID。用当前密钥查询状态，完成后获取结果。")}</p>
    <pre class="command jobCommand">${esc(jobExample())}</pre>
    <p>${L("重启后可在本页继续，也可以向作业地址下的 /resume 或 /cancel 发送 POST 请求。")}</p>
    <div class="row dialogEnd">${button("close",L("完成"))}<div class="spacer"></div>
    ${button("copyJobExample",L("复制命令"),"copy","primary",apiState.enabled?"":"disabled")}</div>`),
  copyJobExample:()=>post("copy",{text:jobExample()})
};
