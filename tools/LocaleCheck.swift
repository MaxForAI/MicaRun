// Isolated language, navigation and layout checks for the single-model build.
import AppKit
import WebKit

extension UICheck {
    /// A separate integration harness starts the owner app and writes a one-time
    /// read-only invite to the isolated links folder. Do not launch the owner here.
    func checkExternalOwner() async throws {
        guard let expected = ProcessInfo.processInfo.environment["MICARUN_CHECK_OWNER"],
              !expected.isEmpty else { throw CocoaError(.coderInvalidValue) }
        try await pickLanguage("zh-Hans")
        try await visit("queue")
        try await expect("externalApps == null")
        try await perform("document.querySelector('[data-action=observe]').click()")
        try await expect("externalApps?.length===1 && externalApps[0].workers>0 && externalApps[0].bits>0",tries:140)
        let value = try await js("return externalApps[0].name")
        guard value == expected else { throw CocoaError(.coderInvalidValue) }
        try await perform("$('observers').scrollIntoView({block:'center'})")
        try await captureApp("external")
        // Deliberately exit with an active status connection.
    }

    func check1907Usage() async throws {
        try await pickLanguage("en")
        try await visit("queue")
        let kit = try MicaRuntime(data:output.appendingPathComponent("external"),client:"ExampleApp")
        defer { kit.close() }
        _ = try await kit.ready()
        let writer = try MicaRuntime(invitation:try await kit.invite(name:"Writer",scopes:[.chat],
                                      maxQueued:2,memoryMiB:3072))
        defer { writer.close() }
        let share = try await StatusShare.open(kit,directory:output.appendingPathComponent("links"))
        defer { share.end() }
        try await perform("document.querySelector('[data-action=observe]').click()")
        try await expect("externalApps?.[0]?.clients?.some(x=>x.name==='Writer')===true",tries:120)
        for try await _ in try await writer.chat([ChatMessage(.user,"Say Hello. Private test marker 19x07")],
                                               options:.init(maxTokens:24,temperature:0)) {}
        try await expect("externalApps[0]?.clients?.some(x=>x.done===1&&x.outputTokens>0)===true",tries:120)
        view.window?.setContentSize(NSSize(width:900,height:600))
        for lang in AppLanguage.supported {
            try await pickLanguage(lang)
            try await visit("queue")
            try await expect("""
                $('observers').innerText.includes('Writer') && $('observers').innerText.includes('3 GiB') &&
                !$('observers').innerText.includes('observer-') && !JSON.stringify(externalApps).includes('19x07') &&
                $('observers').scrollWidth<=$('observers').clientWidth+1
                """)
            try await perform("$('observers').scrollIntoView({block:'center'})")
            try await checkSurface("usage-"+lang)
        }
        try await perform("document.querySelector('[data-action=disconnect]').click()")
        try await expect("externalApps.length===0 && !$('observers').innerText.includes('Writer')")
        _ = try await kit.releaseIdle()
        print("PASS observed guest usage in four locales with no private messages")
    }

    func checkKit() async throws {
        try await pickLanguage("zh-Hans")
        let kit = try MicaRuntime(data: output.appendingPathComponent("external"), client:"ExampleApp")
        defer { kit.close() }
        _ = try await kit.ready()
        try await visit("queue")
        try await perform("document.querySelector('[data-action=observe]').click()")
        try await expect("externalApps?.length===0")
        let share = try await StatusShare.open(kit, directory:output.appendingPathComponent("links"))
        defer { share.end() }
        try await perform("document.querySelector('[data-action=observe]').click()")
        try await expect("externalApps?.length===1 && $('observers').innerText.includes('ExampleApp')")
        _ = try await kit.warm()
        try await expect("externalApps[0]?.workers===1 && externalApps[0]?.bits===4")
        try await perform("$('observers').scrollIntoView({block:'center'})")
        try await captureApp("authorized")
        try await perform("document.querySelector('[data-action=disconnect]').click()")
        try await expect("externalApps.length===0")
        let result = try await kit.chat([ChatMessage(.user,"只回答你好。")], options:.init(maxTokens:28, temperature:0))
        var done = false
        for try await event in result where event.event == .done {
            done = event.cold == false && !(event.text ?? "").isEmpty
        }
        guard done else { throw CocoaError(.coderInvalidValue) }
        _ = try await kit.releaseIdle()
        try await visit("chat")
        try await expect("!profile.current && ready",tries:240)
        try await perform("setDraft('你好，用中文打声招呼。');$('send').click()")
        try await expect("chat.history.length===2 && !activeChat() && chat.history[1].task.status==='done'",tries:240)
        try await captureApp("chat")
        try await visit("settings")
        try await expect("!state.ssdCache && !$('ssdCache').checked && $('cacheUsage').innerText.includes('SSD')")
        try await perform("$('ssdCache').click()")
        try await expect("state.ssdCache && $('ssdCache').checked")
        try await visit("chat")
        try await expect("document.querySelector('.privacy').innerText.includes('SSD')")
        try await perform("newChat();setDraft('今天下雨。'.repeat(140)+'用一句话描述天气。');$('send').click()")
        try await expect("chat.history.length===2 && !activeChat() && chat.history[1].task.status==='done'",tries:240)
        for lang in ["zh-Hans","en","ja","ko"] {
            try await pickLanguage(lang)
            try await expect("$('ssdCache').checked && $('cacheUsage').innerText.includes('SSD') && $('cacheUsage').innerText.includes('1')")
            try await perform("$('ssdCache').scrollIntoView({block:'center'})")
            try await captureApp("cache-"+lang)
        }
        try await perform("$('ssdCache').click()")
        try await expect("!state.ssdCache && !$('ssdCache').checked && $('cacheUsage').innerText.includes('SSD')")
        try await perform("document.querySelector('[data-action=clearCache]').click()")
        try await expect("$('cacheUsage').innerText===L('SSD 已用 {0} · {1} 条缓存',mb(0),0)")
        print("PASS isolated desktop cache setting, four locales, clearing and default privacy")
    }

    func pickLanguage(_ id:String) async throws {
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
        // Offscreen Core Animation cannot composite the source-list material.
        // Use AppKit's regular selection for the snapshot so the selected
        // label stays visible. Keep the live selection and restore its style.
        let sidebar=chrome.split.splitViewItems[0].viewController.view
        let table=sidebarList(in:sidebar)
        let style=table?.selectionHighlightStyle
        table?.selectionHighlightStyle = .regular
        defer { if let style { table?.selectionHighlightStyle=style } }
        try await sleep(100)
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
            if let scroll=table?.enclosingScrollView?.contentView,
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

    // Seed the isolated UI library with one Auto candidate and one opt-in pack.
    func checkChatRouting() async throws {
        try await expect("!profile.current && profile.first && profile.sample?.tps>0",tries:180)
        try await pickLanguage("zh-Hans")
        try await visit("chat")
        try await expect("['qwen3-06-4bit','qwen25-0-5b-4bit'].every(usable) && $('model').value==='auto' && $('chatModelInfo').innerText===modelLabel(starter,4)")
        try await perform("""
            window.initialMenu=$('model');window.initialEditor=$('input');
            window.liveModels=[];
            window.evidence=new MutationObserver(()=>{
              const task=activeChat();
              if(task?.model && task.model!=='auto' && $('chatModelInfo').textContent.includes(modelLabel(task.model,task.bits)))liveModels.push(task.model);
            });
            evidence.observe($('chatModelInfo'),{childList:true});
            setDraft('你好，请用中文打个招呼。');$('send').click();
        """)
        try await expect("chat.history.length===2 && !activeChat() && chat.history[1].task.model===starter && chat.history[1].task.status==='done' && $('chatModelInfo').innerText.includes(modelLabel(starter,4))",tries:300)
        try await snap("first-auto")
        try await perform("setDraft('用中文写一个关于夏天的短句。');$('send').click()")
        try await expect("chat.history.length===4 && !activeChat() && chat.history[3].task.status==='done' && chat.history[3].task.model==='qwen3-06-4bit'",tries:300)
        try await expect("liveModels.includes('qwen3-06-4bit') && $('model')===initialMenu && $('input')===initialEditor && $('chatModelInfo').innerText===modelLabel('qwen3-06-4bit',4)")
        try await snap("next-auto")
        try await perform("setDraft('草稿保留');post('releaseIdle')")
        try await expect("!state.warm && $('chatModelInfo').innerText===L('上次使用 {0}',modelLabel('qwen3-06-4bit',4)) && $('input').value==='草稿保留'")
        try await snap("last-used")
        try await choose("model","qwen25-0-5b-4bit")
        try await expect("!$('chatModelInfo').innerText && $('input').value==='草稿保留'")
        try await perform("setDraft('请用一个词回答，天空是什么颜色？');$('send').click()")
        try await expect("chat.history.length===6 && !activeChat() && chat.history[5].task.status==='done' && chat.history[5].task.model==='qwen25-0-5b-4bit' && !$('chatModelInfo').innerText",tries:300)
        try await snap("manual")
        try await choose("model","auto")
        try await expect("$('chatModelInfo').innerText===L('发送时选择') && $('model')===initialMenu && $('input')===initialEditor")
        try await perform("evidence.disconnect()")
        print("PASS live local Auto routing, first Gemma, second Qwen, idle release and manual opt-in")
    }

    func checkCatalog() async throws {
        try await expect("!profile.current && profile.sample?.tps>0 && state.installed.filter(id=>!modelBy(id)?.system).join()===starter",tries:180)
        for layout in LocaleViewport.allCases {
            try await setViewport(layout)
            try await checkCatalog(prefix:layout == .regular ? "" : "compact-")
        }
        print("PASS model size, budget, source, download confirmation, desktop and API isolation in four languages")
    }

    private func checkCatalog(prefix:String) async throws {
        for lang in AppLanguage.supported {
            try await pickLanguage(lang)
            try await visit("models")
            try await perform("actions.resetFilters()")
            try await expect("models.filter(m=>m.publisher).length>=65 && document.querySelectorAll('[data-scale]').length===7")
            try await checkSurface("\(prefix)catalog-\(lang)")
            try await choose("kind","chat")
            try await perform("document.querySelector('[data-scale=\"0\"]').click()")
            try await expect("!!$('plan-qwen25-0-5b-4bit') && !!$('plan-llama-3-2-1b-4bit') && !$('plan-qwen25-72b-4bit')")
            try await checkSurface("\(prefix)small-\(lang)")
            try await captureApp("\(prefix)small-\(lang)")
            try await perform("document.querySelector('[data-scale=\"5\"]').click()")
            try await expect("document.querySelectorAll('.providerName').length===models.filter(m=>m.sizeB>40).length && !!$('plan-qwen25-72b-4bit')")
            try await checkSurface("\(prefix)large-\(lang)")
            try await captureApp("\(prefix)large-\(lang)")
            try await perform("const q=$('modelQuery'); q.focus(); q.value='72B'; q.dispatchEvent(new Event('input'))")
            try await expect("document.activeElement===$('modelQuery') && document.querySelectorAll('.providerName').length===3 && !$('plan-qwen25-72b-3bit')")
            try await expect("[...document.querySelectorAll('[data-memory]')].every(e=>e.classList.contains('overBudget')===overBudget(modelBy(e.dataset.memory)))")
            try await perform("$('fits').click()")
            try await expect("!document.querySelector('#libraryResults .overBudget') && [...document.querySelectorAll('#libraryResults .providerName')].length===models.filter(m=>m.sizeB===72&&!overBudget(m)).length")
            try await perform("$('fits').click();document.querySelector('.providerName[data-id=qwen25-72b-4bit]').click()")
            try await expect("$('dialog').open && $('dialog').innerText.includes('qwen25-72b-4bit') && document.querySelectorAll('#dialog .repoLinks [data-ref]').length===2 && document.querySelectorAll('#dialog .assetList [data-ref]').length>=8")
            try await checkSurface("\(prefix)source-\(lang)")
            try await captureApp("\(prefix)source-\(lang)")
            try await perform("$('dialog').close();document.querySelector('[data-action=download][data-id=qwen25-72b-3bit]').click()")
            try await expect("$('dialog').open && $('beginInstall').dataset.id==='qwen25-72b-3bit' && $('installSizes').innerText.includes('31.83') && $('installSizes').innerText.includes(memorySize(estimateFor('qwen25-72b-3bit'))) && !storeState.transfer")
            try await checkSurface("\(prefix)install-\(lang)")
            try await expect("$('installDetails').innerText.includes(riskMessage(modelBy('qwen25-72b-3bit'),3))")
            try await perform("$('dialog').close()")
            try await choose("plan-qwen25-72b-8bit","4")
            try await expect("estimateFor('qwen25-72b-8bit')===packInfo('qwen25-72b-8bit').reservations['4'] && document.querySelector('[data-memory=qwen25-72b-8bit]').innerText.includes(memorySize(estimateFor('qwen25-72b-8bit')))")
            try await choose("plan-qwen25-72b-8bit","auto")
            try await perform("actions.resetFilters()")
            try await choose("vendor","Meta")
            try await expect("document.querySelectorAll('.providerName').length===4 && !!$('plan-llama-3-3-70b-4bit')")
            try await choose("vendor","")
            try await choose("kind","asr")
            try await expect("$('catalogSizes').hidden && !!document.querySelector('.providerName[data-id=whisper-base]')")
            try await perform("actions.resetFilters()")
            try await visit("api")
            try await expect("$('api-chatModel').querySelectorAll('optgroup').length>=12 && $('api-chatModel').querySelector('option[value=qwen25-72b-4bit]')")
            try await choose("api-chatModel","qwen25-72b-4bit")
            try await expect("$('dialog').open && $('beginInstall').dataset.apiSlot==='chat' && current('chat',true)==='auto' && !storeState.transfer")
            try await perform("$('dialog').close()")
            try await expect("state.installed.filter(id=>!modelBy(id)?.system).join()===starter && state.installed.every(id=>id===starter||id==='apple-foundation'&&state.foundationStatus==='ready') && !storeState.transfer && !apiState.enabled")
        }
    }

    // Every language gets the same window, sidebar and appearance. Never
    // use the locale to select a compact or dark screenshot.
    private enum LocaleViewport: String, CaseIterable { case regular, compact }

    private func setViewport(_ layout:LocaleViewport) async throws {
        guard let window=view.window else { throw CocoaError(.coderInvalidValue) }
        let compact=layout == .compact
        window.setContentSize(compact ? NSSize(width:900,height:600) : NSSize(width:1160,height:770))
        window.appearance=NSAppearance(named:compact ? .darkAqua : .aqua)
        window.contentView?.layoutSubtreeIfNeeded()
        chrome.split.splitView.setPosition(compact ? 266 : 220,ofDividerAt:0)
        try await sleep(420)
    }

    // Compare fixed controls at the same viewport. Help text is free to wrap,
    // so compare columns and grouping rather than absolute page heights.
    private func localeLayout() async throws -> String {
        try await js("""
            const root=$('page'), layout={}, rect=e=>e.getBoundingClientRect();
            const title=root.querySelector('h2');
            if(title){
              const style=getComputedStyle(title);
              layout.title=[style.fontSize,style.fontWeight,style.letterSpacing,style.lineHeight];
            }
            for(const key of ['#input','#model','#preference','#modelQuery','#vendor','#kind','#support',
                              '.installedRow .precisionPicker','#interfaceLanguage','#idle','#adaptive',
                              '#presetChoice','#voiceLanguage','#voice','#motionFormat','#motionSeed','#step',
                              '#language','#asrModel','#ttsModel','#videoModel','#videoAsrModel','#generateModel',
                              '#api-chatModel','#api-ttsModel','#apiVoiceFilter','#exampleKind']){
              const e=root.querySelector(key);
              if(e)layout[key]=[rect(e).x,rect(e).width].map(Math.round);
            }
            for(const key of ['.welcome h2','.composer','#chatModelInfo','#send']){
              const e=root.querySelector(key);
              if(e)layout[key]=[rect(e).x,rect(e).y,rect(e).height].map(Math.round);
            }
            // Identical drafts should use the same line breaking in every UI language.
            const editor=root.querySelector('#input');
            if(editor){
              const text=editor.value, height=editor.style.height;
              try {
                editor.value="MicaRun  ·  "+"MicaRun-Offline-Model-Comparison-December-24-Workshop-Notes".repeat(2);
                resizeDraft();
                const css=getComputedStyle(editor);
                layout.draft=[css.fontSize,css.lineHeight,css.wordBreak,css.lineBreak,editor.scrollHeight];
              } finally {editor.value=text;editor.style.height=height;}
            }
            // A clean profile has no ASR weights. Lay out the real hold button
            // synchronously for this measurement only, without starting a mic.
            const talk=root.querySelector('#pushTalk');
            if(talk?.hidden){
              talk.hidden=false;
              try { layout.voice=[rect(talk).width,rect($('chatInference')).x].map(Math.round); }
              finally { talk.hidden=true; }
            }
            return JSON.stringify(layout);
            """)
    }

    private func localeFit() async throws -> String {
        try await js("""
            const modal=$('dialog').open,root=modal?$('dialog'):$('page'),issues=[];
            const sample=document.createElement('span');
            sample.style.cssText='position:fixed;visibility:hidden;white-space:pre;width:max-content';
            document.body.appendChild(sample);
            function measure(label){
              for(const group of root.querySelectorAll('.audioform,.resultActions,.motionOptions,.voicePick,.presetBar,.prompts,.importTools,#speechTools')){
                const controls=[...group.querySelectorAll('button,select,input,#motionCount,#count')].filter(e=>e.clientWidth);
                const centers=controls.map(e=>{const r=e.getBoundingClientRect();return r.top+r.height/2;});
                if(Math.max(...centers)-Math.min(...centers)>3)issues.push(label+' wrapped '+(group.id||group.className));
              }
              for(const el of root.querySelectorAll('select,#motionSeed')){
                if(!el.clientWidth)continue;
                const style=getComputedStyle(el);
                sample.style.font=style.font;
                sample.style.fontVariantNumeric=style.fontVariantNumeric;
                const space=el.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight);
                // A closed popup normally only needs room for its selected option.
                // Also exercise fixed choices that all become selected in place.
                const options=el.matches('#kind,#vendor,#support,#language,#step,#playback,#motionFormat,.sceneChoice select')
                  ?el.options:el.selectedOptions;
                for(const text of el.id==='motionSeed'?['4294967295']:Array.from(options,o=>o.text)){
                  sample.textContent=text;
                  const need=sample.getBoundingClientRect().width;
                  if(need>space+1)issues.push(label+' clipped '+el.id+' '+Math.ceil(need)+'/'+space);
                }
              }
              for(const el of root.querySelectorAll('small,button,label,select,p,code,.loaded,.recommended,.modelCount,.tags span,.thumb time')){
                if(el.getClientRects().length && el.textContent.trim() && parseFloat(getComputedStyle(el).fontSize)<12)
                  issues.push(label+' small type '+(el.id||el.className||el.tagName));
              }
            }
            // Render extra control states synchronously without changing saved
            // choices, requesting a download, using a microphone or starting a job.
            try {
              measure(route);
              if(!modal&&route==='tts'){
                const original={speech,localChoices};
                try {
                  for(const tts of [voiceFish,voiceQwen,voiceVox,voiceKokoro]){
                    localChoices={...original.localChoices,tts};
                    speech={...original.speech,text:'x'.repeat(4500),playback:'smooth'};
                    speechView();
                    measure(tts);
                  }
                } finally {speech=original.speech;localChoices=original.localChoices;speechView();}
              }
              if(!modal&&route==='asr'){
                const original=recognition;
                try {
                  recognition={...original,language:'es',task:{status:'started',id:'test',kind:'asr'}};
                  transcribe();
                  measure('transcribing');
                  recognition.task={status:'done',kind:'asr',text:'Sample',bits:16,model:current('asr')};
                  transcribe();
                  measure('transcribed');
                } finally {recognition=original;transcribe();}
              }
            } finally {sample.remove();}
            return issues.join(', ');
            """)
    }

    // A row can keep the same height while SwiftUI truncates the label.
    // Compare the actual, left-aligned cells at two widths within this run.
    // Exclude group headers, row backgrounds and the selection material.
    private func sidebarLabels(_ table:NSTableView) throws -> [Int:Data] {
        guard let screen=table.window else { throw CocoaError(.coderInvalidValue) }
        let scale=screen.backingScaleFactor
        let width=Int(ceil(chrome.split.splitViewItems[0].maximumThickness*scale))
        var labels:[Int:Data]=[:]
        for row in 0..<table.numberOfRows {
            guard let view=table.rowView(atRow:row,makeIfNecessary:false) else { throw CocoaError(.coderInvalidValue) }
            if view.isGroupRowStyle { continue }
            guard let cell=table.view(atColumn:0,row:row,makeIfNecessary:false), let layer=cell.layer,
                  let canvas=CGContext(data:nil,width:width,height:Int(ceil(cell.bounds.height*scale)),
                                      bitsPerComponent:8,bytesPerRow:0,space:CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue),
                  let bytes=canvas.data else { throw CocoaError(.coderInvalidValue) }
            canvas.scaleBy(x:scale,y:scale)
            layer.render(in:canvas)
            labels[row]=Data(bytes:bytes,count:canvas.bytesPerRow*canvas.height)
        }
        guard labels.count==SidebarState.pages.count else { throw CocoaError(.coderInvalidValue) }
        return labels
    }

    func checkLanguages() async throws {
        guard AppLanguage.resolve(["fr-FR", "ja-JP"]) == "ja",
              AppLanguage.resolve(["zh_Hant"]) == "zh-Hans",
              AppLanguage.resolve(["ko-KR"]) == "ko",
              AppLanguage.resolve(["fr"]) == "en",
              !AppLanguage.select("unsupported") else { throw CocoaError(.coderInvalidValue) }
        try await expect("!profile.current && voiceLoaded && !!windowInfo && profile.sample?.tps>0",tries:180)
        try await expect("!apiState.enabled && state.installed.filter(id=>!modelBy(id)?.system).join()===starter && state.installed.every(id=>id===starter||id==='apple-foundation'&&state.foundationStatus==='ready') && state.asrReserve===0")
        guard let window=view.window else { throw CocoaError(.coderInvalidValue) }
        var failures:[String]=[]
        for layout in LocaleViewport.allCases {
            let scheme=layout.rawValue
            try await setViewport(layout)
            let sidebar=chrome.split.splitViewItems[0].viewController.view
            let frame=window.frame, divider=sidebar.frame.width, editor=view.bounds.size
            var reference:[String:String]=[:], rowHeights:[CGFloat]=[]
            for lang in AppLanguage.supported {
                try await pickLanguage(lang)
                try await checkRuntimeText(lang)
                for page in SidebarState.pages.map(\.id)+["settings"] {
                    try await visit(page)
                    if page=="chat" {
                        try await expect("""
                            (()=>{
                              const hint=$('chatModelInfo'), select=$('model').closest('.model-select');
                              const heading=document.querySelector('.welcome');
                              if(!hint || !select || !heading || heading.querySelector('#helloModel,#starterHint'))return false;
                              const label=hint.getBoundingClientRect(), box=select.getBoundingClientRect();
                              return select.nextElementSibling===hint && hint.innerText===modelLabel(starter,4) &&
                                !heading.innerText.includes('Gemma') && hint.scrollWidth<=hint.clientWidth+1 &&
                                label.left>box.right && label.left-box.right<18 && Math.abs(label.top+label.bottom-box.top-box.bottom)<3;
                            })()
                            """)
                        try await expect("""
                            (()=>{
                              const original=state, greeting=profile.first, selected=chat.selected;
                              const id='qwen3-06-8bit', menu=$('model'), editor=$('input');
                              try {
                                profile.first=false;
                                state={...state,warm:'',installed:[starter,id]};
                                if(composerModelLabel(null)!==L('发送时选择'))return false;
                                state.warm=id;state.warmBits=8;state.precision=null;
                                if(composerModelLabel(null)!==L('已加载 {0}',modelLabel(id,8)))return false;
                                if(composerModelLabel({model:id,bits:4,precisionLevel:1})!==modelLabel(id,4)+' '+L('· 混合精度'))return false;
                                chat.selected=starter;
                                return !composerModelLabel(null)&&menu===$('model')&&editor===$('input');
                              } finally {profile.first=greeting;chat.selected=selected;state=original;}
                            })()
                            """)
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
                    let geometry=try await localeLayout(), fit=try await localeFit()
                    print("Locale",name,geometry,fit)
                    if !fit.isEmpty { failures.append("\(name): \(fit)") }
                    if let first=reference[page],first != geometry {
                        failures.append("\(name) changed column or title style: \(geometry) vs \(first)")
                    } else { reference[page]=geometry }
                    if window.frame != frame || sidebar.frame.width != divider || view.bounds.size != editor {
                        failures.append("\(name) resized window/sidebar/editor: \(window.frame) \(sidebar.frame.width) \(view.bounds.size)")
                    }
                    if page=="chat" {
                        guard let table=sidebarList(in:sidebar) else { throw CocoaError(.coderInvalidValue) }
                        let heights=(0..<table.numberOfRows).map { table.rect(ofRow:$0).height }
                        if !rowHeights.isEmpty && rowHeights != heights { failures.append("\(name) sidebar rows changed") }
                        else { rowHeights=heights }
                        if layout == .compact {
                            let labels=try sidebarLabels(table)
                            let minimum=chrome.split.splitViewItems[0].minimumThickness
                            chrome.split.splitView.setPosition(minimum,ofDividerAt:0)
                            try await sleep(300)
                            let narrow=try sidebarLabels(table)
                            let changed=labels.keys.filter { labels[$0] != narrow[$0] }.sorted()
                            if sidebar.frame.width != minimum || !changed.isEmpty {
                                failures.append("\(name) sidebar at \(sidebar.frame.width) pt, changed labels: \(changed)")
                            }
                            try await captureApp("sidebar-\(lang)")
                            chrome.split.splitView.setPosition(divider,ofDividerAt:0)
                            try await sleep(300)
                        }
                    }
                    if page=="chat" || page=="settings" { try await captureApp(name) }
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
                try await pressSceneButton(at:layout == .compact ? 0.25 : 0.72)
                try await expect("!!$('scene-chat') && !!$('scene-tts') && !!$('scene-asr')")
                do { try await checkSurface("\(scheme)-\(lang)-scenes") }
                catch { failures.append(error.localizedDescription) }
                let sceneFit=try await localeFit()
                if !sceneFit.isEmpty { failures.append("\(scheme)-\(lang)-scenes: \(sceneFit)") }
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
        print("PASS 4 locales: stable window, sidebar, controls and menus, preserved drafts, no automatic download")
    }
}
