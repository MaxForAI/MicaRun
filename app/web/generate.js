"use strict";
const fastMetal="fastmetal-1-3b-qad";
let formats;
localized(()=>{formats=[
  ["quick",L("预览 · 320 × 176 · 17 帧")],
  ["standard",L("标准 · 448 × 256 · 33 帧")],
  ["wide",L("宽屏 · 640 × 352 · 49 帧")],
  ["native",L("长片段 · 832 × 480 · 81 帧")]
];});
let scenes;
localized(()=>{scenes=[
  [L("海岸"),"A slow aerial shot glides toward a rugged sea arch on the Oregon coast. White waves curl and crash against dark basalt rocks, clear teal water swirls in the foreground, mist drifts across the cliffs in warm sunrise light. Cinematic nature photography, steady motion."],
  [L("雨夜"),"A small red tram glides down an empty street in the rain at blue hour. Its headlights glide across the glistening cobblestones. The camera follows the tram from the side, soft city lights in the distance, cinematic night photography."],
  [L("雪山"),"At dawn the camera gently pushes forward above a still alpine lake. The snow covered peaks of the mountains glow pink. A ribbon of fog rolls over the pines at the shore, delicate ripples move over the reflections in the water."]
];});
const motion={prompt:"",seed:"42",profile:"standard",adaptive:true,task:null,clips:[],selected:0};
function motionView(){
  const motionModel=current("generate"), mode=packInfo(motionModel).mode||"auto";
  panel(detailBar(L("从文字生成短片"),L("本地生成无声 MP4，每秒 16 帧。可以同时使用对话和语音。"))+
    '<section class="box controls modelPanel">'+modelField("generate",!!running(motion.task))+'</section>'+
    `<section class="box motionInput">
       <div class="row motionHead"><strong>${L("画面描述")}</strong><span class="spacer"></span><small>${L("试试")}</small>
       ${scenes.map(([label],i)=>button("scene",label,"","flat",`data-i="${i}"`)).join("")}</div>
       <textarea id="motionText" maxlength="1200" rows="4" aria-label="${L("画面描述")}" placeholder="${L("描述主体、动作和镜头变化，也可以试试上面的示例…")}"></textarea>
       <div class="row motionOptions"><label>${L("规格")} ${opt("motionFormat",motion.profile,formats)}</label>
       <label>${L("种子")} <input type="text" id="motionSeed" inputmode="numeric" maxlength="10" aria-label="${L("随机种子")}"></label>
       <small id="motionCount"></small></div>
    </section>
    <label class="tailSetting" ${motionModel===fastMetal?"":"hidden"}><input type="checkbox" id="motionAdaptive">${mode==="auto"?L("Auto 可在最后一步将部分前馈层从 8 位降至 6 位，画面可能变化。"):L("模型库已指定")+(mode==="6"?L("末步局部 6 位"):L("保持 8 位"))+"。"} </label>
    <div id="motionAction"></div><div id="motionResult"></div>
    <p class="description motionNote">${icon("lock",13)} ${L("提示词和视频留在本机。自动让出时保留已完成的步骤，手动停止会清除进度。请在退出应用前保存成片。")}</p>`);
  bindModels(motionView);
  const text=$("motionText"), seed=$("motionSeed"), profile=$("motionFormat");
  text.value=motion.prompt;
  seed.value=motion.seed;
  $("motionAdaptive").checked=mode==="auto"?motion.adaptive:mode==="6";
  $("motionAdaptive").onchange=e=>{motion.adaptive=e.target.checked;};
  text.oninput=()=>{motion.prompt=text.value;syncMotion();};
  seed.oninput=()=>{motion.seed=seed.value;syncMotion();};
  profile.onchange=()=>{motion.profile=profile.value;syncMotion();};
  syncMotion();
  showClip();
}
function motionParams(){
  const seed=Number(motion.seed);
  if(!/^\d{1,10}$/.test(motion.seed)||seed>4294967295||!motion.prompt.trim())return null;
  const model=current("generate");
  return {model,seed,prompt:motion.prompt.trim(),profile:motion.profile,adaptive:model===fastMetal&&motion.adaptive};
}
function syncMotion(){
  if(!$("motionAction"))return;
  const motionModel=current("generate");
  const has=state.installed.includes(motionModel), m=modelBy(motionModel), t=motion.task;
  const busy=!!running(t);
  setDisabled($("generateModel"),!ready||busy);
  for(const id of ["motionSeed","motionFormat","motionText"])setDisabled($(id),busy);
  setDisabled($("motionAdaptive"),busy||(packInfo(motionModel).mode||"auto")!=="auto");
  document.querySelectorAll('[data-action="scene"]').forEach(b=>setDisabled(b,busy));
  setText($("motionCount"),motion.prompt.length+" / 1200");
  if(!has && m){
    setMarkup($("motionAction"),'<div class="box controls">'+modelRow(m)+'</div>'+
      ("<p class=\"description\">"+L("模型包共")+" ")+mb(m.bytes)+(L("，自动复用已校验的编码器和解码器。安装后可离线运行。")+"</p>"));
    refreshProgress();return;
  }
  const row=state.tasks.find(r=>r.id===t?.id);
  const fp=state.footprints.generate;
  const detail=busy?statusText(row&&!row.running?row.stage:t.label)+(fp?" · "+mb(fp):""):
      statusText(t?.error)||(!/^\d{1,10}$/.test(motion.seed)||Number(motion.seed)>4294967295?L("种子范围为 0 至 4294967295"):
      t?.status==="cancelled"?L("已取消"):state.paused?L("已暂停接单"):
      ["warning","critical"].includes(state.pressure)?L("内存紧张，生成任务会先排队。"):L("后台运行 · 内存紧张时自动让出"));
  const action=busy?button("cancel",L("停止生成"),"stop","control danger",`data-id="${t.id}"`):
    button("makeMovie",L("生成短片"),"generate","primary",!has||!ready||state.paused||!motionParams()?"disabled":"");
  const progress=busy?`<div class="track"><i style="width:${Math.max(1,t.fraction*100)}%"></i></div>`:"";
  setMarkup($("motionAction"),`<div class="row"><div class="motionStatus" role="status"></div><span class="spacer"></span>${action}</div>`);
  setMarkup($("motionAction").querySelector(".motionStatus"),esc(detail)+progress);
}
function showClip(){
  const t=motion.clips[motion.selected];
  if(!$("motionResult")||!t)return;
  $("motionResult").innerHTML=`
    <div class="box motionClip">
      <button type="button" data-action="watchMovie" title="${L("播放短片")}" class="motionPlay">
        <img src="data:image/jpeg;base64,${t.preview}" alt="${L("短片中间帧")}"><span>${icon("play",24)}</span>
      </button>
      <div class="motionDetails">
        <strong>${t.width} × ${t.height} · ${t.duration.toFixed(1)} ${L("秒")}</strong>
        <p>${t.frames} ${L("帧 · 种子")} ${t.seed} ${L("· 用时")} ${(t.elapsedMs/1000).toFixed(1)} ${L("秒")}${t.resumed?(" "+L("· 已恢复")+" ")+t.resumed+(" "+L("次")):""}</p>
        <p>${esc(modelBy(t.model)?.title)} ${L("· MLX 峰值")} ${mb(Math.max(...t.peaks))} · ${t.finalBits===6?L("末步局部 6 位"):(L("去噪")+" ")+t.finalBits+(" "+L("位"))}</p>
        <div class="row">${button("saveMovie",L("保存 MP4"),"download","control")}${button("reuseMovie",L("复用设置"),"","flat",running(motion.task)?"disabled":"")}</div>
      </div>
    </div>`+
    (motion.clips.length<2?"":`<div class="motionHistory">${motion.clips.map((c,i)=>
      button("lastMovie",esc(c.time),"",i===motion.selected?"control":"flat",`data-i="${i}"`)).join("")}</div>`);
}
function motionEvent(t,e){
  if(e.event==="stage" && e.cursor!=null){
    const offset=[0,.1,.25,.4,.55,.96,1];
    const pos=e.total?e.current/e.total:0;
    t.fraction=offset[e.cursor]+(offset[e.cursor+1]-offset[e.cursor])*pos;
    if(e.precision)t.tailBits=e.precision.bits;
    if(e.current&&e.total)t.label+=(t.tailBits===6&&e.cursor===3?(" "+L("· 局部 6 位")):"")+" · "+Math.floor(100*pos)+"%";
  }
  if(e.event==="done"){
    motion.clips.unshift(t);
    motion.selected=0;
    if(route!=="generate")toast(L("短片生成完成，可在视频生成中预览和保存"));
  }
  if(route==="generate"){
    syncMotion();
    if(!running(t))showClip();
  }
}
const motionActions={
  scene:b=>{motion.prompt=scenes[b.dataset.i][1];$("motionText").value=motion.prompt;syncMotion();},
  makeMovie:()=>{
    const args=motionParams();
    if(!ready||state.paused||!args||running(motion.task)||!usable(args.model))return;
    motion.task=submit("generate",args,{params:args,fraction:0},true);
    syncMotion();showClip();
  },
  watchMovie:()=>post("previewMovie",{id:motion.clips[motion.selected].id}),
  saveMovie:()=>post("export",{id:motion.clips[motion.selected].id}),
  lastMovie:b=>{motion.selected=Number(b.dataset.i);showClip();},
  reuseMovie:()=>{
    const {model,prompt,seed,profile,adaptive}=motion.clips[motion.selected].params;
    remember("generate",model);
    Object.assign(motion,{prompt,seed:String(seed),profile,adaptive});motionView();
  }
};
