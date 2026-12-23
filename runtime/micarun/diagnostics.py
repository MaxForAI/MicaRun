"""Per-request timings. Never retain text, audio, filenames, prompts or client IDs."""
import math
import time

NUMERIC = ("verifyMs", "loadMs", "tokenizeMs", "prefillMs", "decodeMs", "diskReadMs",
           "diskWriteMs", "setupMs", "importsMs", "weightsMs", "conversionMs", "generationMs",
           "preparationMs", "beforeGenerateMs", "firstAudioMs", "firstTextMs", "retryAfterMs")


def observe(task, event, data):
    metrics = task.metrics
    if event == "started":
        metrics["queueMs"] = data.get("waitMs", 0)
    elif event == "delta" and data.get("text") and "firstTextMs" not in metrics:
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
            fields.update({k:task.window[k] for k in ("engine","kvBits","context","kvBytes")
                           if task.window.get(k) is not None})
            fields["rateScope"]="endToEnd" if fields.get("engine")=="foundation" else "decode"
            if type(data.get("tps")) in (float,int) and 0<=data["tps"]<1e7:
                fields["tokensPerSecond"]=round(data["tps"],2)
            if type(data.get("peakBytes")) is int and 0<data["peakBytes"]<=2**48:
                fields["allocatorPeakBytes"]=data["peakBytes"]
        data["diagnostics"] = fields


def elapsed(task):
    return max(0, round((time.monotonic()-task.created)*1000))
