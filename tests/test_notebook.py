from pathlib import Path
import json
import threading
import re
import tempfile
import unittest
from unittest.mock import Mock,patch
import wave
import sys
from types import SimpleNamespace

from test_core import RunError
from micarun.notebook import Notebook,validate_rows,MAX_TEXT
from micarun.passages import digest,split,rank
from micarun.audio_segments import transcribe


def clip(text,at=0):
    return {"from":at,"to":at+1250,"text":text}


class NativeBridge(unittest.TestCase):
    def test_desktop_actions_reach_bridge_but_web_never_supplies_file_contents(self):
        app=Path(__file__).resolve().parents[1]/"app"
        web=(app/"web/notes.js").read_text()
        native=(app/"main.swift").read_text().split('case "notes":',1)[1].split('bridge.send(msg)',1)[0]
        allowed=set(re.findall(r'"([a-z]+)"',native.split(".contains(action)")[0].split('String,',1)[1]))
        actions=set(re.findall(r'notePost\("([a-z]+)"',web))
        self.assertIn("revise",actions)
        self.assertEqual(allowed,actions|{"list"})
        self.assertNotIn("document",allowed)


class Retrieval(unittest.TestCase):
    def test_actions_are_exact_references_with_late_coverage(self):
        rows=[clip("大家好"),clip("请在周三前提交明细。",3000),
              clip("无需再跟进，已经取消了。",5000),clip("请在周三前提交明细。",12000),
              clip("Alice will send a report on Tuesday.",450000),
              clip("Do not send the reminder.",465000),clip("金曜日までに確認してください。",630000),
              clip("수요일까지 공유해 주세요.",660000),
              clip("我们决定周一上线，预算 420 元。",2200000)]
        summary=digest(rows,"meeting")
        self.assertEqual(summary["actions"],[1,4,6,7])
        self.assertIn(8,summary["decisions"])
        self.assertIn(8,summary["highlights"])
        self.assertNotIn(3,summary["highlights"])
        self.assertEqual(summary["highlights"],sorted(set(summary["highlights"])))
        self.assertFalse(digest(rows,"chat")["actions"])

    def test_clock_phrases_and_distinct_actions(self):
        texts=["下周四上午十点召开发布会。","小王负责发给大家。","小王负责发给大家！",
               "培训定在下午三点，请各位提前十分钟到场。","项目预算是五万元。"]
        rows=[clip(t,i*3000) for i,t in enumerate(texts)]
        summary=digest(rows,"meeting")
        self.assertEqual(summary["actions"],[1,3])
        self.assertIn(0,summary["decisions"])
        self.assertEqual(rank(rows,"下午3 点",exact=True),[3])
        self.assertEqual(rank(rows,"提前10分钟",exact=True),[3])
        self.assertEqual(rank(rows,"预算是多少？")[0],4)
        if sys.platform=="darwin":
            self.assertEqual(rank(rows,"預算",exact=True),[4])
        self.assertEqual(rank([clip("下午 3 点")],"三点",exact=True),[0])
        self.assertEqual([row["text"] for row in rows],texts)

    def test_skip_zero_pcm_but_not_soft_audio(self):
        with tempfile.TemporaryDirectory() as home:
            work=Path(home)
            wav=work/"source.wav"
            def run(samples):
                with wave.open(str(wav),"wb") as out:
                    out.setparams((1,2,16000,0,"NONE",""))
                    out.writeframes(samples)
                task=SimpleNamespace(progress={},cursor=0,cancel=threading.Event(),
                    yield_requested=threading.Event(),args=dict(language="zh",simplified=True))
                rows=transcribe(engine,task,emit,work,wav,"whisper-base",0.2)
                return task,rows
            engine=Mock(whisper="worker")
            emit=Mock()
            task,rows=run(bytes(6400))
            self.assertEqual(rows,[])
            self.assertEqual(task.cursor,200)
            self.assertEqual(task.progress["samples"],3200)
            self.assertTrue(emit.call_args.kwargs["committed"])
            engine._call.assert_not_called()
            engine._call.side_effect=RunError("whisper invoked")
            with self.assertRaisesRegex(RunError,"whisper invoked"):
                run(bytes(6398)+bytes([1,0]))
            engine._call.assert_called_once()

    def test_search_and_retrieval(self):
        rows=[{"text":x} for x in ("Water is cold.","预算定在四月。","공유할 자료","予算の確認。",
                                     "The cobalt report goes to Ann.","ＣＯＢＡＬＴ and iron")]
        self.assertEqual(rank(rows,"CoBaLt",exact=True),[4,5])
        self.assertEqual(rank(rows,"预算是多少？")[0],1)
        self.assertEqual(rank(rows,"予算について")[0],3)
        self.assertEqual(rank(rows,"공유할")[0],2)
        self.assertEqual(rank(rows,"nope"),[])
        pieces=list(split("开头。\n\n" + "abc"*600))
        self.assertEqual(pieces[0],"开头。")
        self.assertEqual("".join(pieces[1:]),"abc"*600)
        self.assertLessEqual(max(map(len,pieces)),510)

    def test_malformed_or_oversized_content_is_refused(self):
        for rows,kind in (([clip("ok",1200),clip("overlap")],"meeting"),
                          ([clip("ok",7200000)],"meeting"),
                          ([clip(" ")],"meeting"),
                          ([dict(role="assistant",text="test")]*2,"chat"),
                          ([dict(page=-1,text="bad page")],"document"),
                          ([dict(page=1,text="汉"*(MAX_TEXT//2))],"document"),
                          ([dict(page=1,text="info",path="/tmp/unexpected")],"document")):
            with self.subTest(kind=kind),self.assertRaises(RunError):
                validate_rows(rows,kind)


class Archive(unittest.TestCase):
    def setUp(self):
        workspace=tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root=Path(workspace.name)
        self.data=root/"data"
        self.temp=root/"session"
        self.data.mkdir()
        self.temp.mkdir()
        self.events=[]
        self.source=root/"original.wav"
        self.source.write_bytes(b"original audio")
        self.book=self.restore()

    def restore(self):
        return Notebook(self.data,self.temp,self.events.append)

    def meeting(self):
        return self.book.create("meeting","Session",
                 [clip("Hi"),clip("Bob will send the report on Tuesday.",4000)],self.source)

    def test_old_checked_actions_survive_reclassification(self):
        key=self.meeting()
        self.book.handle(dict(action="toggle",key=key,index=1))
        self.book.save(key,7,False,"Saved meeting")
        with patch("micarun.notebook.digest",return_value=dict(actions=[],decisions=[],highlights=[0])):
            other=self.restore()
            self.assertEqual(other.damaged,0)
            restored=other.items[key]
            self.assertEqual(restored["digest"]["actions"],[1])
            self.assertEqual(restored["checked"],[1])
            self.assertEqual(restored["digest"]["highlights"],[0])
        path=self.book.root/key/"note.json"
        payload=json.loads(path.read_text())
        for invalid in ([2],[-1],[True],[1,1]):
            payload["digest"]["actions"]=invalid
            payload["checked"]=invalid
            path.write_text(json.dumps(payload))
            self.assertEqual(self.restore().damaged,1)

    def test_session_only_by_default(self):
        key=self.meeting()
        self.assertFalse((self.data/"notes").exists())
        self.assertEqual(self.restore().listing(),[])
        self.book.audio(key,1)
        message=self.events[-1]
        self.assertEqual((message["start"],message["end"]),(4000,5250))
        audio=Path(message["path"])
        self.assertEqual(audio.parent,self.temp/"notes")
        self.book.handle(dict(action="delete",key=key))
        self.assertFalse(audio.exists())
        self.assertEqual(self.source.read_bytes(),b"original audio")

    def test_retention_toggle_search_and_reference_integrity(self):
        key=self.meeting()
        self.book.handle(dict(action="toggle",key=key,index=1))
        self.book.save(key,7,True,"Saved meeting")
        restored=self.restore()
        self.assertEqual(len(restored.listing()),1)
        restored.open(key)
        note=self.events[-1]["item"]
        self.assertNotIn("audioHash",note)
        self.assertNotIn(str(self.data),json.dumps(note))
        self.assertEqual(note["checked"],[1])
        restored.audio(key,1)
        copy=Path(self.events[-1]["path"])
        self.assertEqual(copy.read_bytes(),self.source.read_bytes())
        self.assertEqual(copy.stat().st_mode&0o777,0o600)
        self.assertEqual(restored.search("rEPORT")[0]["ms"],4000)
        restored.handle(dict(action="select",key=key,question="Who will send a report?"))
        self.assertEqual(self.events[-1]["indices"],[1])
        restored.handle(dict(action="toggle",key=key,index=1))
        self.assertFalse(self.restore().items[key]["checked"])
        with patch("micarun.notebook.time.time",return_value=note["expires"]+1):
            self.assertEqual(self.restore().listing(),[])
        self.assertFalse(copy.exists())
        self.assertTrue(self.source.is_file())

    def test_edit_without_extension_then_keep_only_transcript(self):
        key=self.meeting()
        self.book.save(key,7,True,"First title")
        expiry=self.book.items[key]["expires"]
        copy=self.book.root/key/"audio.wav"
        with patch("micarun.notebook.time.time",return_value=expiry-3600):
            self.book.handle(dict(action="revise",key=key,title="Renamed"))
            self.assertEqual(self.restore().items[key]["expires"],expiry)
            self.assertTrue(self.events[-1]["changed"])
            self.assertTrue(copy.is_file())
            self.book.handle(dict(action="revise",key=key,title="Later",days=30))
            self.assertEqual(self.restore().items[key]["expires"],expiry-3600+30*86400)
        self.book.handle(dict(action="revise",key=key,title="Notes",days=0,forgetAudio=True))
        saved=self.restore().items[key]
        self.assertFalse(copy.exists())
        self.assertEqual(self.source.read_bytes(),b"original audio")
        self.assertNotIn("audioHash",saved)
        self.assertEqual((saved["title"],saved["expires"],saved["audio"]),("Notes",0,""))
        self.assertEqual(saved["rows"][1]["from"],4000)
        self.assertEqual(saved["digest"]["actions"],[1])

    def test_retention_change_refuses_unsafe_audio_and_bad_values(self):
        key=self.meeting()
        self.book.save(key,7,True,"Preserved")
        for days,forget in ((False,True),(3,True),(None,"false")):
            with self.assertRaises(RunError):
                self.book.revise(key,"Rename",days,forget)
        copied=self.book.root/key/"audio.wav"
        with patch("micarun.notebook.write_json",side_effect=OSError()):
            with self.assertRaises(OSError):
                self.book.revise(key,"Rename",30,True)
        self.assertTrue(copied.exists())
        copied.write_bytes(b"unrelated")
        with self.assertRaises(RunError):
            self.book.revise(key,"Rename",30,True)
        self.assertEqual(copied.read_bytes(),b"unrelated")
        copied.unlink()
        copied.symlink_to(self.source)
        with self.assertRaises(RunError):
            self.book.revise(key,"Rename",30,True)
        self.assertEqual(self.restore().items[key]["title"],"Preserved")
        self.assertTrue(self.source.is_file())
        self.assertTrue(copied.is_symlink())

    def test_text_only_means_no_audio_after_quit(self):
        key=self.meeting()
        self.book.save(key,0,False,"Meeting notes")
        restored=self.restore()
        self.assertFalse(restored.listing()[0]["audio"])
        self.assertEqual(restored.listing()[0]["expires"],0)
        self.assertFalse(list((restored.root/key).glob("audio.*")))
        self.assertFalse(list((self.temp/"notes").iterdir()))
        with self.assertRaises(RunError):
            restored.audio(key,0)
        self.assertEqual(self.source.read_bytes(),b"original audio")

    def test_untrusted_archive_is_never_played_or_removed(self):
        key=self.meeting()
        self.book.save(key,7,True,"demo")
        root=self.book.root/key
        (root/"audio.wav").write_bytes(b"changed")
        with self.assertRaises(RunError):
            self.book.audio(key,0)
        (root/"audio.wav").unlink()
        (root/"audio.wav").symlink_to(self.source)
        with self.assertRaises(RunError):
            self.book.audio(key,1)
        with self.assertRaises(RunError):
            self.book.drop(key)
        (root/"note.json").write_text("{")
        other=self.restore()
        self.assertEqual(other.damaged,1)
        self.assertFalse(other.items)
        self.assertEqual(self.source.read_bytes(),b"original audio")
        self.assertTrue(root.is_dir())

    def test_root_and_duplicate_destination_guards(self):
        key=self.meeting()
        self.book.root.symlink_to(self.temp,target_is_directory=True)
        with self.assertRaises(RunError):
            self.book.save(key,7,True,"edited")
        self.book.root.unlink()
        target=self.book.root/key
        target.mkdir(parents=True)
        (target/"unrelated").write_bytes(b"keep")
        with self.assertRaises(OSError):
            self.book.save(key,7,True,"edited")
        self.assertEqual((target/"unrelated").read_bytes(),b"keep")
        self.assertFalse(self.book.items[key]["saved"])

    def test_cancelled_meeting_and_out_of_range_requests(self):
        task=SimpleNamespace(cancel=threading.Event(),args=dict(noteTitle="note",path=str(self.source)))
        task.cancel.set()
        result=dict(segments=[clip("test")])
        self.book.capture(task,result)
        self.assertNotIn("noteKey",result)
        self.assertFalse(self.book.items)
        key=self.meeting()
        for request in (dict(action="listen",index=-1),dict(action="listen",index=True),
                        dict(action="open",index=3),dict(action="toggle",index=0),
                        dict(action="save",days=1,title="test"),dict(action="document",pages=[])):
            self.book.handle(dict(request,key=key))
            self.assertEqual(self.events[-1]["event"],"error")
        self.book.handle(dict(action="delete",key="../../original.wav"))
        self.assertTrue(self.source.exists())

    def test_documents_and_chat_are_independent_of_source(self):
        key=self.book.add_document("Budget",[dict(page=1,text="First page."),
                                             dict(page=7,text="计划周一上线。\n\n预算 4 万元。")])
        self.book.handle(dict(action="find",query="预算",key=key))
        self.assertEqual(self.events[-1]["items"][0]["page"],7)
        chat=self.book.add_chat("Title",[dict(role="user",text="How?"),dict(role="assistant",text="Like this.")])
        self.book.save(chat,30,False,"My conversation")
        self.assertEqual(list(self.restore().items),[chat])
        self.assertEqual(self.restore().items[chat]["rows"][-1]["role"],"assistant")
        self.assertNotIn("How?",str(self.book.listing()))
