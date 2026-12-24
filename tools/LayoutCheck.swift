// This file is part of the private UI test target only.
import AppKit
import WebKit

extension UICheck {
    var chrome: WindowChrome { (NSApp.delegate as! App).chrome }

    func visit(_ page:String) async throws {
        chrome.sidebar.select(page)
        try await expect("route==='\(page)' && document.querySelector('main').getAttribute('aria-label')===names[route]",tries:15)
        try await sleep(100)
        guard view.window?.title == (try await js("return names[route]")) else {
            throw NSError(domain:"Window",code:1,userInfo:[NSLocalizedDescriptionKey:"Unexpected toolbar title for \(page)"])
        }
    }

    func clickToolbar(_ name:String) async throws {
        guard let item=chrome.toolbar.items.first(where:{$0.itemIdentifier.rawValue==name}),item.isEnabled,
              NSApp.sendAction(item.action!,to:item.target,from:item) else {
            throw NSError(domain:"Window",code:1,userInfo:[NSLocalizedDescriptionKey:"Missing toolbar item \(name)"])
        }
        try await sleep(160)
    }

    // Keep these events in this process. Calling sendAction directly bypasses
    // AppKit hit testing and cannot detect a covered or detached toolbar item.
    func pressSceneButton(at fraction: CGFloat = 0.5) async throws {
        @MainActor func bounds(_ node: NSView) -> NSRect? {
            guard !node.isHidden else { return nil }
            if node.toolTip==L("按场景配置模型") || (node as? NSButton)?.title==L("场景") {
                return node.convert(node.bounds,to:nil)
            }
            for child in node.subviews {
                if let rect=bounds(child) { return rect }
            }
            return nil
        }
        guard let window=view.window, let frame=window.contentView?.superview,
              let rect=bounds(frame),rect.midY>window.contentLayoutRect.maxY,rect.width>0 else {
            throw NSError(domain:"Layout",code:2,userInfo:[NSLocalizedDescriptionKey:"Scene control missing from toolbar"])
        }
        let point=NSPoint(x:rect.minX+rect.width*fraction,y:rect.midY)
        let stamp=ProcessInfo.processInfo.systemUptime, number=window.windowNumber
        func event(_ type:NSEvent.EventType) throws -> NSEvent {
            guard let event=NSEvent.mouseEvent(with:type,location:point,modifierFlags:[],
                timestamp:stamp+(type == .leftMouseUp ? 0.05:0),windowNumber:number,
                context:nil,eventNumber:1,clickCount:1,pressure:1) else { throw CocoaError(.coderInvalidValue) }
            return event
        }
        let down=try event(.leftMouseDown)
        NSApp.postEvent(try event(.leftMouseUp),atStart:true)
        window.sendEvent(down)
        try await expect("$('dialog').open && $('scene')?.options.length===5",tries:12)
    }

    // The QA host holds the actual directory lock before the engine launches.
    // The child must fail cleanly and retry without replacing this web view.
    func checkSceneRecovery() async throws {
        defer { releaseTestLibrary() }
        guard libraryLock >= 0 else { throw CocoaError(.fileLocking) }
        try await expect("libraryBusy && !ready && document.querySelector('#banner [data-action=retryLibrary]')")
        try await perform("setDraft('场景草稿');window.retryFailures=0;const receiveItem=mica.receive;mica.receive=e=>{if(e.libraryBusy)retryFailures++;return receiveItem(e)}")
        for lang in AppLanguage.supported {
            try await pickLanguage(lang)
            try await visit("chat")
            try await pressSceneButton()
            try await expect("$('sceneBody').innerText.includes(engineError()) && !document.querySelector('[data-action=applyScene],[data-action=sceneDownload]')")
            try await checkSurface("busy-"+lang)
            try await perform("$('dialog').close()")
        }
        try await visit("models")
        try await perform("document.querySelector('[data-action=scenes]').click()")
        try await expect("$('dialog').open && $('scene') && !ready")
        try await perform("""
            window.scenePicker=$('scene')
            scenePicker.value='code'
            scenePicker.dispatchEvent(new Event('change'))
            document.querySelector('#sceneBody [data-action=retryLibrary]').click()
            """)
        try await expect("retryFailures===1 && libraryBusy && !ready && $('scene')===scenePicker && $('scene').value==='code'")
        releaseTestLibrary()
        try await perform("document.querySelector('#sceneBody [data-action=retryLibrary]').click()")
        try await expect("""
            ready && !lastError && !libraryBusy && state.installed.includes(starter) &&
            $('scene')===scenePicker && $('scene').value==='code' && !!$('scene-chat') &&
            !document.querySelector('[data-action=retryLibrary]') && !storeState.transfer
            """)
        // A removed preset must not be silently replaced by the first option.
        try await perform("scenePicks.chat='missing-preset';sceneDialog()")
        try await expect("$('scene-chat').value==='' && document.querySelector('[data-action=applyScene]').disabled && !document.querySelector('[data-action=sceneDownload]')")
        try await perform("const menu=$('scene-chat');menu.value=starter;menu.dispatchEvent(new Event('change'))")
        try await expect("!document.querySelector('[data-action=applyScene]').disabled")
        try await perform("$('dialog').close()")
        try await visit("chat")
        try await expect("$('input').value==='场景草稿' && !storeState.transfer && ready")
    }

    private func requireLayout(_ ok:Bool,_ detail:String) throws {
        if !ok { throw NSError(domain:"Layout",code:1,userInfo:[NSLocalizedDescriptionKey:detail]) }
    }

    func sidebarList(in node:NSView) -> NSTableView? {
        if let table=node as? NSTableView { return table }
        for child in node.subviews {
            if let table=sidebarList(in:child) { return table }
        }
        return nil
    }

    func checkSurface(_ name:String) async throws {
        guard let window=view.window else { throw CocoaError(.coderInvalidValue) }
        try await sleep(160)
        let viewport=view.convert(view.bounds,to:nil)
        try requireLayout(viewport.maxY<=window.contentLayoutRect.maxY+1 && viewport.minY>=0,
                          "\(name) web view overlaps the toolbar or window edge")
        let findings = try await js("""
            const dialog=$('dialog'), errors=[];
            const surface=dialog.open?dialog:$('page');
            const tag=x=>x.id||x.dataset.action||x.className||x.tagName;
            const nodes=surface.querySelectorAll('button,input,select,textarea,.box,.field,.scroll,.installedRow,.conversation,.composer,.model-actions,.voicePick,.catalogToolbar');
            if(dialog.open && !dialog.getAttribute('aria-labelledby')) errors.push('unnamed dialog');
            for(const x of nodes){
              const r=x.getBoundingClientRect(),w=r.width,h=r.height;
              if(!w||!h)continue;
              if(r.left<-1||r.right>innerWidth+1)errors.push('outside: '+tag(x));
              if(!x.matches('input,select,textarea') && x.scrollWidth>x.clientWidth+1)
                errors.push('overflow: '+tag(x)+' '+x.scrollWidth+'/'+x.clientWidth);
              if(x.matches('button,select') && !x.innerText.trim()&&!x.title&&!x.getAttribute('aria-label'))
                errors.push('unnamed: '+tag(x));
              if(x.matches('button,select') && (w<20 || h<20))errors.push('hit area: '+tag(x));
            }
            for(const x of surface.querySelectorAll('.installedRow,.composer .row,.voicePick,.model-actions,.catalogToolbar,.presetBar,.segments')){
              const rects=[...x.children].map(c=>c.getBoundingClientRect()).filter(r=>r.width&&r.height);
              for(const [i,a] of rects.entries())for(const b of rects.slice(i+1))
                if(Math.min(a.right,b.right)-Math.max(a.left,b.left)>1&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)
                  errors.push('overlap: '+tag(x));
            }
            if(!dialog.open){
              const primary=document.querySelector('.composer,#speakActions button.primary');
              if(primary?.getBoundingClientRect().bottom>innerHeight+1)errors.push('primary offscreen');
            }
            return [...new Set(errors)].join(', ');
            """)
        print("Window",name,window.frame.size,"content",view.frame.size,findings)
        try await snap(name)
        fflush(stdout)
        try requireLayout(findings.isEmpty,"\(name): \(findings)")
    }

    private func activateShortcut(_ key:String) async throws {
        let items=NSApp.mainMenu?.items.flatMap { $0.submenu?.items ?? [] } ?? []
        guard let item=items.first(where:{$0.keyEquivalent==key && $0.keyEquivalentModifierMask == .command}),
              let action=item.action,NSApp.sendAction(action,to:item.target,from:item) else {
            throw NSError(domain:"Layout",code:2,userInfo:[NSLocalizedDescriptionKey:"Missing ⌘\(key)"])
        }
        try await sleep(260)
    }

    func checkLayout() async throws {
        try await expect("!profile.current && voiceLoaded && !!windowInfo && profile.sample?.tps>0",tries:180)
        guard let window=view.window else { throw CocoaError(.coderInvalidValue) }
        let split=chrome.split.splitView
        let sidebar=chrome.split.splitViewItems[0].viewController.view
        guard let list=sidebarList(in:sidebar) else { throw CocoaError(.coderInvalidValue) }
        print("Native sidebar",list.numberOfRows,"rows; selected",list.selectedRow)
        try requireLayout(list.numberOfRows>=10 && list.selectedRow>=0,"Missing sidebar rows or selection")
        // Exercise a real native row change and verify the round trip to WebKit.
        list.selectRowIndexes(IndexSet(integer:list.selectedRow+1),byExtendingSelection:false)
        try await expect("route==='asr'",tries:10)
        try requireLayout(chrome.sidebar.selection=="asr","Sidebar and page out of sync")
        for (i,page) in SidebarState.pages.enumerated() {
            try await activateShortcut(String(i+1))
            try await expect("route==='\(page.id)'",tries:6)
        }
        try await activateShortcut(",")
        try await expect("route==='settings'")
        try await activateShortcut("f")
        try await expect("route==='models' && document.activeElement===$('modelQuery')",tries:10)
        try await visit("generate")
        try await perform("""
            window.downloadButton=$('motionAction').querySelector('[data-action=download]');
            downloadButton.focus();for(let i=0;i<12;i++)post('status')
            """)
        try await sleep(1150)
        try await expect("downloadButton.isConnected && document.activeElement===downloadButton",tries:3)
        try await visit("queue")
        try await perform("""
            window.canCancel=(()=>{
              const saved=jobs;
              jobs=[{id:'ui',status:'started',kind:'chat',label:'排队中'}];
              updateQueue();
              const cancel=$('joblist').querySelector('button');cancel.focus();
              updateQueue();const stable=document.activeElement===cancel;
              jobs[0].label='生成中';updateQueue();
              const moved=stable&&document.activeElement.dataset.id==='ui';
              jobs=saved;updateQueue();
              return moved;
            })()
            """)
        try await expect("canCancel",tries:2)
        let cases:[(NSSize,String,Bool,CGFloat)]=[
            (NSSize(width:1320,height:840),"wide",true,196),
            (NSSize(width:1160,height:770),"regular",false,226),
            (NSSize(width:900,height:600),"compact",true,226),
            (NSSize(width:900,height:600),"tight",false,286)
        ]
        for (size,label,dark,width) in cases {
            window.setContentSize(size)
            window.appearance=NSAppearance(named:dark ? .darkAqua : .aqua)
            window.contentView?.layoutSubtreeIfNeeded()
            split.setPosition(width,ofDividerAt:0)
            try await sleep(500)
            try requireLayout((196...286).contains(sidebar.frame.width) && view.frame.width>=627,
                              "Sidebar bounds \(sidebar.frame) with web view \(view.frame)")
            try requireLayout(list.rect(ofRow:1).height>=20 && list.rect(ofRow:9).maxY<=list.visibleRect.maxY,
                              "Native sidebar needs scrolling to reach primary destinations")
            for page in SidebarState.pages.map(\.id)+["settings"] {
                try await visit(page)
                try await checkSurface(label+"-"+page)
            }
        }
        try await visit("chat")
        try await clickToolbar("scenes")
        try await expect("$('dialog').open && !!$('scene')")
        try await checkSurface("scene")
        let menuItems=NSApp.mainMenu?.items.flatMap { $0.submenu?.items ?? [] } ?? []
        let newChat=menuItems.first { $0.keyEquivalent=="n" }
        let app=NSApp.delegate as! App
        try requireLayout(newChat.map { !app.validateMenuItem($0) } == true, "New Chat available behind a dialog")
        try requireLayout(chrome.sidebar.locked && !chrome.toolbar.items.contains(where:{$0.itemIdentifier.rawValue=="new" && $0.isEnabled}),
                          "Toolbar remains enabled beneath the dialog")
        try await perform("$('dialog').close()")
        try requireLayout(newChat.map { app.validateMenuItem($0) } == true, "Menu failed to unlock")
        try await clickToolbar("memory")
        try await expect("$('dialog').open && !!document.querySelector('.memoryChoices')")
        try await checkSurface("memory")
        try await perform("$('dialog').close()")
        try await visit("models")
        try await perform("document.querySelector('.providerName').click()")
        try await checkSurface("provider")
        try await expect("document.activeElement.dataset.action==='close'")
        try await perform("document.querySelector('.assetList').open=true")
        try await checkSurface("provider-files")
        try await perform("$('dialog').close()")
        try await visit("chat")
        try await perform("profile.first=false;chat.selected=starter;syncChatModels();renderProfile();setDraft('这是一份保留的草稿。');$('input').setSelectionRange(2,4)")
        chrome.split.toggleSidebar(nil)
        try await sleep(460)
        try await expect("innerWidth>840 && $('input').value===chat.draft && $('input').selectionStart===2 && $('input').selectionEnd===4",tries:6)
        try await checkSurface("collapsed")
        chrome.split.toggleSidebar(nil)
        try await sleep(460)
        try await expect("innerWidth<770 && $('input').value===chat.draft",tries:6)
        try await clickToolbar("new")
        try await expect("chats.length===2 && !chat.draft && !activeChat()")
        try await checkSurface("new-chat")
        try requireLayout(chrome.sidebar.threads.count==1 && chrome.sidebar.threads[0].title.contains("保留的草稿"),
                          "Previous draft missing from sidebar")
        chrome.sidebar.select(chrome.sidebar.threads[0].id)
        try await expect("chat===chats[1] && $('input').value==='这是一份保留的草稿。'")
        print("PASS native window, sidebar, shortcuts, dialogs, layout and draft preservation")
    }
}
