// Built only with UI_CHECKS. Uses synthetic WAVs and a muted AVAudioEngine.
import AppKit
import WebKit

extension UICheck {
    // Warm single-turn controls and same-workload queue / yield comparisons.
    func checkConversations() async throws {
        try await expect("!profile.current && profile.sample?.tps>0")
        try await perform("go('chat');profile.first=false;chat.selected=starter;window.backgroundPrompt='List all whole numbers from one through one thousand, one number per line.';window.refs={}")
        for language in ["zh","en"] {
            let prompt = language == "zh" ? "中国的首都是哪里？" : "What is the capital of France?"
            try await perform("window.wav=submit('tts',{model:voiceMac,text:'\(prompt)',voice:'auto',rate:168})")
            try await expect("wav.status==='done'")
            try await perform("post('checkInput',{id:wav.id})")
            try await expect("$('toast').textContent==='QA input ready'")
            for i in 1...3 {
                for mode in ["solo","queue","yield"] {
                    try await perform("newChat();chat.selected=starter;window.other=null;window.bgStart=performance.now();window.bgEnd=0;window.startCount=jobs.length")
                    if mode != "solo" {
                        try await perform("window.other=submit('chat',{model:starter,messages:[{role:'user',content:backgroundPrompt}],maxTokens:1024,temperature:0});let timer=setInterval(()=>{if(!running(other)){bgEnd=performance.now();clearInterval(timer);}},10)")
                        try await expect("other.text.length>0 && running(other)")
                        if mode == "yield" {
                            try await perform("actions.asideChat({dataset:{id:other.id}})")
                        }
                    }
                    try await perform("beginTalk();window.utterance=turn")
                    try await expect("holding && recording")
                    try await perform("releaseTalk()")
                    try await expect("utterance.answer && jobs.some(t=>t.direct && t.requestedAt>utterance.released && t.live?.firstSignalMs>0)",tries:220)
                    try await expect("!other || (other.status==='done' && bgEnd)",tries:180)
                    try await expect("!turn && !reading && utterance.answer.status==='done'",tries:600)
                    if mode == "yield" { try await expect("other.resumed===1 && !utterance.answer.cold && !other.cold") }
                    if mode == "queue" { try await expect("!other.resumed") }
                    if mode != "solo" {
                        try await perform("if(!refs.answer)refs.answer=other.text")
                        try await expect("other.text===refs.answer")
                    }
                    let metrics = try await js("""
                        const packets=jobs.filter(t=>t.direct && t.requestedAt>utterance.released).reverse();
                        const start=packets[0];
                        return JSON.stringify({heard:utterance.asr.text,answer:utterance.answer.text.slice(0,85),
                            onset:Math.round(start.requestedAt-utterance.released)+start.live.firstSignalMs,
                            cold:utterance.answer.cold,totalParts:packets.length,
                            stalls:packets.reduce((n,t)=>n+t.live.stalls,0),
                            drained:packets.every(t=>t.live.phase==='drained'),
                            background:other?Math.round(bgEnd-bgStart):null,
                            restored:other?.resumed??0,tokens:other?.tokens??0});
                        """)
                    try await expect("jobs.filter(t=>t.direct && t.requestedAt>utterance.released).every(t=>t.live.phase==='drained')")
                    print("VOICE_TRIAL",language,i,mode,metrics)
                    fflush(stdout)
                }
            }
        }
    }

    func checkWorkspace() async throws {
        try await expect("!profile.current && voiceLoaded && voiceBook.apple.length>0 && profile.sample?.tps>0",tries:170)
        try await perform("go('models')")
        try await expect("models.filter(m=>m.publisher).length>=50 && models.every(m=>!!vendorInfo(m.id)?.vendor) && document.querySelectorAll('[data-policy]').length===3")
        try await perform("document.querySelector('[data-policy=speed]').click()")
        try await expect("state.preference==='speed' && document.querySelector('[data-policy=speed]').ariaPressed==='true'")
        try await perform("$('conserve').click()")
        try await expect("state.conserve && document.querySelector('[data-policy=quality]').disabled")
        try await perform("$('conserve').click()")
        try await expect("!state.conserve")
        try await perform("document.querySelector('[data-policy=quality]').click()")
        try await expect("state.preference==='quality'")
        try await perform("$('modelQuery').focus();$('modelQuery').value='DeepSeek';$('modelQuery').dispatchEvent(new Event('input'))")
        try await expect("document.querySelectorAll('.providerName').length===6 && document.activeElement.id==='modelQuery'")
        try await perform("document.querySelector('.providerName').click()")
        try await expect("$('dialog').innerText.includes('mlx-community') && document.querySelectorAll('.assetList [data-ref]').length>1")
        try await snap("provider")
        try await perform("$('dialog').close();$('modelQuery').value='';$('modelQuery').dispatchEvent(new Event('input'))")
        try await choose("support","link")
        try await expect("document.querySelectorAll('.providerName').length===1 && !!document.querySelector('.providerName[data-id=sense]') && !document.querySelector('.downloadRow [data-action=download]')")
        try await snap("links")
        try await choose("support","")
        try await choose("vendor","Hexgrad")
        try await expect("document.querySelectorAll('.providerName').length===1")
        try await perform("document.querySelector('[data-action=scenes]').click()")
        try await expect("$('scene').value==='talk' && document.querySelector('[data-action=applyScene]') && !$('scene-chat').disabled")
        try await snap("scene")
        try await perform("document.querySelector('[data-action=applyScene]').click()")
        try await expect("route==='chat' && chat.selected===starter && current('chat',true)==='auto' && !!$('pushTalk')")
        try await perform("go('tts')")
        try await expect("$('voice').options.length>5 && $('presetChoice').options.length===1")
        try await choose("voiceLanguage","zh")
        try await expect("$('voice').options.length===1+voiceBook.apple.filter(x=>x.language.startsWith('zh')).length")
        try await snap("system-voices")
        try await perform("let v=voiceBook.apple.find(x=>x.language==='zh-CN' && /tingting/i.test(x.voice));$('voice').value=v.voice;$('voice').dispatchEvent(new Event('change'));$('script').value='保留原始文稿';$('script').dispatchEvent(new Event('input'));document.querySelector('[data-action=saveVoice]').click()")
        try await expect("$('dialog').open && !$('voiceShare').checked")
        try await perform("$('voiceName').value='我的旁白';$('voiceName').dispatchEvent(new Event('input'));document.querySelector('[data-action=confirmVoice]').click()")
        try await expect("pickedVoice && voiceBy(pickedVoice).name==='我的旁白' && !voiceBy(pickedVoice).shared && sharedVoices().length===0")
        try await perform("window.qaID=pickedVoice;manageVoices();document.querySelector('[data-share]').click()")
        try await expect("voiceBy(qaID).shared && sharedVoices().length===1")
        try await snap("my-voices")
        try await perform("$('dialog').close();go('api')")
        try await choose("apiVoiceFilter","macos-speech")
        try await choose("apiPreset",try await js("return qaID"))
        try await choose("voiceFormat","pcm")
        try await expect("voiceCurl().includes(qaID) && voiceCurl().includes('pcm') && voiceCurl(true).includes('/audio/voices?model=macos-speech') && !apiState.enabled")
        try await perform("$('followPrecision').click();$('apiPreset').scrollIntoView({block:'center'})")
        try await expect("state.followPrecision")
        try await snap("preset-api")
        try await perform("go('tts');document.querySelector('[data-action=tryVoice]').click()")
        try await expect("jobs[0]?.direct && jobs[0]?.live?.firstSignalMs>0",tries:120)
        try await perform("stopReading()")
        try await expect("!reading && speech.text==='保留原始文稿'")
        if try await js("return usable(voiceKokoro)")=="true" {
            try await choose("ttsModel","kokoro-82m")
            try await expect("!pickedVoice && $('voice').options.length===11 && !$('voiceLite')")
            try await choose("voice","zf_xiaobei")
            try await snap("kokoro")
            try await perform("document.querySelector('[data-action=compareVoices]').click()")
            try await expect("reading?.comparing && jobs[0].live?.firstSignalMs>0 && reading.queue.length===7",tries:140)
            try await expect("reading?.comparing && jobs[0].live?.firstSignalMs>0 && reading.queue.length===6 && jobs[1].live.phase==='drained'",tries:110)
            try await perform("document.querySelector('[data-action=tryVoice]').click()")
            try await expect("!reading && !turn && speech.text==='保留原始文稿'")
            try await choose("presetChoice",try await js("return qaID"))
            try await expect("pickedVoice===qaID && current('tts')===voiceMac && $('voice').value.startsWith('apple:')")
        }
        if try await js("return usable(voiceQwen)")=="true" {
            try await choose("ttsModel","qwen3-tts-06-4bit")
            try await expect("!pickedVoice && $('voice').options.length===10 && !$('voiceLite') && !$('rate') && !$('instructions')")
            try await choose("voice","eric")
            try await snap("qwen-voice")
            try await perform("document.querySelector('[data-action=compareVoices]').click()")
            try await expect("reading?.comparing && reading.queue.length===4")
            try await expect("jobs[0]?.direct && jobs[0]?.live?.firstSignalMs>0",tries:220)
            try await perform("stopReading()")
            try await expect("!reading && speech.text==='保留原始文稿'")
            try await choose("presetChoice",try await js("return qaID"))
            try await expect("pickedVoice===qaID && current('tts')===voiceMac")
        }
        try await checkHandoff()
        try await checkAudioTurn()
        try await perform("go('models');actions.resetFilters()")
        try await clickToolbar("memory")
        try await expect("$('dialog').open && $('dialog').innerText.includes('暂停并保留进度')")
        try await perform("document.querySelector('[data-action=idleOnly]').click()")
        try await expect("state.receipt?.cause==='idleOnly' && !state.warm && !state.paused")
        try await perform("pause();document.querySelector('[data-action=holdQueue]').click()")
        try await expect("state.paused && state.suspended")
        try await clickToolbar("memory")
        try await expect("!state.paused && !state.suspended")
        let previous=view.window?.appearance
        view.window?.appearance=NSAppearance(named:.darkAqua)
        try await snap("catalog-dark")
        view.window?.appearance=previous
        view.window?.setContentSize(NSSize(width:910,height:664))
        try await snap("catalog-small")
        try await expect("Array.from(document.querySelectorAll('.modelUnit')).every(el=>el.scrollWidth<=el.clientWidth+1)")
        try await perform("go('tts')")
        try await snap("presets-small")
        try await perform("go('chat')")
        try await snap("chat-small")
        print("WORKSPACE PASS")
    }

    func checkHandoff() async throws {
        try await perform("go('chat');chat.draft='不要覆盖';window.original=chat;handoff('参考。'.repeat(6000)+'最终决定周四上线','chat','转写结果')")
        try await expect("$('dialog').open && !!$('part') && original.draft==='不要覆盖'")
        try await perform("$('part').selectedIndex=$('part').options.length-1;$('part').dispatchEvent(new Event('change'))")
        try await expect("$('excerpt').innerText.endsWith('最终决定周四上线') && !document.querySelector('[data-action=appendDraft]').disabled")
        try await snap("long-selection")
        try await perform("document.querySelector('[data-action=takeDraft]').click()")
        try await expect("chat!==original && original.draft==='不要覆盖' && chat.draft.endsWith('最终决定周四上线')")
        try await perform("handoff('多段。'.repeat(2200)+'最终决定周四上线','tts','对话回答')")
        try await expect("$('dialog').open && !!$('part') && speech.text==='保留原始文稿'")
        try await perform("$('dialog').close();film.task={frames:Array.from({length:50},(_,i)=>({timeMs:5000*i,text:'背景'.repeat(60),tags:[]}))};film.voice={segments:[{from:250000,text:'最终决定周四上线'}]};movieToChat()")
        try await choose("subset","captions")
        try await expect("$('excerpt').innerText.includes('最终决定周四上线') && !$('excerpt').innerText.includes('背景')")
        try await perform("document.querySelector('[data-action=appendDraft]').click()")
        try await expect("chat.draft.includes('最终决定周四上线') && chat.draft.includes('字幕') && speech.text==='保留原始文稿'")
        print("HANDOFF PASS")
    }

    func checkAudioTurn() async throws {
        try await perform("window.draftChat=chat;window.beforeTalk=chat.draft;window.wav=submit('tts',{model:voiceMac,text:'中国的首都是哪里？',voice:'Tingting',rate:168});clearVoice();speech.voice='auto'")
        try await expect("wav.status==='done'")
        // The QA-only capture source is a registered local WAV. The buttons,
        // recording events, ASR, scheduler, chat and audio graph are real.
        try await perform("post('checkInput',{id:wav.id})")
        try await expect("$('toast').textContent==='QA input ready'")
        try await perform("$('pushTalk').dispatchEvent(new KeyboardEvent('keydown',{key:' '}));window.qaTurn=turn")
        try await expect("holding && recording && !requesting")
        try await perform("$('pushTalk').dispatchEvent(new KeyboardEvent('keyup',{key:' '}))")
        try await expect("qaTurn.answer?.status==='done' && qaTurn.answer.text.includes('北京') && jobs.some(j=>j.direct && j.requestedAt>qaTurn.released && j.live?.firstSignalMs>0)",tries:220)
        try await expect("chat!==draftChat && draftChat.draft===beforeTalk && speech.text==='保留原始文稿'")
        print("SPOKEN_FIRST_SIGNAL_MS",try await js("let t=jobs.filter(j=>j.direct && j.requestedAt>qaTurn.released).at(-1);return Math.round(t.requestedAt-qaTurn.released)+t.live.firstSignalMs"))
        try await snap("spoken")
        try await perform("beginTalk()")
        try await expect("!!recording && holding && !reading && turn!==qaTurn")
        try await perform("releaseTalk(true)")
        try await expect("!recording && !reading && !turn")
        try await perform("document.querySelector('[data-action=readReply]').click()")
        try await expect("reading && jobs[0].direct && jobs[0].live?.firstSignalMs>0")
        try await clickToolbar("stop")
        try await expect("!reading && !turn && speech.text==='保留原始文稿' && route==='chat'")
        try await perform("window.countBefore=jobs.length;speakDirect('您好。'.repeat(1800))")
        try await expect("reading.queue.length>0")
        try await perform("cancelTurn()")
        try await sleep(500)
        try await expect("!reading && jobs.length===countBefore+1")
        print("INTERRUPT PASS")
    }
}
