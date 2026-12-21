"""Restartable desktop audio work. Commit only complete, contiguous units."""
from array import array
import os
from pathlib import Path
import time
import wave

from .catalog import Cancelled
from .engines import RunError,TaskInterrupt
from .language import has_han
from .speech import VoiceCheckpoint, audio_packets, export_wav, split_text
from .subtitles import read_segments

RATE=16000


def segment_size(data, final):
    """Prefer a quiet 80 ms window late in the buffer. No overlap or discarded samples."""
    if final:
        return len(data)//2
    pcm=array("h",data)
    step=RATE//25
    end=len(pcm)-step
    cuts=range(end,20*RATE,-step)
    return min(cuts,key=lambda p:sum(x*x for x in pcm[p-step:p+step:4]),default=end)


def transcribe(engine,task,emit,work,wav,model,duration):
    start=int(task.progress.get("samples",0))
    spans=task.progress.setdefault("segments",[])
    task.progress["total"]=round(duration*1000)
    watch=TaskInterrupt(task)
    with wave.open(str(wav),"rb") as src:
        total=src.getnframes()
        if (src.getnchannels()!=1 or src.getsampwidth()!=2 or src.getframerate()!=RATE
                or not 0<=start<=total or round(start*1000/RATE)!=task.cursor
                or (spans and spans[-1]["to"]>task.cursor)
                or task.progress.get("length",total)!=total):
            raise RunError("音频长度或转写进度已更改。")
        task.progress["length"]=total
        while start<total:
            if watch.is_set():
                raise Cancelled
            src.setpos(start)
            samples=src.readframes(min(total-start,28*RATE))
            if len(samples)!=2*min(total-start,28*RATE):
                raise RunError("音频片段不完整。")
            count=segment_size(samples,total-start<=28*RATE)
            if count<=0:
                raise RunError("音频片段不完整。")
            # A completely silent tail can produce a fabricated final sentence.
            # Advance its checkpoint without losing even very quiet speech.
            rows=[]
            if samples.count(b"\x00",0,count*2)!=count*2:
                piece=work/"clip.wav"
                with wave.open(str(piece),"wb") as out:
                    out.setparams((1,2,RATE,0,"NONE",""))
                    out.writeframes(samples[:count*2])
                prefix=work/"captions"
                result=prefix.with_suffix(".json")
                result.unlink(missing_ok=True)
                lang=task.args["language"]
                emit("stage",label=f"转写中 · {start//RATE} / {round(duration)} 秒")
                engine._call(task,[str(engine.whisper),"-m",str(model),"-l",lang,"-t","4",
                                   "-ng","-np","-oj","-of",str(prefix),"-f",str(piece)],
                             120,"语音转写失败，请检查本地模型和文件。")
                rows=read_segments(result,count/RATE,task.args["simplified"] and lang in ("auto","zh"))
            end=round((start+count)*1000/RATE)
            past=spans[-1]["to"] if spans else 0
            for row in rows:
                a=max(past,task.cursor+row["from"])
                b=min(end,task.cursor+row["to"])
                if a<b:
                    spans.append(dict(row,**{"from":a,"to":b}))
                    past=b
            start+=count
            task.progress["samples"]=start
            task.cursor=end
            emit("stage",label=f"转写中 · {start//RATE} / {round(duration)} 秒",
                 committed=True,cursor=end,total=task.progress["total"])
    return spans


def system_speech(engine,task,emit,work,system):
    args=task.args
    voice=args["voice"]
    if voice=="auto":
        voice="Tingting" if has_han(args["text"]) else "Samantha"
    parts=split_text(args["text"])
    task.progress["total"]=len(parts)
    if task.checkpoint is None:
        task.checkpoint=VoiceCheckpoint(engine.temp,task)
    cp=task.checkpoint
    if task.client and args.get("direct") and task.sink is not None and not task.record:
        from .system_voice import stream
        result = stream(engine,task,emit,voice,parts)
        if result is not None:
            return result
        if task.preparing:
            raise RunError("当前语音引擎未就绪，已跳过预热。")
    rate=24000
    for index in range(task.cursor,len(parts)):
        emit("stage",label=f"合成语音 · 第 {index+1} / {len(parts)} 段")
        source=work/"input.txt"
        source.write_text(parts[index].replace("[[","［［"),encoding="utf-8")
        apple=voice.startswith("apple:")
        original=work/("sound.caf" if apple else "sound.aiff")
        wav=work/"speech.wav"
        original.unlink(missing_ok=True)
        wav.unlink(missing_ok=True)
        cmd=([engine.root/"bin/voice-worker",voice[6:],str(args["rate"]),source,original] if apple
             else ["/usr/bin/say","-v",voice,"-r",str(args["rate"]),"-f",str(source),"-o",str(original)])
        engine._call(task,cmd,100,"系统语音不可用，请在 macOS 辅助功能中检查对应的本地声音。")
        engine._convert(task,original,wav,rate)
        with wave.open(str(wav),"rb") as src:
            if (src.getnchannels(),src.getsampwidth(),src.getframerate())!=(1,2,rate):
                raise RunError("系统音频格式异常。")
            raw=src.readframes(src.getnframes())
        piece=Path(cp.name)/f"{index}.pcm"
        tmp=piece.with_suffix(".pending")
        tmp.write_bytes(raw)
        tmp.replace(piece)
        if task.record:
            task.record.seal(piece.name)
        if args.get("stream"):
            if index:
                cp.offset=audio_packets(emit,bytes(2*(rate//8)),rate,cp.offset)
            cp.offset=audio_packets(emit,raw,rate,cp.offset)
            cp.seconds=round(cp.offset/rate,3)
        task.pieces.append((rate,0))
        task.cursor+=1
        emit("stage",committed=True,cursor=task.cursor,label=f"已合成 {task.cursor} / {len(parts)} 段")
    data=(dict(duration=cp.seconds) if args.get("direct") else
          export_wav(task, Path(cp.name),rate,work,engine.temp/(task.id+".wav")))
    return dict(**data,voice=voice,model=system,sampleRate=rate,segmentsCount=len(parts),resumed=task.resumed)
