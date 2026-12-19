// Only compiled into a local test build, never shipped.
import AppKit
import WebKit

@MainActor
final class UICheck {
    let view: WKWebView
    let output: URL
    init(view:WKWebView, output:URL) { self.view=view; self.output=output }

    func sleep(_ ms:Int = 250) async throws {
        try await Task.sleep(nanoseconds:UInt64(ms)*1_000_000)
    }
    func js(_ code:String) async throws -> String {
        let reply = try await view.evaluateJavaScript("String((()=>{" + code + "})())")
        return reply as? String ?? ""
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

    func start(){
        Task { @MainActor in
            do {
                try FileManager.default.createDirectory(at: output, withIntermediateDirectories:true)
                try await expect("document.querySelector('#machine .mac') && ready && state.installed.length>=2")
                if CommandLine.arguments.contains("--models") {
                    try await expect("route==='models' && $('precision-'+starter) && $('plan-qwen35-9b-8bit')")
                    try await expect("!profile.current && profile.sample?.tps>0 && profile.recommended",tries:180)
                    try await snap("launch-models")
                    try await perform("go('chat')")
                }
                try await expect("$('model').options.length>=2 && $('model').value==='auto'")
                try await expect("!profile.current && profile.sample?.tps>0 && profile.first && profile.recommended && $('recommend').innerText.includes('实测')",tries:180)
                print("PROFILE", try await js("return JSON.stringify(profile)"))
                try await snap("home")
                try await perform("document.querySelector('[data-preset]').click()")
                try await expect("document.querySelector('#input').value.length>3")
                try await perform("let a=$('input');a.value='中国的首都是哪里？请只回答城市名。';a.dispatchEvent(new Event('input'));$('send').click()")
                try await expect("jobs[0]?.status==='done' && $('messages').innerText.includes('北京')")
                try await expect("jobs[0].model===starter && !profile.first && !jobs[0].cold")
                try await snap("chat")
                try await perform("document.querySelector('[data-route=tts]').click();let a=$('script');a.value='你好，今天天气很好，我们一起去公园散步。';a.dispatchEvent(new Event('input'));document.querySelector('[data-action=speak]').click()")
                try await expect("speech.task?.status==='done'")
                try await snap("speech")
                try await perform("document.querySelector('[data-action=export]').click()")
                let wav = try Data(contentsOf:output.appendingPathComponent("MicaRun.wav"))
                guard wav.count > 4000 && wav.prefix(4)==Data("RIFF".utf8) else { throw CocoaError(.fileReadCorruptFile) }
                try await perform("document.querySelector('[data-route=asr]').click();mica.receive({event:'file',id:speech.task.id,name:'普通话示例.wav'});$('language').value='zh';$('language').dispatchEvent(new Event('change'));document.querySelector('[data-action=transcribe]').click()")
                try await expect("recognition.task?.status==='done' && recognition.task.text.includes('公园')")
                try await expect("subtitleFile(recognition.task.segments).includes(' --> ')")
                try await snap("transcription")
                try await perform("document.querySelector('[data-route=video]').click()")
                try await snap("video-start")
                try await perform("post('checkVideo',{id:key()})")
                try await expect("film.file && $('step')")
                try await perform("$('step').value='2';$('step').dispatchEvent(new Event('change'));document.querySelector('[data-action=runMovie]').click()")
                try await expect("film.voice?.status==='done' && film.task.frames.length===3",tries:300)
                try await expect("document.querySelectorAll('.frame').length===3 && document.querySelector('.thumb img').naturalWidth>0 && movieReport().includes('语音识别')")
                try await snap("video")
                try await perform("$('movieSearch').value='内存';$('movieSearch').dispatchEvent(new Event('input'))")
                try await expect("document.querySelectorAll('.frame').length===1")
                try await perform("$('movieSearch').value='';$('movieSearch').dispatchEvent(new Event('input')); document.querySelector('[data-action=subtitleTab]').click()")
                try await expect("document.querySelector('.cue') && subtitleFile(film.voice.segments).includes('公园')")
                try await snap("subtitles")
                try await perform("document.querySelector('[data-action=movieSRT]').click();document.querySelector('[data-action=report]').click()")
                let report = try String(contentsOf:output.appendingPathComponent("MicaRun.md"),encoding:.utf8)
                let cues = try String(contentsOf:output.appendingPathComponent("MicaRun.srt"),encoding:.utf8)
                guard report.contains("内存管理") && report.contains("公园") && cues.contains(" --> ") && cues.contains("公园")
                else { throw CocoaError(.fileReadCorruptFile) }
                print("UI exports WAV, Markdown and SRT verified")
                try await perform("document.querySelector('[data-action=movieChat]').click()")
                try await expect("route==='chat' && $('input').value.includes('内存管理')")
                try await perform("chat.draft='';$('input').value=''")
                try await perform("document.querySelector('[data-route=models]').click()")
                try await expect("document.querySelectorAll('[data-precision]').length===state.installed.length && $('precision-'+starter).value==='auto' && $('precision-whisper-base').options.length===4")
                try await expect("document.querySelector('.systemPrecision').innerText.includes('系统管理')")
                try await expect("!$('toast').classList.contains('show')")
                try await snap("models")
                try await perform("let x=$('precision-'+starter); x.value='3';x.dispatchEvent(new Event('change'))")
                try await expect("$('dialog').open && $('dialog').innerText.includes('生成 3 位副本') && $('precision-'+starter).value==='auto'")
                try await snap("quantize")
                try await perform("document.querySelector('[data-action=close]').click()")
                try await expect("!$('dialog').open && !state.precisionLibrary[starter].versions['3']")
                try await perform("let x=$('precision-'+starter); x.value='3';x.dispatchEvent(new Event('change')); $('useAuto').click();document.querySelector('[data-action=createPrecision]').click()")
                try await expect("jobs[0]?.kind==='quantize' && jobs[0].status==='done' && state.precisionLibrary[starter].versions['3']>0 && $('precision-'+starter).value==='auto'",tries:180)
                try await perform("let x=$('precision-'+starter); x.value='3';x.dispatchEvent(new Event('change'))")
                try await expect("state.precisionLibrary[starter].mode==='3' && $('precision-'+starter).value==='3' && !$('dialog').open && state.warmBits===4")
                try await perform("document.querySelector('[data-action=modelInfo][data-id='+starter+']').click()")
                try await expect("$('dialog').open && $('dialog').innerText.includes('源文件') && document.querySelector('[data-action=askDropPrecision]')")
                try await expect("!$('toast').classList.contains('show')")
                try await expect("$('precision-'+starter).closest('.installedRow').querySelector('.modelName small').innerText.includes('副本 3 位')")
                try await snap("local-copies")
                try await perform("document.querySelector('[data-action=askDropPrecision]').click();document.querySelector('[data-action=dropPrecision]').click()")
                try await expect("!state.precisionLibrary[starter].versions['3'] && $('precision-'+starter).value==='auto' && !$('precision-'+starter).closest('.installedRow').querySelector('.modelName small').innerText.includes('副本')")
                try await perform("document.querySelector('[data-action=hardware]').click()")
                try await expect("$('dialog').open && $('dialog').innerText.includes('MLX 峰值')")
                try await expect("!$('toast').classList.contains('show')")
                try await snap("hardware")
                try await perform("document.querySelector('[data-action=close]').click()")
                try await perform("document.querySelector('[data-action=importBank]').click()")
                try await expect("$('dialog').open && $('dialog').innerText.includes('P14')")
                try await perform("document.querySelector('[data-action=close]').click()")
                if try await js("return models.filter(m=>!m.localOnly&&!m.optional).every(m=>m.bundled)") == "true" {
                    try await expect("state.installed.length===4 && state.warm===starter")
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
                try await perform("document.querySelector('[data-route=generate]').click();document.querySelector('[data-action=scene]').click()")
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
                try await perform("document.querySelector('[data-route=api]').click()")
                try await expect("apiState.enabled===false")
                try await snap("api-off")
                try await perform("$('port').value='';$('port').dispatchEvent(new Event('input'));document.querySelector('[data-action=apiOn]').click()")
                try await expect("apiState.enabled && apiState.port>0 && !apiState.key && !document.body.innerText.includes('mica-')")
                try await snap("api")
                try await perform("document.querySelector('[data-action=newKey]').click();document.querySelector('[data-action=rotate]').click()")
                try await expect("apiState.enabled && !apiState.key")
                try await perform("document.querySelector('[data-action=apiOff]').click();document.querySelector('[data-action=disable]').click()")
                try await expect("!apiState.enabled")
                try await perform("document.querySelector('[data-route=queue]').click()")
                try await snap("activity")
                try await perform("document.querySelector('[data-action=pause]').click()")
                try await expect("state.paused && !state.releasing && state.receipt?.exited===1")
                try await snap("paused")
                try await perform("document.querySelector('[data-action=resume]').click()")
                try await expect("!state.paused && !$('toast').classList.contains('show')")
                try await perform("$('settingsLink').click()")
                try await expect("$('adaptive').value==='on' && document.querySelector('[data-action=openModels]')")
                try await perform("$('adaptive').value='off';$('adaptive').dispatchEvent(new Event('change'))")
                try await expect("!state.adaptive && selectedMode(modelBy(starter))==='auto'")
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
                try await expect("getComputedStyle($('settingsLink')).color===getComputedStyle(document.body).color && matchMedia('(prefers-color-scheme:dark)').matches")
                try await snap("compact")
                try await expect("document.body.scrollWidth <= window.innerWidth && $('send').getBoundingClientRect().bottom<window.innerHeight")
                try await perform("go('models')")
                try await snap("dark-models")
                try await expect("document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth")
                view.window?.appearance = NSAppearance(named:.aqua)
                try await perform("go('models')")
                try await expect("getComputedStyle($('settingsLink')).color===getComputedStyle(document.body).color && !matchMedia('(prefers-color-scheme:dark)').matches")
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
                try await expect("document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth && $('settingsLink').getBoundingClientRect().bottom<=window.innerHeight")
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
