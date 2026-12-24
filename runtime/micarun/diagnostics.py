"""Per-request timings. Never retain text, audio, filenames, prompts or client IDs."""
import math
import time

NUMERIC = ("verifyMs", "loadMs", "tokenizeMs", "prefillMs", "decodeMs", "diskReadMs",
           "diskWriteMs", "setupMs", "importsMs", "weightsMs", "conversionMs", "generationMs",
           "preparationMs", "beforeGenerateMs", "firstAudioMs", "firstTextMs", "retryAfterMs")


def layer_metrics(transitions):
    """Summarize actual MLP changes. Keep IDs, labels and paths out of diagnostics."""
    peak=None
    restored=False
    for change in transitions:
        if not isinstance(change,dict) or change.get("scope")!="mlp":
            continue
        layers=change.get("layers")
        total,base,bits=(change.get(k) for k in ("layerCount","baseBits","bits"))
        if (not isinstance(layers,list) or any(type(n)!=int for n in (total,base,bits))
                or not 0<=len(layers)<=total<=65536 or not 1<=bits<=base<=32):
            continue
        if layers and bits<base:
            if not peak or len(layers)>peak["mlpAdjustedLayers"]:
                peak=dict(mlpBaseBits=base,mlpLowBits=bits,mlpAdjustedLayers=len(layers),mlpTotalLayers=total)
            restored=False
        elif peak and not layers and bits==base==peak["mlpBaseBits"] and total==peak["mlpTotalLayers"]:
            restored=True
    return dict(peak,mlpRestored=restored) if peak else {}


def observe(task, event, data):
    metrics = task.metrics
    if event == "started":
        metrics["queueMs"] = data.get("waitMs", 0)
    elif event == "delta" and data.get("text"):
        if task.kv_started and task.kv_change:
            metrics["kvResumeMs"]=max(0,round((time.monotonic()-task.kv_started)*1000))
            task.kv_started=0
        if "firstTextMs" in metrics:
            return
        metrics["firstTextMs"] = elapsed(task)
    elif event == "audio" and data.get("pcm") and "firstAudioMs" not in metrics:
        metrics["firstAudioMs"] = elapsed(task)
    elif event not in ("stage", "done", "failed", "cancelled"):
        return
    for source in (data, data.get("timing") or {}):
        if not isinstance(source, dict):
            continue
        for key in NUMERIC:
            value = source.get(key)
            if type(value) in (float, int) and math.isfinite(value) and 0 <= value < 1e10:
                metrics.setdefault(key, round(value, 2))
        if type(source.get("cold")) is bool:
            metrics.setdefault("cold", source["cold"])
        elif type(source.get("warm")) is bool:
            metrics.setdefault("cold", not source["warm"])
        if source.get("retryReason") in ("firstPacketTimeout", "workerUnavailable", "visionUnavailable"):
            metrics["retryReason"] = source["retryReason"]
            metrics["retries"] = metrics.get("retries", 0)+1
    if event in ("done", "failed", "cancelled"):
        total = elapsed(task)
        fields = dict(metrics, outcome=event, totalMs=total, resumes=task.resumed)
        if task.kind == "tts":
            fields.setdefault("retries", 0)
            if not task.resumed:
                fields.setdefault("generationMs", max(0, total - fields.get("queueMs", 0)
                                                       - fields.get("setupMs", 0) - fields.get("retryAfterMs", 0)))
        if task.window or task.kind!="chat":
            # Never rank overlapping totals (first packet includes queue/load).
            stages=("queueMs","verifyMs","loadMs","tokenizeMs","prefillMs","decodeMs",
                    "setupMs","generationMs","preparationMs")
            present=[key for key in stages if fields.get(key,0)>0]
            if present:
                fields["longestStage"]=max(present,key=fields.get)[:-2]
        if task.charge>0:
            fields["reservedBytes"]=task.charge
        if task.window:
            fields.update({k:task.window[k] for k in ("engine","kvBits","context","kvBytes","countedInput","qualityGuard")
                           if task.window.get(k) is not None})
            fields.update(task.kv_change)
            if task.transitions and fields.get("engine")=="mlx":
                fields.update(layer_metrics(task.transitions))
            fields["rateScope"]="endToEnd" if fields.get("engine")=="foundation" else "decode"
            if type(data.get("tps")) in (float,int) and 0<=data["tps"]<1e7:
                fields["tokensPerSecond"]=round(data["tps"],2)
            if type(data.get("peakBytes")) is int and 0<data["peakBytes"]<=2**48:
                fields["allocatorPeakBytes"]=data["peakBytes"]
        data["diagnostics"] = fields


def elapsed(task):
    return max(0, round((time.monotonic()-task.created)*1000))
