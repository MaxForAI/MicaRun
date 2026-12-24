// Only compiled into a local test build, never shipped.
import AppKit
import WebKit

@MainActor
final class UICheck {
    let view: WKWebView
    let output: URL
    private(set) var libraryLock:Int32 = -1

    init(view:WKWebView, output:URL) {
        self.view=view
        self.output=output
        let env=ProcessInfo.processInfo.environment
        if env["MICARUN_TEST_RECOVERY"]=="1", env["MICARUN_RECOVERY_PHASE"]=="library" {
            let data=output.appendingPathComponent("QA-data",isDirectory:true)
            try? FileManager.default.createDirectory(at:data,withIntermediateDirectories:true)
            libraryLock=Darwin.open(data.path,O_RDONLY|O_DIRECTORY|O_CLOEXEC)
            if libraryLock >= 0, flock(libraryLock,LOCK_EX|LOCK_NB) != 0 { releaseTestLibrary() }
        }
    }

    func releaseTestLibrary() {
        if libraryLock >= 0 { Darwin.close(libraryLock); libraryLock = -1 }
    }

    func sleep(_ ms:Int = 250) async throws {
        try await Task.sleep(nanoseconds:UInt64(ms)*1_000_000)
    }
    func js(_ code:String) async throws -> String {
        do {
            let reply = try await view.evaluateJavaScript("String((()=>{" + code + "})())")
            return reply as? String ?? ""
        } catch {
            let detail = (error as NSError).userInfo["WKJavaScriptExceptionMessage"] ?? error.localizedDescription
            throw NSError(domain:"JS failed",code:1,userInfo:[NSLocalizedDescriptionKey:"\(code.prefix(160)) · \(detail)"])
        }
    }

    func perform(_ action:String) async throws {
        _ = try await js(action)
        try await sleep(150)
    }

    func expect(_ expression:String, tries:Int = 90) async throws {
        for _ in 0..<tries {
            if try await js("return !!(\(expression))") == "true" { return }
            try await sleep(200)
        }
        let info = try await js("return document.body.innerText.slice(-490)")
        throw NSError(domain:"Check failed",code:1,userInfo:[NSLocalizedDescriptionKey:expression + " :: " + info])
    }

    func snap(_ name:String) async throws {
        try await sleep()
        let image = try await view.takeSnapshot(configuration:nil)
        let data = NSBitmapImageRep(data:image.tiffRepresentation!)!.representation(using:.png,properties:[:])!
        try data.write(to:output.appendingPathComponent(name+".png"))
        print("UI", name)
    }

    func checkNine() async throws {
        try await perform("document.querySelector('[data-action=importModel]').click()")
        try await expect("state.installed.includes('qwen35-9b-8bit') && $('precision-qwen35-9b-8bit').value==='auto4' && !state.precisionLibrary['qwen35-9b-8bit'].versions['4'] && !$('toast').classList.contains('show')",tries:1300)
        try await perform("let x=$('precision-qwen35-9b-8bit');x.value='auto';x.dispatchEvent(new Event('change'))")
        try await expect("$('precision-qwen35-9b-8bit').value==='auto' && !$('toast').classList.contains('show')")
        try await perform("let x=$('precision-qwen35-9b-8bit');x.value='auto4';x.dispatchEvent(new Event('change'))")
        try await expect("$('dialog').open && $('dialog').innerText.includes('最多新增磁盘空间')")
        try await snap("allow-9b")
        try await perform("document.querySelector('[data-action=allowDemand]').click()")
        try await expect("$('precision-qwen35-9b-8bit').value==='auto4' && !$('toast').classList.contains('show')")
        try await perform("let x=$('precision-qwen35-9b-8bit');x.value='4';x.dispatchEvent(new Event('change'))")
        try await expect("$('dialog').open && $('dialog').innerText.includes('生成 4 位副本')")
        try await snap("quantize-9b")
        try await perform("document.querySelector('[data-action=createPrecision]').click()")
        try await expect("state.installed.includes('qwen35-9b-8bit') && document.querySelector('[data-progress=qwen35-9b-8bit]')",tries:1300)
        try await expect("document.querySelector('[data-progress=qwen35-9b-8bit] .track i')?.style.width !== '0%' && !$('toast').classList.contains('show')")
        try await snap("quantizing-9b")
        try await expect("state.precisionLibrary['qwen35-9b-8bit'].versions['4']>0 && $('precision-qwen35-9b-8bit').value==='4' && !$('toast').classList.contains('show')",tries:1800)
        try await expect("$('precision-qwen35-9b-8bit').closest('.installedRow').querySelector('.modelName small').innerText.includes('副本 4 位 · 共 15.52 GB')")
        try await snap("models-9b")
        try await perform("document.querySelector('[data-action=modelInfo][data-id=qwen35-9b-8bit]').click()")
        try await expect("$('dialog').open && document.querySelector('[data-action=askDropPrecision][data-bits=\"4\"]')")
        try await snap("files-9b")
        try await perform("document.querySelector('[data-action=close]').click();document.querySelector('[data-action=use][data-id=qwen35-9b-8bit]').click()")
        try await expect("$('model').value==='qwen35-9b-8bit'")
        try await perform("let x=$('input');x.value='请只回答数字，9 乘以 7 等于多少？';x.dispatchEvent(new Event('input'));$('send').click()")
        try await expect("jobs[0].model==='qwen35-9b-8bit' && jobs[0].bits===4 && jobs[0].status==='done' && jobs[0].text.includes('63')",tries:900)
        try await snap("chat-9b")
        try await perform("go('models');let x=$('precision-qwen35-9b-8bit');x.value='auto';x.dispatchEvent(new Event('change'))")
        try await expect("state.precisionLibrary['qwen35-9b-8bit'].mode==='auto' && state.warmBits===4 && !$('toast').classList.contains('show')")
        try await snap("auto-loaded")
    }

    func removeNine() async throws {
        // The test build routes this operation to its private QA-data folder.
        try await perform("document.querySelector('[data-action=modelInfo][data-id=qwen35-9b-8bit]').click()")
        try await expect("$('dialog').open && $('dialog').querySelector('[data-action=remove]').disabled")
        try await perform("$('dialog').querySelector('[data-action=askDropPrecision]').click()")
        try await expect("$('dialog').innerText.includes('移除 4 位副本')")
        try await perform("$('dialog').querySelector('[data-action=dropPrecision]').click()")
        try await expect("!state.precisionLibrary['qwen35-9b-8bit'].versions['4'] && state.installed.includes('qwen35-9b-8bit')")
        try await perform("document.querySelector('[data-action=modelInfo][data-id=qwen35-9b-8bit]').click();$('dialog').querySelector('[data-action=remove]').click()")
        try await expect("$('dialog').innerText.includes('移除 Qwen3.5 9B')")
        try await perform("$('dialog').querySelector('[data-action=confirmRemove]').click()")
        try await expect("!state.installed.includes('qwen35-9b-8bit') && $('plan-qwen35-9b-8bit') && !state.workers.chat && !$('toast').classList.contains('show')")
        print("UI 9B copy and source removed from isolated storage")
    }

    func choose(_ field:String, _ value:String) async throws {
        try await perform("let item=$('\(field)');item.value='\(value)';item.dispatchEvent(new Event('change'))")
    }

    func checkPickers() async throws {
        try await perform("go('tts');document.querySelector('[data-action=example]').click()")
        try await expect("$('ttsModel').options.length===5 && $('ttsModel').value===voiceMac")
        try await choose("ttsModel","voxcpm2-4bit")
        try await expect("$('playback').value==='live' && $('playback').options.length===3")
        try await expect("$('instructions') && !$('voice') && !$('rate') && $('script').value.includes('MicaRun') && document.querySelector('[data-action=speak]').disabled")
        try await perform("let i=$('instructions');i.value='声音自然，语速稍慢';i.dispatchEvent(new Event('input'))")
        try await snap("switch-vox")
        try await choose("ttsModel","fish-s2-pro-8bit")
        try await expect("$('instructions').value==='' && $('rate') && $('script').value.includes('MicaRun')")
        try await perform("document.querySelector('.pendingModel [data-action=download]').click()")
        try await expect("$('dialog').open && $('dialog').innerText.includes('商用') && $('dialog').querySelector('[data-action=importModel]') && $('dialog').querySelector('[data-action=fishLicense]') && $('dialog').innerText.includes('6.73 GB') && $('installMode').disabled && $('beginInstall').innerText==='开始下载'")
        try await snap("switch-fish")
        try await perform("$('dialog').querySelector('[data-action=close]').click()")
        try await choose("ttsModel","voxcpm2-4bit")
        try await expect("$('instructions').value.includes('自然') && !storeState.transfer")
        try await perform("go('models');document.querySelector('[data-action=goTts]').click()")
        try await expect("$('ttsModel').value===voiceMac && $('voice') && !document.querySelector('.pendingModel')")
        try await perform("go('asr')")
        try await choose("asrModel","whisper-tiny")
        try await expect("$('asrModel').options.length===4 && document.querySelector('.pendingModel [data-id=whisper-tiny]')")
        try await perform("go('video')")
        try await expect("$('videoAsrModel').value==='whisper-base' && $('videoModel').options.length===2")
        try await choose("videoAsrModel","whisper-small")
        try await expect("current('asr')==='whisper-tiny' && current('videoAsr')==='whisper-small'")
        try await choose("videoAsrModel","whisper-base")
        try await perform("go('asr')")
        try await choose("asrModel","whisper-base")
        try await perform("go('generate');document.querySelector('[data-action=scene]').click()")
        try await choose("generateModel","fastwan-2-1-1-3b")
        try await expect("motionParams().model==='fastwan-2-1-1-3b' && !motionParams().adaptive && document.querySelector('.tailSetting').hidden && $('motionText').value.includes('oast')")
        try await snap("switch-fastwan")
        try await choose("generateModel","fastmetal-1-3b-qad")
        try await perform("go('api')")
        try await expect("document.querySelectorAll('.apiEndpoints select').length===6 && $('api-ttsModel').value===voiceMac")
        try await choose("api-ttsModel","voxcpm2-4bit")
        try await expect("$('dialog').open && $('beginInstall').innerText.includes('API 默认') && $('dialog').querySelector('[data-action=importModel]').dataset.apiSlot==='tts' && current('tts',true)===voiceMac")
        try await perform("$('dialog').querySelector('[data-action=close]').click()")
        try await expect("!apiInstall && !storeState.transfer && current('tts',true)===voiceMac")
        try await choose("api-videoModel","apple-vision-v2")
        try await expect("state.routes['api:video']==='apple-vision-v2' && apiExample().includes('model=apple-vision-v2') && apiExample().includes(usable('whisper-base')?'audio_model=whisper-base':'audio=false') && current('video')==='apple-vision'")
        try await choose("api-videoModel","apple-vision")
        try await choose("api-chatModel",try await js("return starter"))
        try await expect("apiExample().includes(starter) && current('chat')==='auto' && state.routes['api:chat']===starter")
        try await choose("api-chatModel","auto")
        try await perform("go('chat')")
        print("UI model pickers, download prompts and independent API defaults verified")
    }

    func checkAPIImport(_ path:String) async throws {
        let model=URL(fileURLWithPath:path).lastPathComponent
        let slot:String
        switch model {
        case "voxcpm2-4bit", "fish-s2-pro-8bit": slot="tts"
        case "whisper-tiny", "whisper-small", "whisper-large-v3-turbo-q5": slot="videoAsr"
        case "fastwan-2-1-1-3b": slot="generate"
        default: throw CocoaError(.fileReadUnsupportedScheme)
        }
        try await expect("!profile.current && profile.sample?.tps>0",tries:200)
        try await perform("go('api')")
        try await choose("api-\(slot)Model",model)
        try await expect("$('dialog').open && !usable('\(model)') && !storeState.transfer && current('\(slot)',true)===defaults['\(slot)']")
        try await snap("api-import")
        try await perform("$('dialog').querySelector('[data-action=importModel]').click()")
        try await expect("usable('\(model)') && state.routes['api:\(slot)']==='\(model)' && !apiInstall && !storeState.transfer", tries:1200)
        try await expect("apiExample().includes('\(model)') && !apiState.enabled && current('\(slot)')===defaults['\(slot)'] && current('asr',true)==='whisper-base'")
        try await snap("api-imported")
        print("UI verified import from API settings", model)
    }

    func checkVoiceQueue() async throws {
        try await perform("post('checkWarning');go('tts')")
        try await expect("state.pressure==='warning' && (usable(voiceFish) || usable(voiceVox))")
        let model = try await js("return usable(voiceFish) ? voiceFish : voiceVox")
        try await choose("ttsModel",model)
        try await perform("document.querySelector('[data-action=example]').click()")
        try await expect("$('speechStatus').innerText.includes('可切换到系统语音')")
        try await perform("document.querySelector('[data-action=speak]').click()")
        try await expect("$('ttsModel').disabled && !state.workers.tts && $('speechStatus').innerText.includes('等待语音模型加载空间') && windowInfo.status==='排队中'")
        try await expect("$('speechStatus').innerText.includes('已排队') && $('speechStatus').innerText.includes('等待语音模型加载空间')")
        try await snap("speech-queued")
        try await perform("document.querySelector('#speakActions [data-action=cancel]').click()")
        try await expect("speech.task.status==='cancelled' && !$('ttsModel').disabled && !state.workers.tts")
        try await choose("ttsModel","macos-speech")
        try await expect("$('script').value.includes('MicaRun') && !$('speechStatus').innerText")
        try await perform("document.querySelector('[data-action=speak]').click()")
        try await expect("speech.task?.status==='done' && speech.task.model===voiceMac && !state.workers.tts")
        try await snap("speech-after-cancel")
        print("UI pressure warning, cancellation, preserved script and manual switch verified")
    }

    func checkLiveSpeech() async throws {
        try await expect("!profile.current && profile.sample?.tps>0",tries:250)
        try await perform("post('settings',{idle:30});go('tts')")
        try await expect("state.idle===30")
        var checked = 0
        func record(_ name:String) async throws {
            let data = try await js("return JSON.stringify({id:speech.task.model,live:speech.task.live,timing:speech.task.timing,duration:speech.task.duration,totalMs:speech.task.elapsedMs,resumed:speech.task.resumed,pressure:state.pressure,resident:state.warmVoice===speech.task.model})")
            print("UI speech measured", name, data)
            try data.write(to:output.appendingPathComponent(name+".json"), atomically:true, encoding:.utf8)
        }
        for id in ["voxcpm2-4bit","fish-s2-pro-8bit"] {
            if try await js("return usable('\(id)')") != "true" { continue }
            checked += 1
            try await expect("state.pressure==='normal'",tries:1500)
            try await choose("ttsModel",id)
            try await expect("current('tts')==='\(id)' && $('playback') && $('instructions') && !$('voiceLite').checked")
            try await choose("playback","live")
            try await expect("""
                speechWaiting({requeuedAt:performance.now()-5000},
                    {stage:'等待内存稳定',audioSeconds:3.25,resumed:2}).includes('已保留 3.3 秒音频 · 已等 5 秒 · 内存稳定后自动继续') &&
                speechTiming({resumed:2,timing:{queueMs:5000,preparationMs:2000,generationMs:9000},duration:8})
                    .includes('累计启动与加载 2.00 秒')
                """)
            try await perform("""
                let a=$('script');a.value='你好，今天天气很好，我们一起去公园散步。';a.dispatchEvent(new Event('input'));
                let i=$('instructions');i.value='自然、清晰的普通话';i.dispatchEvent(new Event('input'));
                document.querySelector('[data-action=speak]').click()
                """)
            try await expect("speech.task.stream && running(speech.task) && $('playback').disabled && $('voiceLite').disabled && $('ttsModel').disabled")
            try await expect("speech.task?.live?.firstRenderMs>0 && running(speech.task) && document.querySelector('[data-action=stopLive]')",tries:400)
            try await expect("$('speechStatus')?.innerText.includes('秒音频')",tries:20)
            try await snap("speech-playing-"+id)
            try await expect("!running(speech.task)",tries:1500)
            try await expect("speech.task.status==='done' && !speech.task.path && speech.task.live.firstRenderMs<speech.task.elapsedMs",tries:20)
            try await expect("speech.task.live.phase==='drained' && speech.task.live.firstSignalMs>0 && speech.task.live.firstSignalMs<speech.task.elapsedMs",tries:180)
            try await expect("Math.abs(speech.task.live.received/speech.task.sampleRate-speech.task.duration)<0.001 && document.querySelector('.speechTimes') && $('speechDetail')")
            try await record("play-"+id)
            try await snap("speech-complete-"+id)
            try await perform("$('speechDetail').open=true;$('speechDetail').scrollIntoView({block:'nearest'})")
            try await expect("""
                state.warmVoice==='\(id)' ? $('speechResidency').innerText.includes('模型可复用') :
                (!state.workers.tts && state.receipt?.cause==='pressure' &&
                /释放|未驻留/.test($('speechResidency').innerText))
                """)
            try await snap("speech-timing-"+id)
            try await perform("document.querySelector('[data-action=export]').click()")
            let wav = try Data(contentsOf:output.appendingPathComponent("MicaRun.wav"))
            guard wav.count>4000 && wav.prefix(4)==Data("RIFF".utf8) else { throw CocoaError(.fileReadCorruptFile) }

            // Stopping playback alone must not lose the final export.
            try await expect("state.pressure==='normal'",tries:1500)
            try await perform("document.querySelector('[data-action=speak]').click()")
            try await expect("speech.task?.live?.firstRenderMs>0 && running(speech.task)",tries:400)
            try await perform("document.querySelector('[data-action=stopLive]').click()")
            try await expect("speech.task.live.phase==='stopped' && !document.querySelector('[data-action=stopLive]')")
            try await expect("speech.task.status==='done' && speech.task.timing.verifiedCache && (speech.task.timing.warm || state.receipt?.cause==='pressure') && speech.task.live.phase==='stopped'",tries:900)
            try await perform("document.querySelector('[data-action=export]').click()")
            let second = try Data(contentsOf:output.appendingPathComponent("MicaRun.wav"))
            guard second == wav else { throw CocoaError(.fileReadCorruptFile) }

            // Smooth mode can wait longer before starting. Capture that trade-off.
            try await expect("state.pressure==='normal'",tries:1500)
            try await choose("playback","smooth")
            try await perform("document.querySelector('[data-action=speak]').click()")
            try await expect("speech.task.status==='done' && speech.task.timing.verifiedCache && (speech.task.timing.warm || state.receipt?.cause==='pressure') && speech.task.live.phase==='drained' && speech.task.live.firstSignalMs>0",tries:1500)
            try await expect("Math.abs(speech.task.live.received/speech.task.sampleRate-speech.task.duration)<0.001")
            try await record("smooth-"+id)
            try await perform("document.querySelector('[data-action=export]').click()")
            let smooth = try Data(contentsOf:output.appendingPathComponent("MicaRun.wav"))
            guard smooth == wav else { throw CocoaError(.fileReadCorruptFile) }

            // Starting another task and cancelling must also release the worker.
            try await expect("state.pressure==='normal'",tries:1500)
            try await perform("document.querySelector('[data-action=speak]').click()")
            try await expect("running(speech.task) && speech.task.live?.phase==='buffering'",tries:250)
            try await perform("document.querySelector('#speakActions [data-action=cancel]').click()")
            try await expect("speech.task.status==='cancelled' && speech.task.live.phase==='stopped' && !state.workers.tts && !$('playback').disabled",tries:90)
            try await choose("playback","wav")
            try await expect("state.pressure==='normal'",tries:1500)
            try await perform("document.querySelector('[data-action=speak]').click()")
            try await expect("speech.task.status==='done' && !speech.task.stream && !speech.task.live && !state.workers.tts",tries:1500)
            // This must affect actual inference and preserve the full output.
            try await expect("state.pressure==='normal'",tries:1500)
            try await choose("playback","live")
            try await perform("$('voiceLite').click()")
            try await expect("speech.lightweight['\(id)'] && $('voiceHint').textContent.includes('音色')")
            try await perform("document.querySelector('[data-action=speak]').click()")
            try await expect("speech.task.status==='done' && speech.task.timing.lightweight && speech.task.live?.phase==='drained' && speech.task.live.firstSignalMs>0",tries:1500)
            try await expect("document.querySelector('.speechTimes').innerText.includes('轻量') && Math.abs(speech.task.live.received/speech.task.sampleRate-speech.task.duration)<0.001")
            if id == "fish-s2-pro-8bit" { try await expect("speech.task.timing.conversionMs>0") }
            try await record("light-"+id)
            try await perform("$('speechDetail').open=true;$('speechDetail').scrollIntoView({block:'nearest'})")
            try await snap("speech-light-"+id)
            try await perform("document.querySelector('[data-action=export]').click()")
            let light = try Data(contentsOf:output.appendingPathComponent("MicaRun.wav"))
            guard light.count>4000 && light.prefix(4)==Data("RIFF".utf8) && light != wav else { throw CocoaError(.fileReadCorruptFile) }
            try await perform("go('api')")
            try await choose("api-ttsModel",id)
            try await choose("speechFormat","pcm")
            try await expect("apiExample().includes('\(id)') && apiExample().includes('pcm') && apiExample().includes('--no-buffer')")
            try await expect("$('apiLite') && !$('apiLite').checked && !apiExample().includes('lightweight')")
            try await perform("$('apiLite').click()")
            try await expect("apiExample().includes('lightweight') && apiExample().includes('true')")
            try await perform("document.querySelector('.scroll').scrollTop=200")
            try await snap("speech-api-"+id)
            try await perform("$('apiLite').click()")
            try await perform("go('tts')")
        }
        guard checked>0 else { throw CocoaError(.fileNoSuchFile) }
        print("UI live speech, export, model reuse, stop, cancel, lightweight inference, WAV-only and PCM API verified")
    }

    func checkPacks() async throws {
        if ProcessInfo.processInfo.environment["MICARUN_TEST_STREAM"] != nil {
            try await checkLiveSpeech()
            return
        }
        if ProcessInfo.processInfo.environment["MICARUN_TEST_VOICE_QUEUE"] != nil {
            try await checkVoiceQueue()
            return
        }
        try await expect("!profile.current && profile.sample?.tps>0",tries:200)
        try await perform("post('settings',{idle:0});go('models')")
        try await snap("models-installed")
        if try await js("return usable('fastwan-2-1-1-3b')")=="true" {
            try await expect("state.pressure==='normal'",tries:1500)
            try await perform("go('generate')")
            try await choose("generateModel","fastwan-2-1-1-3b")
            try await choose("motionFormat","quick")
            try await perform("document.querySelector('[data-action=scene]').click();document.querySelector('[data-action=makeMovie]').click()")
            try await expect("motion.task?.params.model==='fastwan-2-1-1-3b' && motion.task.params.profile==='quick'",tries:15)
            try await expect("motion.task && !running(motion.task)",tries:1300)
            try await expect("motion.task.status==='done' && motion.task.model==='fastwan-2-1-1-3b' && motion.task.finalBits===16 && motion.task.frames===17",tries:15)
            try await expect("!motion.task.path && document.querySelector('.motionPlay img')?.naturalWidth>0")
            try await snap("movie-fastwan")
            try await perform("document.querySelector('[data-action=saveMovie]').click()")
            let movie = try Data(contentsOf:output.appendingPathComponent("MicaRun.mp4"))
            guard movie.count>8192 && movie[4..<8]==Data("ftyp".utf8) else {throw CocoaError(.fileReadCorruptFile)}
            try await perform("go('api')")
            try await choose("api-generateModel","fastwan-2-1-1-3b")
            try await expect("apiExample().includes('fastwan-2-1-1-3b') && state.routes['api:generate']==='fastwan-2-1-1-3b'")
        }
        for id in ["voxcpm2-4bit","fish-s2-pro-8bit"] {
            if try await js("return usable('\(id)')") != "true" { continue }
            try await expect("state.pressure==='normal'",tries:1500)
            try await perform("go('models');document.querySelector('[data-action=use][data-id=\(id)]').click()")
            try await expect("route==='tts' && $('ttsModel').value==='\(id)' && !$('voice') && $('instructions')")
            try await perform("let a=$('script');a.value='你好，今天天气很好，我们一起去公园散步。';a.dispatchEvent(new Event('input'));let i=$('instructions');i.value='轻松自然，语速适中';i.dispatchEvent(new Event('input'));document.querySelector('[data-action=speak]').click()")
            try await expect("state.tasks.some(t=>t.model==='\(id)' && t.running) && $('ttsModel').disabled",tries:120)
            try await expect("speech.task && !running(speech.task)",tries:1500)
            try await expect("speech.task.status==='done' && !state.workers.tts && $('ttsModel').disabled===false",tries:15)
            try await expect("speech.task.duration>1 && speech.task.model==='\(id)' && speech.task.peak>0 && !speech.task.path")
            try await snap("speech-"+id)
            try await perform("document.querySelector('[data-action=export]').click()")
            let wav = try Data(contentsOf:output.appendingPathComponent("MicaRun.wav"))
            guard wav.count>4000 && wav.prefix(4)==Data("RIFF".utf8) else { throw CocoaError(.fileReadCorruptFile) }
            try await perform("go('api')")
            try await choose("api-ttsModel",id)
            try await expect("apiExample().includes('\(id)') && state.routes['api:tts']==='\(id)'")
            try await perform("document.querySelector('.scroll').scrollTop=195")
            try await snap("api-"+id)
        }
        if try await js("return usable('whisper-tiny')")=="true" {
            if try await js("return !speech.task")=="true" {
                try await perform("go('tts');document.querySelector('[data-action=example]').click();document.querySelector('[data-action=speak]').click()")
                try await expect("speech.task?.status==='done'")
            }
            try await perform("go('asr')")
            try await choose("asrModel","whisper-tiny")
            try await perform("mica.receive({event:'file',id:speech.task.id,name:'本地语音.wav'});document.querySelector('[data-action=transcribe]').click()")
            try await expect("recognition.task?.status==='done' && recognition.task.model==='whisper-tiny'",tries:220)
            try await snap("recognition-tiny")
            try await perform("go('api')")
            try await choose("api-videoModel","apple-vision-v2")
            try await choose("api-videoAsrModel","whisper-tiny")
            try await expect("apiExample().includes('audio_model=whisper-tiny') && current('videoAsr')==='whisper-base' && current('asr',true)==='whisper-base'")
        }
        let apiVoice = try await js("return current('tts',true)")
        try await perform("go('tts')")
        try await choose("ttsModel","macos-speech")
        try await expect("current('tts',true)==='\(apiVoice)' && $('voice') && !$('instructions')")
        try await perform("go('api')")
        try await choose("exampleKind","tts")
        try await perform("document.querySelector('.scroll').scrollTop=180")
        try await snap("switch-api")
        print("UI optional engines verified")
    }

    func checkUpdates() async throws {
        try await perform("window.mica.receive({event:'showUpdates'})")
        try await expect("route==='settings' && $('releaseInfo') && $('updateSwitch') && software.version===version")
        if try await js("return software.automatic") == "false" {
            try await perform("$('updateSwitch').click()")
        }
        try await expect("$('updateSwitch').getAttribute('aria-checked')==='true'")
        try await perform("$('updateSwitch').click()")
        try await expect("!software.automatic && $('updateSwitch').getAttribute('aria-checked')==='false'")
        try await perform("document.querySelector('[data-action=checkUpdate]').click()")
        if ProcessInfo.processInfo.environment["MICARUN_TEST_GITHUB"] == "1" {
            try await expect("['current','ahead','available'].includes(software.phase) && !software.automatic && software.checked>0",tries:160)
        } else {
            try await expect("software.phase==='error' && !software.automatic && $('releaseInfo').innerText.includes('离线')")
        }
        try await perform("$('updateSwitch').click()")
        try await expect("software.automatic")
        try await snap("software-update")
        // Disable the real timer before simulating the phases. After a failed
        // check it can otherwise fire while an offline fixture is on screen.
        try await perform("$('updateSwitch').click()")
        try await expect("!software.automatic && software.phase!=='checking'")
        try await expect("!updateBusy()",tries:180)
        try await perform("window.mica.receive({...software,automatic:true,phase:'available',remote:'0.12.2',bytes:544000000,message:''})")
        try await expect("windowInfo.badge && $('releaseInfo').innerText.includes('更新并重启')")
        try await expect("!updateBusy()")
        try await snap("software-available")
        let previousSize = view.window!.contentView!.bounds.size
        let appearance = view.window?.appearance
        view.window?.setContentSize(NSSize(width:900,height:600))
        view.window?.appearance = NSAppearance(named:.darkAqua)
        try await expect("matchMedia('(prefers-color-scheme:dark)').matches && window.innerWidth<=900")
        try await expect("$('releaseInfo').scrollWidth<=$('releaseInfo').clientWidth && document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth")
        try await snap("software-compact")
        view.window?.setContentSize(previousSize)
        view.window?.appearance = appearance
        try await perform("chat.draft='unsaved';document.querySelector('[data-action=installUpdate]').click()")
        try await expect("$('dialog').open && $('dialog').innerText.includes('保存工作')")
        try await perform("$('dialog').querySelector('[data-action=close]').click()")
        try await expect("!$('dialog').open && chat.draft==='unsaved'")
        try await perform("window.mica.receive({...software,phase:'downloading',progress:37,cancellable:true})")
        try await expect("document.querySelector('#releaseInfo progress').value===37 && document.querySelector('[data-action=cancelUpdate]')")
        try await snap("software-download")
        try await perform("window.mica.receive({...software,phase:'waiting',message:'任务仍在进行，结束后可以重启更新。'})")
        try await expect("$('releaseInfo').innerText.includes('安装并重启') && windowInfo.badge==='待重启'")
        try await perform("window.mica.receive({...software,phase:'error',message:'暂时无法连接 GitHub。可以继续离线使用。',cancellable:false})")
        try await expect("!windowInfo.badge && document.querySelector('[data-action=checkUpdate]') && $('releaseInfo').innerText.includes('离线')")
        try await perform("post('setAutomaticUpdates',{enabled:true})")
    }

    // Two independent AppKit launches use a private QA library. Exercise the
    // actual toolbar, script bridge, quit path, task list and context restore.
    func checkRecovery() async throws {
        try await expect("!profile.current && voiceLoaded && ready && (!profile.first || profile.sample?.tps>0)",tries:160)
        let phase=ProcessInfo.processInfo.environment["MICARUN_RECOVERY_PHASE"]
        if phase=="save" {
            try await visit("settings")
            try await expect("state.keepTasks && $('keepTasks').checked")
            try await perform("$('keepTasks').click()")
            try await expect("state.keepTasks===false && !$('keepTasks').checked")
            try await perform("$('keepTasks').click()")
            try await expect("state.keepTasks===true")
            try await visit("chat")
            try await perform("""
                const user='List all whole numbers from one through one thousand, one number per line.';
                const task=submit('chat',{messages:[{role:'user',content:user}],model:starter,maxTokens:2048,temperature:0});
                chat.history.push({role:'user',text:user},{role:'assistant',task});
                drawHistory();
                """)
            try await expect("activeChat()?.text?.length>20")
            try await perform("""
                speech.task=submit('tts',{model:voiceMac,text:'We will meet tomorrow at the public library. '.repeat(80),voice:'Samantha',rate:190},{requestedAt:performance.now()});
                """)
            try await expect("state.tasks.some(t=>t.kind==='tts' && t.cursor>0)")
            try await perform("post('suspend')")
            try await expect("state.suspended && state.tasks.length===2 && state.tasks.every(t=>t.recoverable&&!t.running)")
            try await visit("queue")
            try await expect("document.querySelectorAll('#joblist .field').length===2")
        } else if phase=="restore" {
            try await expect("savedWork.length===2 && !state.tasks.length && !!document.querySelector('[data-action=showSaved]')")
            try await perform("document.querySelector('[data-action=showSaved]').click()")
            try await expect("route==='queue' && document.querySelectorAll('[data-action=openSaved]').length===2")
            try await snap("recovery-list")
            try await captureApp("recovery")
            try await perform("""
                const entry=savedWork.find(t=>t.kind==='tts');
                Array.from(document.querySelectorAll('[data-action=deleteSaved]')).find(b=>b.dataset.key===entry.key).click()
                """)
            try await expect("$('dialog').open")
            try await perform("document.querySelector('[data-action=confirmDeleteSaved]').click()")
            try await expect("savedWork.length===1 && savedWork[0].kind==='chat' && savedWork[0].cursor>0")
            try await perform("document.querySelector('[data-action=openSaved]').click()")
            try await expect("!savedWork.length && route==='chat' && chat.history.length===2 && chat.history[1].task.text.length>0")
            try await expect("chat.history[1].task.status==='done' && chat.history[1].task.resumed && !state.tasks.length", tries:220)
            try await expect("!$('recoveryHint').innerText && $('messages').innerText.includes('one thousand')")
            try await visit("models")
            try await expect("!!$('precision-'+starter) && !!document.querySelector('[data-action=importMLX]')")
            try await snap("precision-library")
            try await captureApp("calibration")
            if ProcessInfo.processInfo.environment["MICARUN_TEST_MLX_FOLDER"] != nil {
                try await perform("document.querySelector('[data-action=importMLX]').click()")
                try await expect("models.some(m=>m.imported && state.installed.includes(m.id))",tries:260)
                try await perform("""
                    const model=models.find(m=>m.imported).id;
                    const task=submit('chat',{messages:[{role:'user',content:'Hello!'}],model,maxTokens:20,temperature:0});
                    window.testImportedTask=task;
                    """)
                try await expect("window.testImportedTask.status==='done' && !state.tasks.length",tries:260)
                try await expect("packInfo(models.find(m=>m.imported).id).calibration?.status==='calibrated'")
                try await snap("precision-imported")
                try await perform("document.querySelector('[data-id='+models.find(m=>m.imported).id+'][data-action=modelInfo]').click()")
                try await expect("$('dialog').open && !!document.querySelector('#dialog [data-action=remove]')")
                try await snap("precision-detail")
                try await perform("document.querySelector('#dialog [data-action=remove]').click()")
                try await expect("$('dialog').open")
                try await perform("document.querySelector('#dialog .destructive').click()")
                try await expect("!models.some(m=>m.imported)")
            }
        } else { throw CocoaError(.coderInvalidValue) }
    }

    func checkEngines() async throws {
        let drop = NSPasteboard.withUniqueName()
        defer { drop.releaseGlobally() }
        for (url, expected) in [(URL(fileURLWithPath:"/tmp/sample.gguf"),true),
                                (URL(fileURLWithPath:"/tmp/model",isDirectory:true),true),
                                (URL(fileURLWithPath:"/tmp/file.pdf"),false),
                                (URL(string:"https://example.invalid/file.gguf")!,false)] {
            drop.clearContents()
            drop.writeObjects([url as NSURL])
            guard (ModelDropView.model(in:drop) != nil) == expected else { throw CocoaError(.coderInvalidValue) }
        }
        try await expect("!profile.current && profile.sample?.tps>0 && state.memoryPlans?.[starter]?.context>0",tries:160)
        try await visit("models")
        try await expect("!!document.querySelector('[data-fit]') && !!document.querySelector('[data-action=importMLX]')")
        try await perform("providerDialog('qwen3-14b-4bit')")
        try await expect("$('dialog').innerText.includes('MLX') && $('dialog').innerText.includes('GiB')")
        try await expect("state.memoryPlans['qwen3-14b-4bit'].bytes<=state.memoryPlans['qwen3-14b-4bit'].roomBytes || $('dialog').innerText.includes(L('预计还需内存'))")
        try await checkSurface("preflight")
        try await perform("$('dialog').close();document.querySelector('[data-action=importMLX]').click()")
        try await expect("state.installed.some(id=>modelBy(id)?.format==='GGUF') && !storeState.transfer",tries:180)
        try await checkSurface("backends")
        try await visit("chat")
        try await perform("const m=models.find(m=>m.format==='GGUF');$('model').value=m.id;$('model').dispatchEvent(new Event('change'));setDraft('Reply with only the number 42.')")
        try await expect("modelBy(chat.selected)?.engine==='llama.cpp'")
        for lang in ["zh-Hans","en","ja","ko"] {
            try await pickLanguage(lang)
            try await visit("chat")
            try await perform("$('chatInference').click()")
            try await expect("$('dialog').open && $('windowBits') && $('windowTokens') && $('windowOverflow')")
            try await choose("windowTokens","4096")
            try await choose("windowBits","8")
            try await choose("windowOverflow","compact")
            try await checkSurface("inference-"+lang)
            try await perform("document.querySelector('[data-action=saveInference]').click()")
            try await expect("!$('dialog').open && conversationPolicy().kvBits===8 && conversationPolicy().contextWindow===4096 && conversationPolicy().overflow==='compact' && $('input').value.includes('42')")
        }
        try await pickLanguage("zh-Hans")
        try await visit("chat")
        try await perform("$('send').click()")
        try await expect("chat.history.at(-1)?.task?.status==='done' && chat.history.at(-1).task.engine==='llama.cpp' && chat.history.at(-1).task.kvBits===8",tries:240)
        try await expect(#"![...document.querySelectorAll('.answerfoot small')].some(e=>/\.\d{3,} tok\/s/.test(e.textContent))"#)
        try await expect("document.querySelector('.answerfoot small').textContent.includes(chat.history.at(-1).task.diagnostics.firstTextMs+' ms')")
        try await perform("document.querySelector('.answerfoot [data-action=showMetrics]').click()")
        try await expect("$('dialog').innerText.includes('llama.cpp') && $('dialog').innerText.includes('8 bit')")
        try await checkSurface("chat-metrics")
        try await perform("$('dialog').close()")
        // Use the real reply's display path with a separate, temporary
        // combined diagnostic fixture. No synthetic data is saved.
        for lang in ["zh-Hans","en","ja","ko"] {
            try await pickLanguage(lang)
            try await visit("chat")
            try await perform("""
                const b=document.querySelector('.answerfoot [data-action=showMetrics]');
                const t=jobBy(b.dataset.id)||chat.history.at(-1).task, d=t.diagnostics;
                try {
                    t.diagnostics={...d,engine:'mlx',kvBits:8,kvBeforeBits:16,kvChangeToken:36,
                        kvChangeReason:'budget',kvReservationDelta:306184192,kvResumeMs:35,
                        mlpBaseBits:4,mlpLowBits:3,mlpAdjustedLayers:4,mlpTotalLayers:28,mlpRestored:true};
                    b.click();
                } finally { t.diagnostics=d; }
                """)
            try await expect("['16 → 8 bit','4 → 3 → 4 bit','4 / 28','35 ms',L('运行预算不足')].every(s=>$('dialog').innerText.includes(s))")
            try await expect("$('dialog').scrollTop===0 && document.querySelector('.metricsBody').scrollTop===0 && $('metricsTitle').getBoundingClientRect().top>$('dialog').getBoundingClientRect().top")
            try await checkSurface("precision-"+lang)
            try await perform("document.querySelector('.metricsBody').scrollTop=9999")
            try await expect("$('dialog').scrollTop===0 && document.querySelector('.inferenceReport .dialogEnd').getBoundingClientRect().bottom<=$('dialog').getBoundingClientRect().bottom")
            try await perform("$('dialog').close()")
        }
        try await pickLanguage("zh-Hans")
        try await visit("chat")
        if try await js("return state.foundationStatus") == "ready" {
            try await choose("model","apple-foundation")
            try await perform("$('chatInference').click()")
            try await expect("!$('windowBits') && $('windowOverflow').value==='reject' && !$('dialog').innerText.includes('0 bit')")
            try await checkSurface("system-chat")
            try await perform("$('dialog').close()")
            if ProcessInfo.processInfo.environment["MICARUN_TEST_APPLE_AUTO"] == "1" {
                try await visit("models")
                try await perform("qualityDialog(modelBy('apple-foundation'))")
                try await expect("!!document.querySelector('[data-action=toggleCandidate]')")
                try await checkSurface("system-auto")
                try await perform("document.querySelector('[data-action=toggleCandidate]').click()")
                try await expect("!qualityState.current && autoMember(modelBy('apple-foundation'))",tries:900)
                try await perform("$('dialog').close()")
                try await visit("chat")
                try await choose("model","auto")
                try await perform("setDraft('How does a compass work?');$('send').click()")
                try await expect("chat.history.at(-1)?.task?.status==='done' && chat.history.at(-1).task.engine==='foundation'",tries:300)
                try await expect(#"document.querySelector('.assistant:last-child .answerfoot').innerText.includes('端到端') && ![...document.querySelectorAll('.answerfoot small')].some(e=>/\.\d{3,} tok\/s/.test(e.textContent))"#)
                try await checkSurface("system-auto-chat")
            }
        }
        try await visit("queue")
        try await expect("!!document.querySelector('#joblist [data-action=showMetrics]')")
        print("PASS catalog forecast, native GGUF import, four languages, per-model cache and context controls, streaming, diagnostics")
    }

    func check1907() async throws {
        try await expect("state.installed.includes('qwen3-06-4bit')")
        for (i,lang) in ["zh-Hans","en","ja","ko"].enumerated() {
            view.window?.setContentSize(i % 2 == 0 ? NSSize(width:1140,height:790) : NSSize(width:900,height:600))
            view.window?.appearance=NSAppearance(named:i<2 ? .aqua : .darkAqua)
            try await pickLanguage(lang)
            try await perform("document.querySelector('[data-action=openStorage]').click()")
            try await expect("$('storageSheet')?.dataset.loaded && storageReport.candidates.length===1 && storageReport.sizes.models>300000000")
            if i==0 {
                try await choose("diskQuota","5120")
                try await perform("document.querySelector('[data-action=saveDiskBudget]').click()")
                try await expect("storageReport.limitMiB===5120 && storageReport.saved")
            }
            try await expect("storageReport.limitMiB===5120 && document.querySelector('[data-action=reviewCleanup]').disabled")
            try await perform("$('diskItems').querySelector('input').click()")
            try await expect("!document.querySelector('[data-action=reviewCleanup]').disabled")
            try await expect("""
                (()=>{const b=document.querySelector('[data-action=reviewCleanup]'), r=b.getBoundingClientRect();
                return r.top>=0 && r.bottom<innerHeight && document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest('button')===b;})()
                """)
            try await checkSurface("storage-"+lang)
            try await perform("document.querySelector('[data-action=reviewCleanup]').click()")
            try await checkSurface("review-"+lang)
            try await expect("document.activeElement.dataset.action==='close' && !!document.querySelector('[data-action=eraseParts]')")
            if i==3 {
                try await perform("document.querySelector('[data-action=eraseParts]').click()")
                try await expect("storageReport.removedBytes>8000000 && storageReport.candidates.length===0 && storageReport.sizes.models>300000000")
            }
            try await perform("document.querySelector('#dialog [data-action=close]').click()")
            try await visit("models")
            try await expect("!!document.querySelector('.qualityEntry[data-id=qwen3-06-4bit]')")
            try await perform("document.querySelector('.qualityEntry[data-id=qwen3-06-4bit]').click()")
            try await expect("!!document.querySelector('#qualityBody [data-action=pairPrecision]')")
            if i==0 {
                try await checkSurface("before-comparison")
                try await perform("document.querySelector('[data-action=pairPrecision]').click()")
                try await expect("qualityState.current?.compare===true && qualityState.current.total===48")
                try await checkSurface("measuring")
                try await expect("!qualityState.current && !!document.querySelector('.comparison')",tries:800)
            }
            try await expect("document.querySelectorAll('.comparison tbody tr').length===4 && $('dialog').scrollWidth<=$('dialog').clientWidth+1")
            try await expect("""
                ['.dialogHeading','.dialogEnd','.comparison strong','[data-action=pairPrecision]'].every(selector=>{
                   const el=document.querySelector('#qualityPanel '+selector), r=el.getBoundingClientRect();
                   return r.top>=0 && r.bottom<=innerHeight;
                }) && document.querySelector('.comparison th:nth-child(2)').textContent.includes('KV16')
                && document.querySelector('.comparison th:nth-child(3)').textContent.includes('KV8')
                && document.querySelector('.qualityScroll').scrollTop===0
                """)
            try await checkSurface("compare-"+lang)
            try await perform("document.querySelector('#dialog [data-action=close]').click()")
        }
        print("PASS 1907: isolated storage budget, review, cancel, removal and 48 matched inference checks in four UI locales")
    }

    func start(){
        Task { @MainActor in
            do {
                try FileManager.default.createDirectory(at: output, withIntermediateDirectories:true)
                if ProcessInfo.processInfo.environment["MICARUN_TEST_RECOVERY"]=="1",
                   ProcessInfo.processInfo.environment["MICARUN_RECOVERY_PHASE"]=="library" {
                    try await checkSceneRecovery()
                    try "PASS\n".write(to:output.appendingPathComponent("library.txt"),atomically:true,encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                try await expect("windowInfo?.chip && ready && state.installed.includes(starter)")
                if ProcessInfo.processInfo.environment["MICARUN_TEST_1907"] == "1" {
                    try await check1907()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"),atomically:true,encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_USAGE"] == "1" {
                    try await check1907Usage()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"),atomically:true,encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_ENGINES"] == "1" {
                    try await checkEngines()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_OBSERVE"] == "1" {
                    try await checkExternalOwner()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_KIT"] == "1" {
                    try await checkKit()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_NOTES"] == "1" {
                    try await checkNotes()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_RECOVERY"] == "1" {
                    try await checkRecovery()
                    let phase=ProcessInfo.processInfo.environment["MICARUN_RECOVERY_PHASE"] ?? "invalid"
                    try "PASS\n".write(to:output.appendingPathComponent(phase+".txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_CHAT_ROUTING"] == "1" {
                    try await checkChatRouting()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_CATALOG"] == "1" {
                    try await checkCatalog()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_LOCALE"] == "1" {
                    try await checkLanguages()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_LAYOUT"] == "1" {
                    try await checkLayout()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_INPUT"] == "1" {
                    try await checkInput()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_CONVERSATIONS"] == "1" {
                    try await checkConversations()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_WORKSPACE"] == "1" {
                    try await checkWorkspace()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_UPDATES"] == "1" {
                    try await checkUpdates()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if let path = ProcessInfo.processInfo.environment["MICARUN_TEST_IMPORT"] {
                    try await checkAPIImport(path)
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if ProcessInfo.processInfo.environment["MICARUN_TEST_PACKS"] != nil && ProcessInfo.processInfo.environment["MICARUN_TEST_FLOW"] != "1" {
                    try await checkPacks()
                    try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                    NSApp.terminate(nil)
                    return
                }
                if CommandLine.arguments.contains("--tts") {
                    try await expect("route==='tts' && $('ttsModel').value==='macos-speech' && document.body.innerText.includes('我的音色')")
                    try await snap("launch-speech")
                    try await perform("go('chat')")
                }
                if CommandLine.arguments.contains("--models") {
                    try await expect("route==='models' && fixedModel(modelBy(starter)) && $('plan-qwen35-9b-8bit')")
                    try await expect("!profile.current && profile.sample?.tps>0 && profile.recommended",tries:180)
                    try await snap("launch-models")
                    try await perform("go('chat')")
                }
                try await expect("$('model').options.length>=2 && $('model').value==='auto'")
                try await expect("!profile.current && profile.sample?.tps>0 && profile.first && profile.recommended && $('recommend').innerText.includes('实测')",tries:180)
                print("PROFILE", try await js("return JSON.stringify(profile)"))
                try await snap("home")
                try await checkPickers()
                let withASR = try await js("return usable('whisper-base')") == "true"
                let withQwen = try await js("return usable('qwen3-06-4bit')") == "true"
                try await perform("window.qaTextModel='qwen3-06-4bit';document.querySelector('[data-action=sayHello]').click()")
                try await expect("document.querySelector('#input').value.length>3")
                try await perform("$('send').click()")
                try await expect("jobs[0]?.status==='done' && /[一-鿿]/.test(jobs[0].text)")
                try await expect("jobs[0].model===starter && !profile.first && !jobs[0].cold")
                try await snap("chat")
                try await visit("tts")
                try await perform("let a=$('script');a.value='你好，今天天气很好，我们一起去公园散步。';a.dispatchEvent(new Event('input'));document.querySelector('[data-action=speak]').click()")
                try await expect("speech.task?.status==='done'")
                try await snap("speech")
                try await perform("document.querySelector('[data-action=export]').click()")
                let wav = try Data(contentsOf:output.appendingPathComponent("MicaRun.wav"))
                guard wav.count > 4000 && wav.prefix(4)==Data("RIFF".utf8) else { throw CocoaError(.fileReadCorruptFile) }
                try await visit("asr")
                if withASR {
                    try await perform("mica.receive({event:'file',id:speech.task.id,name:'普通话示例.wav'});$('language').value='zh';$('language').dispatchEvent(new Event('change'));document.querySelector('[data-action=transcribe]').click()")
                    try await expect("recognition.task?.status==='done' && recognition.task.text.includes('公园')")
                    try await expect("subtitleFile(recognition.task.segments).includes(' --> ')")
                    try await snap("transcription")
                } else {
                    try await expect("!usable(current('asr')) && document.querySelector('[data-action=record]').disabled && document.querySelector('.pendingModel [data-action=download]')")
                    try await snap("transcription-setup")
                }
                try await visit("video")
                try await snap("video-start")
                try await perform("post('checkVideo',{id:key()})")
                try await expect("film.file && $('step')")
                try await perform("$('step').value='2';$('step').dispatchEvent(new Event('change'));document.querySelector('[data-action=runMovie]').click()")
                try await expect("film.task?.status==='done' && film.task.frames.length===3",tries:300)
                if withASR { try await expect("film.voice?.status==='done'",tries:300) }
                else { try await expect("!film.voice && !film.audio && !state.workers.asr") }
                try await expect("document.querySelectorAll('.frame').length===3 && document.querySelector('.thumb img').naturalWidth>0 && movieReport().includes('语音识别')")
                try await snap("video")
                try await perform("$('movieSearch').value='内存';$('movieSearch').dispatchEvent(new Event('input'))")
                try await expect("document.querySelectorAll('.frame').length===1")
                if withASR {
                    try await perform("$('movieSearch').value='';$('movieSearch').dispatchEvent(new Event('input')); document.querySelector('[data-action=subtitleTab]').click()")
                    try await expect("document.querySelector('.cue') && subtitleFile(film.voice.segments).includes('公园')")
                    try await snap("subtitles")
                    try await perform("document.querySelector('[data-action=movieSRT]').click();document.querySelector('[data-action=report]').click()")
                    let report = try String(contentsOf:output.appendingPathComponent("MicaRun.md"),encoding:.utf8)
                    let cues = try String(contentsOf:output.appendingPathComponent("MicaRun.srt"),encoding:.utf8)
                    guard report.contains("内存管理") && report.contains("公园") && cues.contains(" --> ") && cues.contains("公园")
                    else { throw CocoaError(.fileReadCorruptFile) }
                    print("UI exports WAV, Markdown and SRT verified")
                } else {
                    try await perform("$('movieSearch').value='';$('movieSearch').dispatchEvent(new Event('input'));document.querySelector('[data-action=report]').click()")
                    let report = try String(contentsOf:output.appendingPathComponent("MicaRun.md"),encoding:.utf8)
                    guard report.contains("内存管理") else { throw CocoaError(.fileReadCorruptFile) }
                    print("UI verified system WAV export and Apple Vision analysis without ASR")
                }
                try await perform("document.querySelector('[data-action=movieChat]').click()")
                try await expect("route==='chat' && $('input').value.includes('内存管理')")
                try await perform("chat.draft='';$('input').value=''")
                try await visit("models")
                try await expect("fixedModel(modelBy(starter)) && !$('precision-'+starter) && [...document.querySelectorAll('.systemPrecision')].some(el=>el.innerText.includes('系统管理'))")
                if withASR { try await expect("$('precision-whisper-base').options.length===4") }
                if withQwen { try await expect("$('precision-'+qaTextModel).value==='auto'") }
                try await expect("!$('toast').classList.contains('show')")
                try await snap("models")
                if withQwen {
                    try await perform("let x=$('precision-'+qaTextModel); x.value='3';x.dispatchEvent(new Event('change'))")
                    try await expect("$('dialog').open && $('dialog').innerText.includes('生成 3 位副本') && $('precision-'+qaTextModel).value==='auto'")
                    try await snap("quantize")
                    try await perform("document.querySelector('[data-action=close]').click()")
                    try await expect("!$('dialog').open && !state.precisionLibrary[qaTextModel].versions['3']")
                    try await perform("let x=$('precision-'+qaTextModel); x.value='3';x.dispatchEvent(new Event('change')); $('useAuto').click();document.querySelector('[data-action=createPrecision]').click()")
                    try await expect("jobs[0]?.kind==='quantize' && jobs[0].status==='done' && state.precisionLibrary[qaTextModel].versions['3']>0 && $('precision-'+qaTextModel).value==='auto'",tries:180)
                    try await perform("let x=$('precision-'+qaTextModel); x.value='3';x.dispatchEvent(new Event('change'))")
                    try await expect("state.precisionLibrary[qaTextModel].mode==='3' && $('precision-'+qaTextModel).value==='3' && !$('dialog').open && state.warmBits===4")
                    try await perform("document.querySelector('[data-action=modelInfo][data-id='+qaTextModel+']').click()")
                    try await expect("$('dialog').open && $('dialog').innerText.includes('源文件') && document.querySelector('[data-action=askDropPrecision]')")
                    try await expect("!$('toast').classList.contains('show')")
                    try await expect("$('precision-'+qaTextModel).closest('.installedRow').querySelector('.modelName small').innerText.includes('副本 3 位')")
                    try await snap("local-copies")
                    try await perform("document.querySelector('[data-action=askDropPrecision]').click();document.querySelector('[data-action=dropPrecision]').click()")
                    try await expect("!state.precisionLibrary[qaTextModel].versions['3'] && $('precision-'+qaTextModel).value==='auto' && !$('precision-'+qaTextModel).closest('.installedRow').querySelector('.modelName small').innerText.includes('副本')")
                } else {
                    try await expect("$('plan-qwen3-06-4bit').value==='auto' && !$('plan-'+starter)")
                }
                try await perform("document.querySelector('[data-action=hardware]').click()")
                try await expect("$('dialog').open && $('dialog').innerText.includes('MLX 峰值')")
                try await expect("!$('toast').classList.contains('show')")
                try await snap("hardware")
                try await perform("document.querySelector('[data-action=close]').click()")
                try await perform("document.querySelector('[data-action=importBank]').click()")
                try await expect("$('dialog').open && $('dialog').innerText.includes('P14')")
                try await perform("document.querySelector('[data-action=close]').click()")
                if try await js("return models.filter(m=>!m.localOnly&&!m.optional).every(m=>m.bundled)") == "true" {
                    try await expect("state.installed.length===models.filter(m=>m.bundled).length && state.warm===starter")
                    for model in ["qwen3-4b-instruct","qwen3-06-8bit","qwen3-06-4bit"] {
                        try await perform("go('models');document.querySelector('.model-actions [data-id=\(model)]').click()")
                        try await expect("$('model').value==='\(model)'")
                        try await perform("let a=$('input');a.value='What is 8 times 9?';a.dispatchEvent(new Event('input'));$('send').click()")
                        try await expect("jobs[0].status==='done' && jobs[0].model==='\(model)' && jobs[0].text.includes('72')",tries:200)
                    }
                    try await snap("precision")
                } else {
                    try await expect("document.querySelectorAll('.model-actions [data-action=download]').length>=4")
                    try await perform("document.querySelector('[data-action=download]').click()")
                    try await expect("$('dialog').open && $('dialog').innerText.includes('Hugging Face')")
                    try await snap("download")
                    try await perform("document.querySelector('[data-action=close]').click()")
                    if try await js("return !!$('plan-qwen35-9b-8bit')") == "true" {
                        try await perform("let x=$('plan-qwen35-9b-8bit');x.value='4';x.dispatchEvent(new Event('change'));document.querySelector('[data-action=download][data-id=qwen35-9b-8bit]').click()")
                        try await expect("$('dialog').open && $('installSizes').innerText.includes('本地副本') && $('installSizes').innerText.includes('推理内存预算') && $('installSizes').innerText.includes('磁盘合计') && $('installMode').value==='4' && $('beginInstall').innerText.includes('量化') && $('planExtra').hidden")
                        try await snap("download-9b")
                        try await perform("let x=$('installMode');x.value='auto';x.dispatchEvent(new Event('change'));$('autoCopy').value='6';$('autoCopy').dispatchEvent(new Event('change'))")
                        try await expect("!$('planExtra').hidden && $('installSizes').innerText.includes('6 位') && installIntent(modelBy('qwen35-9b-8bit')).prepare===6")
                        try await snap("auto-9b")
                        try await perform("let x=$('installMode');x.value='auto4';x.dispatchEvent(new Event('change'))")
                        try await expect("$('planExtra').hidden && $('installSizes').innerText.includes('按需生成') && $('beginInstall').innerText==='下载并允许量化' && installIntent(modelBy('qwen35-9b-8bit')).mode==='auto4'")
                        try await snap("demand-9b")
                        if ProcessInfo.processInfo.environment["MICARUN_TEST_NINE"] != nil {
                            try await checkNine()
                        } else {
                            try await perform("document.querySelector('[data-action=close]').click()")
                        }
                    }
                }
                try await visit("generate")
                try await perform("document.querySelector('[data-action=scene]').click()")
                try await expect("$('motionText').value.includes('oast') && $('motionFormat').value==='standard' && $('motionAdaptive').checked")
                try await perform("$('motionAdaptive').click()")
                try await expect("!motionParams().adaptive")
                try await perform("$('motionAdaptive').click()")
                try await snap("generate")
                if ProcessInfo.processInfo.environment["MICARUN_TEST_MOTION"] != nil {
                    try await perform("document.querySelector('[data-action=makeMovie]').click()")
                    try await expect("motion.task?.status==='stage' && !!state.workers.generate",tries:200)
                    try await snap("generate-running")
                    try await perform("go('queue')")
                    try await expect("document.querySelectorAll('.workerRow').length>=2 && $('statistics').innerText.includes('FastMetal')")
                    try await snap("resources")
                    try await perform("go('generate')")
                    try await expect("motion.task?.status==='done' && document.querySelector('.motionPlay img')?.naturalWidth>0",tries:600)
                    try await expect("!motion.task.path && motion.task.frames===33 && motion.task.peaks.length===3")
                    try await expect("motion.task.finalBits===8 && motion.task.transitions.length===0")
                    try await snap("generated")
                    try await perform("document.querySelector('[data-action=watchMovie]').click()")
                    try await sleep(550)
                    guard let clipWindow = NSApp.windows.first(where:{$0.title.contains("短片预览") && $0.isVisible})
                    else { throw CocoaError(.fileReadUnknown) }
                    clipWindow.close()
                    try await perform("document.querySelector('[data-action=saveMovie]').click()")
                    guard try Data(contentsOf:output.appendingPathComponent("MicaRun.mp4")).count > 8192
                    else { throw CocoaError(.fileReadCorruptFile) }
                } else {
                    try await perform("document.querySelector('#motionAction [data-action=download]').click()")
                    try await expect("$('dialog').open && $('dialog').innerText.includes('FastMetal') && $('dialog').innerText.includes('umt5-xxl')")
                    try await perform("document.querySelector('[data-action=close]').click()")
                }
                try await visit("api")
                try await expect("apiState.enabled===false")
                try await snap("api-off")
                try await perform("$('port').value='';$('port').dispatchEvent(new Event('input'));document.querySelector('[data-action=apiOn]').click()")
                try await expect("apiState.enabled && apiState.port>0 && !apiState.key && document.querySelector('[data-action=copySchema]') && !document.body.innerText.includes('mica-')")
                try await snap("api")
                try await perform("document.querySelector('[data-action=newKey]').click();document.querySelector('[data-action=rotate]').click()")
                try await expect("apiState.enabled && !apiState.key")
                try await perform("document.querySelector('[data-action=apiOff]').click();document.querySelector('[data-action=disable]').click()")
                try await expect("!apiState.enabled")
                try await visit("queue")
                try await snap("activity")
                try await clickToolbar("memory")
                try await expect("$('dialog').open && $('dialog').innerText.includes('只释放闲置模型')")
                try await perform("document.querySelector('[data-action=askStop]').click()")
                try await expect("$('dialog').innerText.includes('取消')")
                try await perform("document.querySelector('[data-action=confirm]').click()")
                try await expect("state.paused && !state.releasing && state.receipt?.exited===1")
                try await snap("paused")
                try await clickToolbar("memory")
                try await expect("!state.paused && !$('toast').classList.contains('show')")
                try await visit("settings")
                try await expect("$('adaptive').value==='on' && document.querySelector('[data-action=openModels]')")
                try await perform("$('adaptive').value='off';$('adaptive').dispatchEvent(new Event('change'))")
                try await expect("!state.adaptive && fixedModel(modelBy(starter)) && (!usable(qaTextModel)||selectedMode(modelBy(qaTextModel))==='auto')")
                try await perform("$('adaptive').value='deep';$('adaptive').dispatchEvent(new Event('change'))")
                try await expect("state.adaptive && state.deep")
                try await perform("$('adaptive').value='on';$('adaptive').dispatchEvent(new Event('change'))")
                try await expect("state.adaptive && !state.deep")
                try await snap("settings")
                try await perform("mica.receive({event:'newChat'})")
                try await expect("!!document.querySelector('.welcome') && $('send').disabled")
                view.window?.setContentSize(NSSize(width:900,height:600))
                view.window?.appearance = NSAppearance(named:.darkAqua)
                try await sleep(600)
                try await expect("getComputedStyle(document.querySelector('main')).color===getComputedStyle(document.body).color && matchMedia('(prefers-color-scheme:dark)').matches")
                try await snap("compact")
                try await expect("document.body.scrollWidth <= window.innerWidth && $('send').getBoundingClientRect().bottom<window.innerHeight")
                try await perform("go('models')")
                try await snap("dark-models")
                try await expect("document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth")
                view.window?.appearance = NSAppearance(named:.aqua)
                try await perform("go('models')")
                try await expect("getComputedStyle(document.querySelector('main')).color===getComputedStyle(document.body).color && !matchMedia('(prefers-color-scheme:dark)').matches")
                try await snap("compact-models")
                try await expect("document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth")
                if ProcessInfo.processInfo.environment["MICARUN_TEST_NINE"] != nil {
                    try await removeNine()
                }
                try await perform("go('api')")
                try await snap("compact-api")
                try await perform("film.tab='frames';go('video')")
                try await snap("compact-video")
                try await expect("document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth")
                try await perform("go('generate')")
                try await snap("compact-generate")
                try await expect("document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth && $('page').getBoundingClientRect().bottom<=window.innerHeight")
                try await perform("go('chat')")
                try await snap("light")
                try "PASS\n".write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
                print("UI PASS")
            } catch {
                let reason = error.localizedDescription
                print("UI FAIL",reason)
                try? await snap("error")
                try? reason.write(to:output.appendingPathComponent("result.txt"), atomically:true, encoding:.utf8)
            }
            NSApp.terminate(nil)
        }
    }
}
