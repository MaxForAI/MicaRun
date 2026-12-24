"use strict";
// Conversation-local overrides, isolated by the selected model. No prompt data is stored.
const conversationPolicy=()=>chat.policy?.[chat.selected]||{};
const engineName=code=>({"mlx":"MLX","llama.cpp":"llama.cpp","foundation":"Apple Foundation Models"}[code]||"MLX");
const contextLength=n=>n>=1024&&n%1024===0?n/1024+"K":String(n);
function fitVerdict(plan){
  return ({fits:L("预计可运行"),tight:L("余量较少"),wait:L("建议稍后运行")})[plan.fit]||L("此配置不可用");
}
function memoryNote(m){
  const plan=state.memoryPlans?.[m.id];
  if(!plan)return "";
  return fitVerdict(plan)+(plan.maxContext?` · ${L("可用窗口约 {0}",contextLength(plan.maxContext))}`:"");
}
function memoryFacts(m){
  const plan=state.memoryPlans?.[m.id];
  if(!plan)return "";
  const shortfall=plan.bytes-plan.roomBytes;
  const gap=shortfall>0?(shortfall<1024**3?Math.ceil(shortfall/1024**2)+" MiB":memorySize(shortfall)):"";
  const cache=plan.kvBytes?`<div>${L("KV 缓存估算")}<span>${memorySize(plan.kvBytes)} · ${plan.kvBits} bit</span></div>`:"";
  return `<div>${L("推理引擎")}<span>${engineName(plan.engine)}</span></div>
    <div>${L("当前内存余量")}<span>${memorySize(plan.roomBytes)}</span></div>
    ${plan.context?`<div>${plan.maxContext?L("建议窗口"):L("估算所用窗口")}<span>${contextLength(plan.context)} tokens</span></div>`:""}
    ${plan.maxContext?`<div>${L("当前窗口上限")}<span>${contextLength(plan.maxContext)} tokens</span></div>`:""}
    ${cache}<div>${L("原始模型预留")}<span>${plan.bytes?memorySize(plan.bytes)+" · ":""}${fitVerdict(plan)}</span></div>
    ${gap?`<div><span>${L("预计还需内存")}</span><span>${gap}</span></div>`:""}`;
}
function foundationNote(){
  const note=({disabled:L("请在系统设置中开启 Apple Intelligence。"),notEligible:L("这台 Mac 不支持系统模型。"),
    notReady:L("系统模型仍在准备中。"),unsupportedOS:L("系统模型需要 macOS 26 或更高版本。"),
    unavailable:L("系统模型暂不可用。")})[state.foundationStatus];
  return note?`<small class="systemNote">Apple Foundation Models · ${note}</small>`:"";
}
function inferenceSheet(){
  const config=conversationPolicy(), model=modelBy(chat.selected);
  const modes=[[0,L("自动选择")]];
  if(!model?.system){
    modes.push([16,"16 bit"]);
    if(model?.kv8||!model&&models.some(m=>m.kv8&&autoMember(m)&&usable(m.id)))modes.push([8,"8 bit"]);
  }
  const ceiling=Math.min(32768,(model?.kvBytesPerToken?model?.trainedContext:model?.context)||32768);
  const windows=[[0,L("自动选择")],...[1024,2048,4096,8192,16384,32768].filter(n=>n<=ceiling)
    .map(n=>[n,contextLength(n)+" tokens"])];
  const label=model?modelLabel(model.id):L("自动选择");
  modal(`<section class="inferenceSheet">
    <small>${esc(label)}</small><h3>${L("对话推理")}</h3>
    ${field(L("上下文窗口"),L("包含输入和回答。自动模式会为其他任务留出内存。"),opt("windowTokens",config.contextWindow||0,windows))}
    ${field(L("KV 缓存精度"),model?.system?L("由 macOS 管理。"):modes.length>2?
      L("自动模式可在内存紧张时转为 8 位续写，可能短暂停顿或影响后续回答。手动选择会锁定精度。"):
      L("当前模型未启用 8 位 KV 缓存。"),
      modes.length>1?opt("windowBits",config.kvBits||0,modes):`<span>${L("系统管理")}</span>`)}
    ${field(L("对话超限时"),L("摘录会缩短较早的对话，可能丢失细节。保留系统指令和最后一个问题。"),
      opt("windowOverflow",config.overflow||"reject",[["reject",L("提示我")],["compact",L("自动摘录")]]))}
    <p>${model?.system?L("系统模型只支持实时对话，回答中断后无法续写。"):L("仅应用于本对话的当前模型选择。")}</p>
    ${dialogEnd(button("saveInference",L("完成"),"","primary"))}</section>`);
}
function saveInference(){
  const config={contextWindow:Number($("windowTokens").value),kvBits:Number($("windowBits")?.value||0),
                overflow:$("windowOverflow").value};
  chat.policy??={};
  chat.policy[chat.selected]=config;
  $("dialog").close();
  syncComposer();
  $("input").focus();
}
function metricsButton(t){
  if(!t.diagnostics)return "";
  return button("showMetrics","","chart","mini",`data-id="${esc(t.id)}" title="${L("推理详情")}" aria-label="${L("推理详情")}"`);
}
function showMetrics(b){
  const t=jobBy(b.dataset.id)||chat.history.find(m=>m.task?.id===b.dataset.id)?.task;
  const d=t?.diagnostics;
  if(!d)return;
  const parts={queue:L("排队"),verify:L("校验"),load:L("加载权重"),tokenize:L("分词"),prefill:L("预填充"),
    decode:L("生成"),setup:L("启动与加载"),generation:L("推理"),preparation:L("准备")};
  const row=(label,value,slow=false)=>`<div${slow?' class="longestStage"':""}><span>${esc(label)}</span><span>${esc(value)}</span></div>`;
  const ms=x=>`${Math.round(x)} ms`;
  const stages=Object.entries(parts).filter(([key])=>d[key+"Ms"]!=null).map(([key,label])=>
    row(label,ms(d[key+"Ms"]),key===d.longestStage)).join("");
  modal(`<section class="inferenceSheet inferenceReport"><small>${esc(modelLabel(t.model,t.bits)||names[t.kind])}</small>
    <h3 id="metricsTitle">${L("推理详情")}</h3><div class="metricsBody" tabindex="0" aria-labelledby="metricsTitle"><div class="modelFacts">
    ${d.engine?row(L("推理引擎"),engineName(d.engine)):""}
    ${d.mlpAdjustedLayers?row(L("前馈层权重精度"),`${d.mlpBaseBits} → ${d.mlpLowBits}${d.mlpRestored?" → "+d.mlpBaseBits:""} bit`):""}
    ${d.mlpAdjustedLayers?row(L("最多同时调整的层数"),`${d.mlpAdjustedLayers} / ${d.mlpTotalLayers}`):""}
    ${d.context?row(L("上下文窗口"),`${t.promptTokens??"—"} / ${d.context} tokens`):""}
    ${d.countedInput?row(L("调度前分词"),`${d.countedInput} tokens · ${ms(d.countMs||0)}`):""}
    ${d.kvBits?row(L("KV 缓存精度"),d.kvBeforeBits?`${d.kvBeforeBits} → ${d.kvBits} bit`:`${d.kvBits} bit`):""}
    ${d.qualityGuard?row(L("本机质量检查"),L("根据同题对照保留 16 位 KV")):""}
    ${d.kvChangeToken?row(L("切换时已生成"),`${d.kvChangeToken} tokens`):""}
    ${d.kvChangeReason?row(L("切换原因"),d.kvChangeReason==="pressure"?L("系统内存紧张"):
      d.kvChangeReason==="budget"?L("运行预算不足"):L("恢复时可用内存不足")):""}
    ${d.kvReservationDelta?row(L("KV 预留减少（估算）"),memorySize(d.kvReservationDelta)):""}
    ${d.kvResumeMs!=null?row(L("切换后首字等待"),ms(d.kvResumeMs)):""}
    ${stages}
    ${d.firstTextMs!=null?row(L("首字延迟"),ms(d.firstTextMs)):""}
    ${d.firstAudioMs!=null?row(L("首段音频"),ms(d.firstAudioMs)):""}
    ${row(L("总耗时"),ms(d.totalMs))}
    ${d.tokensPerSecond!=null?row(d.rateScope==="endToEnd"?L("端到端速度"):L("生成速度"),d.tokensPerSecond+" tok/s"):""}
    ${d.reservedBytes?row(L("调度预留约"),memorySize(d.reservedBytes)):""}
    ${d.sampledPeakBytes?row(L("进程采样峰值"),mb(d.sampledPeakBytes)):""}
    ${d.allocatorPeakBytes?row(L("MLX 分配峰值"),mb(d.allocatorPeakBytes)):""}
    </div>${t.compacted?`<p>${L("已摘录 {0} 轮对话",t.compactedTurns)} · ${t.originalPromptTokens} → ${t.promptTokens} tokens</p>`:""}
    <p>${d.engine==="foundation"?L("采样不含 macOS 管理的系统模型内存。"):L("首字或首段延迟包含排队时间。各项耗时可能重叠。")}</p>
    </div>${dialogEnd("",L("完成"))}</section>`);
}
