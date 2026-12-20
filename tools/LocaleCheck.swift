// Isolated language, navigation and layout checks for the single-model build.
import AppKit
import WebKit

extension UICheck {
    private func pickLanguage(_ id:String) async throws {
        try await visit("settings")
        try await perform("""
            const picker=$('interfaceLanguage');
            picker.value='\(id)';
            picker.dispatchEvent(new Event('change'));
            """)
        try await expect("language.active==='\(id)' && $('interfaceLanguage').value==='\(id)' && windowInfo.title===names.settings")
        let items=NSApp.mainMenu?.items.flatMap { $0.submenu?.items ?? [] } ?? []
        guard AppLanguage.active==id, chrome.sidebar.interfaceLanguage==id, view.window?.title==L("设置"),
              items.contains(where: { $0.keyEquivalent=="n" && $0.title==L("新对话") })
        else { throw NSError(domain:"Locale",code:1,userInfo:[NSLocalizedDescriptionKey:"Native locale did not switch to \(id)"]) }
    }

    // Capture only the QA app's own views. WebKit draws out of process, so
    // its snapshot must be rendered into its real frame within AppKit.
    func captureApp(_ name:String) async throws {
        guard let frame=view.window?.contentView?.superview,
              let bitmap=frame.bitmapImageRepForCachingDisplay(in:frame.bounds) else {return}
        let webContent=try await view.takeSnapshot(configuration:nil)
        let viewport=view.convert(view.bounds, to:frame)
        frame.cacheDisplay(in:frame.bounds, to:bitmap)
        if let context=NSGraphicsContext(bitmapImageRep:bitmap) {
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current=context
            let rect=NSRect(x:viewport.minX,y:frame.isFlipped ? frame.bounds.height-viewport.maxY : viewport.minY,
                            width:viewport.width,height:viewport.height)
            // Vibrant material leaves the scroll view transparent when
            // captured offscreen. Render the live list's own backing layer.
            let sidebar=chrome.split.splitViewItems[0].viewController.view
            if let table=sidebarList(in:sidebar), let scroll=table.enclosingScrollView?.contentView,
               let layer=scroll.layer {
                let bounds=scroll.convert(scroll.bounds,to:frame)
                let y=frame.isFlipped ? frame.bounds.height-bounds.maxY : bounds.minY
                let canvas=context.cgContext
                canvas.saveGState()
                canvas.translateBy(x:bounds.minX,y:y)
                canvas.clip(to:CGRect(origin:.zero,size:CGSize(width:bounds.width,height:min(bounds.height,rect.maxY-y))))
                let shade:CGFloat=frame.effectiveAppearance.bestMatch(from:[.darkAqua,.aqua]) == .darkAqua ? 0.15 : 0.97
                canvas.setFillColor(NSColor(white:shade,alpha:1).cgColor)
                canvas.fill(CGRect(origin:.zero,size:bounds.size))
                canvas.translateBy(x:0, y:bounds.height)
                canvas.scaleBy(x:1, y:-1)
                canvas.translateBy(x:-scroll.bounds.minX, y:-scroll.bounds.minY)
                layer.render(in:canvas)
                canvas.restoreGState()
            }
            webContent.draw(in:rect)
            NSGraphicsContext.restoreGraphicsState()
        }
        if let data=bitmap.representation(using:.png,properties:[:]){
            try data.write(to:output.appendingPathComponent("window-"+name+".png"))
        }
    }

    private func checkRuntimeText(_ code:String) async throws {
        try await expect("document.documentElement.lang===languageTag() && windowInfo.title===names.settings")
        let leak = try await js("""
            const samples=[
             "已保存 35 个 token，等待内存", "性能优先 · 本机记录 · 复用与生成约 1.2 秒",
             "识别画面 4 / 12", "等待视频去噪 2 / 3", "源文件已安装，正在准备 4 位副本。",
             "系统语音不可用，请在 macOS 辅助功能中检查对应的本地声音。",
             "合成语音 · 第 2 / 3 段", "加载 VoxCPM2", "智能优先 · 写作样例通过",
             "Whisper Base 已就绪，可在功能页和本地 API 中选择。"
            ];
            return samples.filter(x=>{
              const s=statusText(x);
              return language.active==="zh-Hans"?s!==x: s===x||/[{}]/.test(s)||
                (language.active!=="ja"&&/[一-鿿]/.test(s));
            }).map(x=>x+" -> "+statusText(x)).join(" / ");
            """)
        if !leak.isEmpty {
            throw NSError(domain:"Locale",code:2,userInfo:[NSLocalizedDescriptionKey:"\(code): \(leak)"])
        }
    }

    func checkLanguages() async throws {
        guard AppLanguage.resolve(["fr-FR", "ja-JP"]) == "ja",
              AppLanguage.resolve(["zh_Hant"]) == "zh-Hans",
              AppLanguage.resolve(["ko-KR"]) == "ko",
              AppLanguage.resolve(["fr"]) == "en",
              !AppLanguage.select("unsupported") else { throw CocoaError(.coderInvalidValue) }
        try await expect("!profile.current && voiceLoaded && !!windowInfo && profile.sample?.tps>0",tries:180)
        try await expect("!apiState.enabled && state.installed.length===1 && state.installed[0]===starter && state.asrReserve===0")
        guard let window=view.window else { throw CocoaError(.coderInvalidValue) }
        let locales = ["zh-Hans","en","ja","ko"]
        var failures:[String]=[]
        let only = ProcessInfo.processInfo.environment["MICARUN_LOCALE_CASE"]
        for (size,scheme,dark,width) in [(NSSize(width:1160,height:770),"regular",false,220.0),
                                         (NSSize(width:900,height:600),"compact",true,266.0)] {
            if let only,only != scheme { continue }
            window.setContentSize(size)
            window.appearance=NSAppearance(named:dark ? .darkAqua : .aqua)
            window.contentView?.layoutSubtreeIfNeeded()
            chrome.split.splitView.setPosition(width,ofDividerAt:0)
            try await sleep(420)
            for lang in locales {
                try await pickLanguage(lang)
                try await checkRuntimeText(lang)
                for page in SidebarState.pages.map(\.id)+["settings"] {
                    try await visit(page)
                    if page=="chat" {
                        try await expect("$('helloModel').innerText.includes('270M') && $('starterHint').innerText.length>1")
                        try await perform("document.querySelector('[data-action=sayHello]').click()")
                        try await expect("$('input').value===L('你好！请用中文打个招呼。') && !activeChat()")
                        try await perform("setDraft('')")
                    }
                    if page=="api" {
                        try await perform("apiTab='video'")
                        try await expect("apiExample().includes('audio=false') && !apiExample().includes('audio_model')")
                        try await perform("apiTab='chat'")
                    }
                    if page=="settings" { try await expect("!$('updateSwitch') && !$('releaseInfo')") }
                    if page=="asr" { try await expect("!!document.querySelector('.pendingModel [data-action=download]')") }
                    let name = "\(scheme)-\(lang)-\(page)"
                    let copy = try await js("""
                        const root=$('page'), shown=e=>!!e.getClientRects().length;
                        const captions=[...root.querySelectorAll('select,input,textarea,button')].filter(shown).map(x=>
                          [x.placeholder,x.title,x.getAttribute('aria-label'),x.selectedOptions?.[0]?.text].filter(Boolean).join(' '));
                        return [root.innerText,...captions].join('\\n');
                    """)
                    if ["en","ko"].contains(lang), let range=copy.range(of:"[一-鿿]", options:.regularExpression) {
                        failures.append("\(name) untranslated text \(String(copy[range.lowerBound...].prefix(45)))")
                    }
                    try copy.write(to:output.appendingPathComponent(name+".txt"),atomically:true,encoding:.utf8)
                    do { try await checkSurface(name) }
                    catch { failures.append(error.localizedDescription) }
                    if scheme=="regular" && page=="settings" { try await captureApp(name) }
                }
                try await visit("chat")
                try await expect("$('pushTalk').hidden && $('mic').title===L('设置语音输入…') && !film.audio")
                try await perform("document.querySelector('[data-action=hardware]').click()")
                try await expect("$('dialog').open && $('dialog').innerText.includes('270M') && $('dialog').innerText.includes('tok/s')")
                do { try await checkSurface("\(scheme)-\(lang)-hardware") }
                catch { failures.append(error.localizedDescription) }
                try await perform("$('dialog').close();$('mic').click()")
                try await expect("$('dialog').open && $('beginInstall')?.dataset.id===current('asr') && !storeState.transfer && !requesting && !recording")
                try await expect("Math.abs($('beginInstall').getBoundingClientRect().top-$('dialog').querySelector('[data-action=close]').getBoundingClientRect().top)<5")
                do { try await checkSurface("\(scheme)-\(lang)-dictation") }
                catch { failures.append(error.localizedDescription) }
                try await perform("$('dialog').close()")
                try await clickToolbar("scenes")
                try await expect("$('dialog').open && !!$('scene')")
                do { try await checkSurface("\(scheme)-\(lang)-scenes") }
                catch { failures.append(error.localizedDescription) }
                try await perform("$('dialog').close()")
                try await visit("models")
                try await perform("providerDialog(starter)")
                try await expect("$('dialog').open")
                do { try await checkSurface("\(scheme)-\(lang)-details") }
                catch { failures.append(error.localizedDescription) }
                try await perform("$('dialog').close()")
            }
        }
        try await perform("go('models');$('vendor').value='qwen';$('vendor').dispatchEvent(new Event('change'))")
        try await pickLanguage("ja")
        try await visit("models")
        try await expect("$('vendor').value==='qwen' && !!$('plan-qwen3-06-4bit')")
        try await perform("actions.resetFilters()")
        try await perform("go('chat'); setDraft('我的音色 • Translate • 日本語 • 한글'); speech.text='设置';")
        try await pickLanguage("en")
        try await visit("chat")
        try await expect("$('input').value==='我的音色 • Translate • 日本語 • 한글' && speech.text==='设置'")
        try await perform("setDraft('');speech.text=''")
        guard failures.isEmpty else {
            throw NSError(domain:"Layout",code:1,userInfo:[NSLocalizedDescriptionKey:failures.joined(separator:"\n")])
        }
        print("PASS single model, 4 languages, live menus and titles, drafts, no automatic download")
    }
}
