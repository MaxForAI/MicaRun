// Runs in an isolated preview. The voice comes from a synthetic audio fixture.
import AppKit
import WebKit
import CoreText

extension UICheck {
    private func samplePDF() throws {
        var rect=CGRect(x:0, y:0, width:540, height:310)
        let file=output.appendingPathComponent("Sample.pdf")
        guard let pdf=CGContext(file as CFURL,mediaBox:&rect,nil) else { throw CocoaError(.fileWriteUnknown) }
        for text in ["Budget review. The agreed budget is 250 dollars.", "Alice will send the cobalt report on Monday."] {
            pdf.beginPDFPage(nil)
            pdf.textPosition=CGPoint(x:30,y:210)
            let line=NSAttributedString(string:text,attributes:[.font:NSFont.systemFont(ofSize:15)])
            CTLineDraw(CTLineCreateWithAttributedString(line),pdf)
            pdf.endPDFPage()
        }
        pdf.closePDF()
        let pages=try LocalDocument.extract(file)
        guard pages.count==2, (pages.last?["text"] as? String)?.contains("cobalt")==true else {
            throw CocoaError(.fileReadCorruptFile)
        }
    }

    func checkNotes() async throws {
        try await expect("!profile.current && state.installed.includes('whisper-base') && state.installed.includes('qwen3-06-4bit')",tries:300)
        try await pickLanguage("zh-Hans")
        try await visit("asr")
        try await perform("""
            window.eventsQA=[];
            window.mica.receive=e=>{if(e.event==='playing')eventsQA.push(e);receive(e)};
            remember('asr','whisper-base');post('checkNoteAudio',{id:key()})
            """)
        try await expect("recognition.file?.name.endsWith('.wav')")
        let chinese=ProcessInfo.processInfo.environment["MICARUN_TEST_NOTE_LANGUAGE"]=="zh"
        let code=chinese ? "zh" : "en"
        try await perform("recognition.language='\(code)';document.querySelector('[data-action=transcribe]').click()")
        try await expect("recognition.task?.noteKey && document.querySelector('[data-action=viewNote]')",tries:450)
        try await perform("document.querySelector('[data-action=viewNote]').click()")
        try await expect("route==='notes' && notebook.current?.audio && notebook.current.digest.actions.length && document.querySelector('[data-action=hearNote]')")
        try await snap("meeting")
        if chinese {
            try await perform("$('noteQuery').value='下午三点';noteSearch()")
            try await expect("notebook.hits.length>0 && document.querySelector('.noteRow')")
            try await perform("window.timeHits=notebook.hits.map(r=>r.ms);$('noteQuery').value='';noteSearch()")
            try await expect("!notebook.hits.length")
            try await perform("$('noteQuery').value='下午3 点';noteSearch()")
            try await expect("notebook.hits.length>0 && JSON.stringify(notebook.hits.map(r=>r.ms))===JSON.stringify(timeHits)")
            try await perform("$('noteQuery').value='';noteSearch()")
            try await expect("document.querySelector('[data-tab=original]')")
        }
        try await perform("document.querySelector('[data-tab=original]').click()")
        try await perform("""
            window.passage=notebook.current.rows.findIndex(r=>r.from>=2500 && r.to-r.from>900);
            document.querySelector('[data-action=hearNote][data-i="'+passage+'"]').click()
            """)
        try await expect("eventsQA.some(e=>e.id==='note-'+notebook.current.key+'-'+passage && Math.abs(e.position-notebook.current.rows[passage].from)<200)")
        try await perform("stopNoteAudio();document.querySelector('[data-tab=actions]').click()")
        try await perform("document.querySelector('[data-note-check]').click()")
        try await expect("notebook.current.checked.length===1 && document.querySelector('.noteLine.checked')")
        try await perform("document.querySelector('[data-action=saveNote]').click()")
        let meeting=chinese ? "产品发布周会" : "Quarterly Review"
        try await perform("$('noteAudio').click();$('noteTitle').value='\(meeting)';$('noteTitle').dispatchEvent(new Event('input'));document.querySelector('[data-action=commitNote]').click()")
        try await expect("notebook.current.saved && notebook.current.audio && notebook.current.expires && notebook.current.title==='\(meeting)'")
        try await snap("meeting-tasks")
        try await perform("document.querySelector('[data-action=exportNote]').click()")
        let markdown=try String(contentsOf:output.appendingPathComponent("MicaRun.md"),encoding:.utf8)
        guard markdown.contains("- [x] **"),markdown.contains("## 逐字稿"),markdown.contains(meeting) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        try await perform("document.querySelector('[data-action=notesBack]').click()")
        try await expect("!notebook.current && $('noteList').innerText.includes('\(meeting)')")
        let query=chinese ? "預算" : "report"
        try await perform("$('noteQuery').value='\(query)';noteSearch()")
        try await expect("notebook.hits.length>0")
        try await perform("document.querySelector('.noteRow').click()")
        try await expect("notebook.current.saved && document.querySelector('.noteLine.target')")
        try await perform("document.querySelector('.noteLine.target [data-action=hearNote]').click()")
        try await expect("eventsQA.filter(e=>e.id).length===2 && !eventsQA.some(e=>e.path)")
        try await perform("stopNoteAudio();document.querySelector('[data-action=saveNote]').click()")
        try await expect("$('noteDays').value==='keep' && $('noteAudio').checked")
        try await choose("noteDays","0")
        try await perform("$('noteAudio').click();document.querySelector('[data-action=commitNote]').click()")
        try await expect("$('confirmForgetAudio') && notebook.current.audio")
        try await perform("$('confirmForgetAudio').click()")
        try await expect("!notebook.current.audio && notebook.current.checked.length===1 && notebook.current.expires===0 && !document.querySelector('[data-action=hearNote]')")
        try await perform("document.querySelector('[data-action=notesBack]').click()")
        try samplePDF()
        try await perform("post('checkDocument')")
        try await expect("notebook.current?.kind==='document' && notebook.current.rows[1].page===2")
        try await perform("document.querySelector('[data-tab=ask]').click()")
        try await perform("""
            $('noteModel').value='qwen3-06-4bit';$('noteModel').dispatchEvent(new Event('change'));
            $('noteQuestion').value='Who will send the cobalt report?';
            $('noteQuestion').dispatchEvent(new Event('input'));
            document.querySelector('[data-action=askNote]').click();
            """)
        try await expect("notebook.answer?.status==='done' && notebook.answer.references[0]===1 && $('noteReply').innerText.length>0 && $('noteSources').innerText.includes('cobalt')",tries:380)
        try await snap("ask")
        try await perform("document.querySelector('#noteSources [data-action=locateNote]').click()")
        try await expect("notebook.tab==='original' && $('passage-1').classList.contains('target')")
        for code in ["en","ja","ko","zh-Hans"] {
            try await pickLanguage(code)
            try await visit("notes")
            try await expect("notebook.current?.kind==='document' && document.querySelector('.scroll').scrollWidth<=document.querySelector('.scroll').clientWidth+1")
            try await snap("document-"+code)
        }
        try await perform("actions.deleteNote();document.querySelector('[data-action=confirmDeleteNote]').click()")
        try await expect("!notebook.current && notebook.items.length===1")
        try await visit("chat")
        try await perform("setDraft('用一个字问好');$('send').click()")
        try await expect("document.querySelector('[data-action=chatToNotes]')",tries:270)
        try await perform("document.querySelector('[data-action=chatToNotes]').click()")
        try await expect("notebook.current?.kind==='chat' && notebook.current.rows.length===2")
        try await perform("document.querySelector('[data-action=continueChat]').click()")
        try await expect("route==='chat' && chats.length>1 && chat.history[1].task.archived && chat.history[0].text==='用一个字问好'")
        print("PASS native transcript, seek, saved copy, task, export, PDF, source links and chat")
        try await checkQualityPanel()
    }

    private func checkJobRecovery() async throws {
        try await expect("!apiState.enabled && savedAPIJobs.length===1 && savedAPIJobs[0].status==='paused' && savedAPIJobs[0].cursor>=10")
        try await expect("$('savedAPIJobs').innerText.includes('tokens') && !$('savedAPIJobs').innerText.includes('numbered list')")
        try await perform("$('savedAPIJobs').scrollIntoView({block:'center'})")
        try await snap("job-paused")
        try await perform("document.querySelector('[data-action=resumeJob]').click()")
        try await expect("savedAPIJobs[0].status==='completed' && document.querySelector('[data-action=saveJob]')",tries:450)
        try await perform("document.querySelector('[data-action=saveJob]').click()")
        let result=output.appendingPathComponent("MicaRun.json")
        for _ in 0..<60 {
            if FileManager.default.fileExists(atPath:result.path) { break }
            try await sleep(100)
        }
        let data=try Data(contentsOf:result)
        guard let reply=try JSONSerialization.jsonObject(with:data) as? [String:Any],
              reply["object"] as? String=="chat.completion",
              let usage=reply["usage"] as? [String:Any], (usage["completion_tokens"] as? Int ?? 0)>10 else {
            throw CocoaError(.fileReadCorruptFile)
        }
        try await perform("document.querySelector('[data-action=clearJob]').click()")
        try await expect("$('dialog').open && document.querySelector('[data-action=confirmJob]')")
        try await perform("document.querySelector('[data-action=confirmJob]').click()")
        try await expect("!savedAPIJobs.length && !$('dialog').open && !apiState.enabled")
        guard try Data(contentsOf:result)==data else { throw CocoaError(.fileReadCorruptFile) }
        print("PASS native API job resume, export and deletion with server disabled")
    }

    private func checkQualityPanel() async throws {
        try await visit("models")
        try await perform("window.priorModel=chat.selected;document.querySelector('[data-action=hardware]').click()")
        try await expect("$('recommendLang') && $('recommendUse') && $('hardwareSuggestion').querySelector('strong')")
        try await choose("recommendLang","ko")
        try await choose("recommendUse","code")
        try await expect("profile.language==='ko' && profile.purpose==='code' && $('hardwareSuggestion').querySelector('strong') && chat.selected===priorModel")
        try await snap("hardware-use")
        try await choose("recommendLang","zh")
        try await choose("recommendUse","all")
        try await expect("profile.language==='zh' && profile.purpose==='all' && chat.selected===priorModel")
        try await perform("$('dialog').close();document.querySelector('[data-action=qualityReference]').click()")
        try await expect("$('referencePanel') && document.querySelectorAll('.referenceItem').length>=5 && document.querySelector('.reportLangs [data-lang=zh]').getAttribute('aria-pressed')==='true'")
        try await expect("$('referenceRows').scrollWidth<=$('referenceRows').clientWidth+1 && $('referencePanel').querySelector('.dialogEnd').getBoundingClientRect().bottom<=innerHeight")
        try await snap("quality-zh")
        try await perform("document.querySelector('.referenceName').click()")
        try await expect("!$('checks-0').hidden && $('checks-0').querySelectorAll('.reportRule').length===5 && document.querySelector('.referenceName').getAttribute('aria-expanded')==='true'")
        try await perform("document.querySelector('.referenceName').click()")
        try await expect("$('checks-0').hidden")
        try await perform("document.querySelector('.reportLangs [data-lang=en]').click()")
        try await expect("document.querySelector('.reportLangs [data-lang=en]').getAttribute('aria-pressed')==='true' && $('referenceRows').innerText.includes('tok/s')")
        try await snap("quality-reference")
        try await perform("$('dialog').close()")
        for code in ["en","ja","ko","zh-Hans"] {
            try await pickLanguage(code)
            try await visit("models")
            try await perform("document.querySelector('[data-action=qualityReference]').click()")
            let lang=code=="zh-Hans" ? "zh" : code
            try await expect("document.querySelector('.reportLangs [data-lang=\(lang)]')?.getAttribute('aria-pressed')==='true' && $('referenceRows').scrollWidth<=$('referenceRows').clientWidth+1")
            try await perform("document.querySelector('.referenceItem:last-child .referenceName').click()")
            try await expect("!document.querySelector('.referenceItem:last-child tr:last-child').hidden && $('referencePanel').querySelector('.dialogEnd').getBoundingClientRect().bottom<=innerHeight")
            try await perform("$('dialog').close()")
        }
        try await perform("document.querySelector('.qualityEntry[data-id=qwen3-06-4bit]').click()")
        try await expect("$('qualityPanel') && $('qualityControls').querySelector('[data-action=testModel]')")
        try await perform("$('qualityControls').querySelector('[data-action=testModel]').click()")
        try await expect("qualityState.current && $('qualityBody').querySelector('progress')",tries:120)
        try await expect("!qualityState.current && $('qualityBody').querySelectorAll('tbody tr').length===4",tries:1500)
        try await snap("quality-result")
        try await perform("window.lastEnabled=autoMember(modelBy('qwen3-06-4bit'));$('qualityControls').querySelector('[data-action=toggleCandidate]').click()")
        try await expect("!autoMember(modelBy('qwen3-06-4bit')) && usable('qwen3-06-4bit') && !qualityState.current")
        try await perform("$('qualityControls').querySelector('[data-action=toggleCandidate]').click()")
        try await expect("autoMember(modelBy('qwen3-06-4bit')) && !qualityState.current")
        try await perform("$('dialog').close()")
        try await visit("api")
        try await choose("exampleKind","responses")
        try await expect("apiExample().includes('/v1/responses') && apiExample().includes('input_text') && apiExample().includes('store')")
        try await choose("exampleKind","embeddings")
        try await expect("apiExample().includes('/v1/embeddings') && apiExample().includes('encoding_format') && apiExample().includes(starter)")
        try await choose("exampleKind","chat")
        try await expect("apiExample().includes('/v1/chat/completions')")
        try await perform("document.querySelector('[data-action=showJobExample]').click()")
        try await expect("$('dialog').open && $('dialog').innerText.includes('jobs') && $('dialog').innerText.includes('$MICARUN_API_KEY')")
        try await perform("$('dialog').close()")
        if ProcessInfo.processInfo.environment["MICARUN_TEST_JOBS"]=="1"{
            try await checkJobRecovery()
        }
        try await visit("queue")
        try await expect("typeof jobActions==='function' && typeof actions.saveJob==='function' && document.querySelector('.scroll')")
        print("PASS model references, actual quality check, Auto removal, re-enrollment and API jobs")
    }
}
