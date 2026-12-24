// Compiled only for the isolated UI_CHECKS app. No global key events, input
// source changes, microphone access or accessibility privileges.
import AppKit
import WebKit

@MainActor
private final class PopupMonitor: NSObject {
    private var menu: NSMenu?
    private var began: Date?
    private(set) var duration: TimeInterval = 0
    private(set) var closedByTest = false
    var trace: [String] = []
    private(set) var inactiveKeyLoss = false
    weak var window: NSWindow?
    @objc private func record(_ note: Notification) {
        guard let began else { return }
        if !closedByTest && note.name == NSWindow.didResignKeyNotification && !NSApp.isActive {
            inactiveKeyLoss=true
        }
        trace.append("\(Int(-began.timeIntervalSinceNow*1000))ms \(note.name.rawValue) active=\(NSApp.isActive) key=\(window?.isKeyWindow == true) event=\(NSApp.currentEvent?.type.rawValue ?? 0)")
    }
    override init() {
        super.init()
        let center = NotificationCenter.default
        for name in [NSApplication.didResignActiveNotification,NSApplication.didBecomeActiveNotification,
                     NSWindow.didResignKeyNotification, NSWindow.didBecomeKeyNotification] {
            center.addObserver(self,selector:#selector(record),name:name,object:nil)
        }
        center.addObserver(self, selector: #selector(opened), name: NSMenu.didBeginTrackingNotification, object: nil)
        center.addObserver(self, selector: #selector(closed), name: NSMenu.didEndTrackingNotification, object: nil)
    }
    @objc private func opened(_ note: Notification) {
        guard menu == nil, let popup = note.object as? NSMenu else { return }
        began = Date()
        menu = popup
        record(note)
    }
    @objc private func closed(_ note: Notification) {
        guard let popup = note.object as? NSMenu, popup === menu, let began else { return }
        record(note)
        duration = Date().timeIntervalSince(began)
        menu = nil
    }
    @objc func finish() {
        closedByTest = menu != nil
        menu?.cancelTracking()
    }
}

extension UICheck {
    private func checkMenu(_ id: String, seconds: Double, change: String = "", retry: Int = 0) async throws {
        try await perform("""
            window.picker=$('\(id)');picker.scrollIntoView({block:'center'});
            window.originalChoice=picker.value;
            """)
        let raw = try await view.evaluateJavaScript("(()=>{const b=picker.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]})()")
        guard let position=raw as? [CGFloat], let window=view.window else { throw CocoaError(.coderInvalidValue) }
        let point=view.convert(NSPoint(x:position[0],y:position[1]),to:nil)
        let monitor=PopupMonitor()
        monitor.window=window
        let timer=Timer(timeInterval:seconds,target:monitor,selector:#selector(PopupMonitor.finish),userInfo:nil,repeats:false)
        RunLoop.main.add(timer,forMode:.common)
        defer { timer.invalidate() }
        _=try await js("""
            window.traceMenu=[];window.pickerDisturbed=false;
            const begin=performance.now(),snapshot=()=>[Math.round(performance.now()-begin),menuOpen(),
              picker.isConnected,picker.disabled,document.activeElement?.id,document.hasFocus(),pagePending,pendingSpeech.length];
            window.watchMenu=new MutationObserver(rows=>{
                if(menuOpen())pickerDisturbed=true;
                traceMenu.push(['picker changed',rows.length,...snapshot()]);
            });
            watchMenu.observe(picker,{attributes:true,childList:true,subtree:true});
            window.monitorMenu=setInterval(()=>{
                const row=snapshot();
                if(!traceMenu.length||traceMenu.at(-1).slice(-7).join()!==row.slice(-7).join())traceMenu.push(row);
            },35);
            for(let n=0;n<8;n++)setTimeout(()=>post('status'),150+70*n);
            setTimeout(()=>{\(change)},320)
            """)
        for event in [NSEvent.EventType.leftMouseDown,.leftMouseUp] {
            guard let mouse=NSEvent.mouseEvent(with:event,location:point,modifierFlags:[],
                timestamp:ProcessInfo.processInfo.systemUptime,windowNumber:window.windowNumber,
                context:nil,eventNumber:1,clickCount:1,pressure:1) else { throw CocoaError(.coderInvalidValue) }
            if event == .leftMouseDown { view.mouseDown(with:mouse) } else { view.mouseUp(with:mouse) }
        }
        try await sleep(Int(seconds*1000)+480)
        // WebKit can dispatch the final NSMenu notification later than the
        // cancellation timer when the QA window is in the background. Only
        // wait for a cancellation already initiated by the test. Retain the
        // actual measured duration and the existing early-dismissal checks.
        for _ in 0..<60 where monitor.closedByTest && monitor.duration == 0 {
            try await sleep(50)
        }
        print("Native menu",id,"duration",monitor.duration,"dismissed by test",monitor.closedByTest)
        let trace=try await js("clearInterval(monitorMenu);watchMenu.disconnect();return JSON.stringify(traceMenu.slice(0,12))")
        guard monitor.closedByTest && monitor.duration>seconds-0.35 else {
            print("Tracking events",monitor.trace.prefix(15),"DOM",trace)
            // A background AppKit menu can lose its key window to an
            // unrelated desktop interaction. Count no partial trials. Retry
            // only when the same picker stayed mounted and unchanged and
            // AppKit recorded a genuine inactive-window focus loss.
            let untouched=try await js("return !pickerDisturbed && picker.isConnected && !picker.disabled && picker.value===originalChoice")
            if !monitor.closedByTest && monitor.inactiveKeyLoss && untouched=="true" && retry<3 {
                print("Inconclusive inactive-window trial, repeating",id,retry+1)
                try await expect("!pagePending && !menuOpen() && !pendingSpeech.length")
                if id=="model" { try await perform("setDraft('')") }
                try await checkMenu(id,seconds:seconds,change:change,retry:retry+1)
                return
            }
            throw NSError(domain:"Input",code:1,userInfo:[NSLocalizedDescriptionKey:"Popup closed early: \(id)"])
        }
        try await expect("!pickerDisturbed && !pagePending && !menuOpen() && $('\(id)')?.value===originalChoice")
        if change.isEmpty { try await expect("picker===$('\(id)')") }
    }

    // Direct delivery confines the native key press to this QA editor.
    private func pressReturn(shift:Bool=false) throws {
        guard let window=view.window else { throw CocoaError(.coderInvalidValue) }
        for kind in [NSEvent.EventType.keyDown,.keyUp] {
            guard let event=NSEvent.keyEvent(with:kind,location:.zero,modifierFlags:shift ? [.shift] : [],
                timestamp:ProcessInfo.processInfo.systemUptime,windowNumber:window.windowNumber,context:nil,
                characters:"\r",charactersIgnoringModifiers:"\r",isARepeat:false,keyCode:36) else {
                throw CocoaError(.coderInvalidValue)
            }
            if kind == .keyDown { view.keyDown(with:event) } else { view.keyUp(with:event) }
        }
    }

    func checkInput() async throws {
        try await expect("!profile.current && voiceLoaded && profile.sample?.tps>0",tries:170)
        _=view.window?.makeFirstResponder(view)
        try await perform("""
            go('chat');
            window.editor=$('input');window.initialSelect=$('model');
            window.interrupted=0;window.sizes=0;window.prevJobs=jobs.length;
            editor.addEventListener('blur',()=>interrupted++);
            window.watchSizes=new MutationObserver(rows=>sizes+=rows.length);
            watchSizes.observe(editor,{attributes:true,attributeFilter:['style']});
            window.enter=(el,extra={})=>el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true,...extra}));
            window.reordered=()=>Object.fromEntries(Object.entries(state.precisionLibrary).reverse()
              .map(([k,v])=>[k,Object.fromEntries(Object.entries(v).reverse())]));
            """)
        try await expect("document.activeElement===editor&&sameData(reordered(),state.precisionLibrary)&&!sameData([1,2],[2,1])")
        guard let client=view.inputContext?.client ?? (view as AnyObject as? NSTextInputClient) else {
            throw CocoaError(.featureUnsupported)
        }
        let range=NSRange(location:NSNotFound,length:0)
        func mark(_ text:String) {
            client.setMarkedText(text,selectedRange:NSRange(location:text.utf16.count,length:0),replacementRange:range)
        }
        mark("ni")
        try await expect("editor.value==='ni' && composing===editor && !chat.draft && $('send').disabled")
        try await perform("""
            enter(editor);enter(editor,{isComposing:true});$('send').click();
            for(let i=0;i<24;i++)post('status');
            mica.receive({...state,precisionLibrary:reordered()});
            mica.receive({...state,adaptive:!state.adaptive});
            mica.receive({...state,adaptive:!state.adaptive});
            """)
        try await sleep(3250)
        try await expect("$('input')===editor && $('model')===initialSelect && !interrupted && !sizes && composing===editor && jobs.length===prevJobs")
        mark("nihao")
        try await expect("editor.value==='nihao' && !chat.draft")
        client.insertText("你好",replacementRange:range)
        try await expect("editor.value==='你好' && chat.draft==='你好' && !composing && !pagePending && !$('send').disabled && !interrupted")
        // Read the injected change in the same turn. A real status reply can
        // legitimately switch the test option back to Auto at any moment.
        let precisionApplied=try await js("""
            watchSizes.disconnect();
            editor.setSelectionRange(1,1);
            const library=reordered();library[starter]={...library[starter],mode:'4'};
            mica.receive({...state,precisionLibrary:library});
            return Array.from(initialSelect.options).some(o=>o.value===starter&&o.text.includes('4 位'));
            """)
        guard precisionApplied=="true" else {
            throw NSError(domain:"Input",code:2,userInfo:[NSLocalizedDescriptionKey:"Picker missed the change to 4-bit precision"])
        }
        try await perform("post('status')")
        try await expect("editor===$('input')&&editor.selectionStart===1&&editor.selectionEnd===1&&!interrupted&&initialSelect===$('model')",tries:2)
        mark("zhong")
        try await expect("composing===editor && editor.value==='你zhong好'")
        client.insertText("中",replacementRange:range)
        try await expect("chat.draft==='你中好' && editor.value===chat.draft && editor.selectionStart===2")
        try await perform("""
            window.shift=enter(editor,{shiftKey:true});
            editor.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));
            editor.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true}));
            enter(editor);
            """)
        try await expect("shift && jobs.length===prevJobs && chat.draft==='你中好' && !interrupted")
        try await perform("editor.setSelectionRange(3,3)")
        try pressReturn(shift:true)
        try await expect("editor.value==='你中好\\n' && chat.draft===editor.value && jobs.length===prevJobs",tries:8)
        try pressReturn()
        try await expect("chat.history[0]?.text==='你中好' && jobs.length===prevJobs+1 && !editor.value")
        try await expect("!activeChat()&&!$('model').disabled",tries:170)
        try await expect("chat.history.at(-1)?.task?.status==='done' && $('chatModelInfo').innerText.includes(modelLabel(chat.history.at(-1).task.model,chat.history.at(-1).task.bits))")
        try await expect("(()=>{const old=state;try{state={...state,warm:''};const t=chat.history.at(-1).task;return composerModelLabel(null)===L('上次使用 {0}',modelLabel(t.model,t.bits));}finally{state=old;}})()")
        try await snap("resolved-model")
        try await perform("editor.focus()")
        mark("pin")
        try await expect("editor.value==='pin' && !chat.draft")
        try await perform("handoff('和听写内容','chat','听写内容',{thread:chat,dictate:true})")
        try await expect("editor.value==='pin' && composing===editor && pendingSpeech.length===1 && !chat.draft")
        client.insertText("拼音",replacementRange:range)
        try await expect("chat.draft==='拼音和听写内容' && editor.value===chat.draft && !pendingSpeech.length && !pagePending")
        try await perform("setDraft('第一行\\n'.repeat(20));editor.setSelectionRange(25,25);editor.scrollTop=92;window.longTop=editor.scrollTop;post('status')")
        try await expect("editor.clientHeight===160 && editor.scrollTop===longTop && editor.selectionStart===25 && editor===document.activeElement")
        try await snap("long-draft")
        try await perform("setDraft('')")
        try await expect("editor.clientHeight===54 && $('send').disabled")
        try await checkMenu("model",seconds:4.1,change:"mica.receive({...state,adaptive:!state.adaptive});handoff('听写','chat','听写内容',{thread:chat,dictate:true})")
        try await expect("!pendingSpeech.length && chat.draft==='听写' && editor.value==='听写'")

        try await pressSceneButton()
        try await checkMenu("scene",seconds:1.45)
        try await checkMenu("scene-chat",seconds:1.45)
        try await perform("document.querySelector('#dialog [data-action=close]').click()")
        try await expect("!$('dialog').open && editor===$('input') && editor.value==='听写'")

        try await perform("go('models');$('modelQuery').focus();window.searchBox=$('modelQuery')")
        mark("tongyi")
        try await expect("composing===searchBox")
        try await perform("post('status');post('refreshProfile')")
        try await expect("searchBox===$('modelQuery') && searchBox.value==='tongyi' && !libraryFilters.query")
        client.insertText("通义",replacementRange:range)
        try await expect("libraryFilters.query==='通义' && $('modelQuery').value==='通义' && !pagePending")
        try await perform("actions.resetFilters()")
        try await checkMenu("plan-qwen3-06-4bit",seconds:1.45,change:"post('refreshProfile')")
        for (route,id) in [("asr","asrModel"),("tts","ttsModel"),("video","videoModel"),("generate","generateModel"),("api","api-chatModel"),("settings","idle"),("settings","interfaceLanguage")] {
            try await perform("go('\(route)')")
            try await checkMenu(id,seconds:1.25)
        }
        try await perform("go('tts');$('script').focus();window.manuscript=$('script')")
        mark("zaijian")
        try await expect("composing===manuscript")
        try await perform("post('status');mica.receive({...state,paused:true});mica.receive({...state,paused:false})")
        try await expect("$('script')===manuscript && composing===manuscript")
        client.insertText("再见",replacementRange:range)
        try await expect("speech.text==='再见' && $('script')===manuscript && manuscript.value==='再见' && !pagePending")
        try await perform("""
            manuscript.value='语音文稿。\\n'.repeat(90);manuscript.dispatchEvent(new Event('input'));
            manuscript.setSelectionRange(82,87,'backward');manuscript.scrollTop=130;
            window.manuscriptTop=manuscript.scrollTop;refreshPage()
            """)
        try await expect("$('script')===manuscript && $('script').value===speech.text && $('script').selectionStart===82 && $('script').selectionEnd===87 && $('script').selectionDirection==='backward' && $('script').scrollTop===manuscriptTop && document.activeElement===$('script')")
        print("PASS native marked text, middle insertion, Return, dictation, drafts, search and 11 pop-ups")
    }
}
