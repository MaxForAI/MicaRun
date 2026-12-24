from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from test_core import MODELS, Machine, DEFAULT_MODEL, Task, plan
from micarun.quality import TASKS, Quality, PAIRED_TASKS, cases, aggregate, correct, _clean
from micarun.selection import LANGUAGES, regression, eligible, member, profile, select
from micarun.planner import profiles, can_rebuild_kv, lighter_copy
from micarun.routing import available_models
from micarun.machine import GIB
from micarun.engines import RunError
import threading


def sample(score):
    return aggregate([dict(task=k, ok=i<score, cold=i==0, ms=1000 if i==0 else i,
                           peak=10000+i, tps=12.5) for i,k in enumerate(TASKS)])


def request(text):
    return dict(messages=[dict(role="user",content=text)], model="auto")


class LanguagePolicy(unittest.TestCase):
    def test_four_languages_and_task_buckets(self):
        for q,l,k in [("開発者向けの説明を書いて","ja","writing"), ("회의 공지를 작성해 주세요","ko","writing"),
                      ("関数を書いて","ja","code"), ("코드를 작성해 줘","ko","code"),
                      ("请按格式给出","zh","instruction"), ("Write a function","en","code")]:
            self.assertEqual(profile(request(q))[:2], (l,k))
        self.assertEqual(profile(dict(messages=[*request("日本語でお願いします")["messages"],
                                    dict(role="assistant",content="OK"),dict(role="user",content="12?")]))[:2],
                         ("ja","follow"))

    def test_manual_and_revision_specific_auto(self):
        for name in ("qwen3-8b-4bit","mlx-local"):
            candidate=dict(MODELS["qwen3-8b-4bit"],id=name,imported=name.startswith("mlx"))
            models={DEFAULT_MODEL:MODELS[DEFAULT_MODEL],name:candidate}
            def route(msg,selected="auto"):
                job=Task("q","chat",dict(request(msg),model=selected))
                return plan(job, models=models,installed=list(models),preference="quality",cap=20*GIB,
                            available=17*GIB,pressure="normal",busy={},warm="",footprints={},asr_reserve=0).model
            self.assertEqual(route("こんにちは"),DEFAULT_MODEL)
            self.assertEqual(route("こんにちは",name),name)
            candidate.update(autoCandidate=True,_probes={"4":dict(languages=dict(ja=sample(4),ko=sample(0)))})
            self.assertEqual(route("こんにちは"),name)
            self.assertEqual(route("안녕하세요"),DEFAULT_MODEL)
            self.assertEqual(route("Hello"),DEFAULT_MODEL)
            self.assertFalse(eligible(candidate,3,"ja"))
            candidate["autoCandidate"]=False
            self.assertEqual(route("こんにちは"),DEFAULT_MODEL)
            self.assertEqual(route("こんにちは",name),name)
            self.assertEqual(available_models(models,[name])["chat"],[name])

    def test_scores_first_text_and_private_content(self):
        grades={lang:sample(i+1) for i,lang in enumerate(LANGUAGES)}
        self.assertTrue(_clean(grades))
        self.assertFalse(grades["zh"]["eligible"])
        self.assertTrue(grades["en"]["eligible"])
        self.assertEqual(grades["ja"]["firstMs"],2.5)
        self.assertEqual(grades["ja"]["coldMs"],1000)
        self.assertEqual(grades["ja"]["peak"],10004)
        for lang in LANGUAGES:
            self.assertEqual(len(list(cases(lang))),5)
            self.assertTrue(correct(lang,"code","12"))
            self.assertFalse(correct(lang,"general","37 or 73"))
            self.assertFalse(correct(lang,"writing","B2 15:30"))
        self.assertTrue(correct("zh","writing","周四例会改为 15：30，地点 B2。"))
        grades["zh"]["eligible"]=True
        self.assertFalse(_clean(grades))

    def test_corrupt_or_private_fields_cannot_become_a_local_grade(self):
        for patch in ({"score":True},{"peak":None},{"firstMs":float("nan")},
                      {"tps":10**310},{"passed":[["follow"]]}, {"errors":["instruction"]},
                      {"reply":"private words"},{"eligible":1},{"score":1.0}):
            grades={lang:sample(1) for lang in LANGUAGES}
            grades["en"].update(patch)
            self.assertFalse(_clean(grades),patch)

    def test_reference_is_bound_to_revision_and_contains_only_valid_numbers(self):
        from tools.quality_reference import FILE, HEADER, render
        data=FILE.read_text()
        reports=json.loads(data.removeprefix(HEADER).removesuffix(";\n"))
        self.assertEqual(data,render(reports))
        self.assertTrue({"gemma3-270m-dwq","qwen3-4b-instruct","qwen3-8b-4bit","qwen3-14b-4bit","qwen36-35b-p14"}<=
                        {entry["model"] for entry in reports})
        for key,value in (("device","/Users/private"),("revision","0"*40),
                          ("time",True),("bits",True),("sensitive","prompt")):
            with self.assertRaises(ValueError):
                render([dict(reports[0],**{key:value})])
        for key,value in (("firstMs",None),("tps",None),("peak",0),
                          ("coldMs",float("inf")),("prompt","never publish")):
            altered=deepcopy(reports[0])
            altered["languages"]["ko"][key]=value
            with self.assertRaises(ValueError):
                render([altered])

    def test_new_models_can_win_without_known_names(self):
        one=dict(id="my-local",sizeB=2,bits=4,_probes={"4":dict(languages=dict(en=sample(5)))})
        two=dict(id="larger",sizeB=8,bits=4)
        options=[("my-local",4,0,2,False),("larger",4,0,8,True)]
        for mode in ("speed","balanced","quality"):
            self.assertEqual(select(options, request("Return only CSV"), mode,
                                    {"my-local":one,"larger":two})[0][0],"my-local")


class LocalRecords(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.name="mlx-local-test"
        self.folder=self.home/"model"
        self.folder.mkdir()
        (self.folder/"file").write_bytes(b"aaaa")
        self.model=dict(id=self.name,revision="0"*40,kind="chat",bits=4,manualOnly=True,
                        files=[dict(name="file",bytes=4,sha256=hashlib.sha256(b"aaaa").hexdigest())])
        engines=SimpleNamespace(models={self.name:self.model}, weights=lambda n,b:(self.model,self.folder))
        self.c=SimpleNamespace(engines=engines,machine=Machine(),condition=threading.Condition(),
             installed=[self.name],emit=lambda e:None,paused=False,suspended=False,stopping=False,
             restart_ticket=None,bank=None)
        self.q=Quality(self.c,self.home)

    def test_measured_opt_in_disable_restart_and_file_change(self):
        def answer(name,bits,messages,task):
            return dict(text=dict(code="12",general="37",follow="R82").get(task,"Text to discard"),
                        tps=122,peak=1200,cold=False,ms=18)
        self.q._one=answer
        self.q.toggle(self.name,True)
        self.q.thread.join(4)
        self.assertTrue(member(self.model))
        self.assertNotIn("Text to discard",self.q.file.read_text())
        self.assertNotIn(str(self.home),self.q.file.read_text())
        self.assertEqual(self.q.file.stat().st_mode & 0o777,0o600)
        self.q.toggle(self.name,False)
        self.assertFalse(member(self.model))
        self.q.toggle(self.name,True)
        self.assertTrue(member(self.model))
        self.model.pop("autoCandidate")
        reopened=Quality(self.c,self.home)
        self.assertTrue(member(self.model))
        (self.folder/"file").write_bytes(b"bbbb")
        reopened.check_current()
        self.assertFalse(member(self.model))
        self.assertFalse(reopened.snapshot()["items"][self.name]["reports"])

    def test_matched_regression_is_per_task_language_and_precision(self):
        self.model.update(context=4096,kvBytesPerToken=32768,kv8=True,
                          bytes=2*GIB,engine="mlx")
        self.c.bank=SimpleNamespace(versions={(self.name,3):{}})
        calls=[]
        def answer(name,bits,messages,task,kv):
            lang=LANGUAGES[len(calls)//len(PAIRED_TASKS)%len(LANGUAGES)]
            calls.append((lang,task,bits,kv))
            # Same total for every profile. A task lost is still a regression.
            lose_weight=lang=="zh" and bits==3
            lose_kv=lang=="ko" and kv==8
            ok=task in ("general","follow",("lookup" if lose_weight or lose_kv else "code"))
            value={"code":"12","lookup":"7294","general":"37","follow":"R82"}
            return dict(text=value[task] if ok else "never store this",
                        tps=100,peak=1234,cold=False,ms=7)
        self.q._one=answer
        self.q.start(self.name,enroll=True,bits=3,compare=True)
        self.q.thread.join(4)
        self.assertEqual(len(calls),72)
        saved=self.q.file.read_text()
        self.assertNotIn("never store this",saved)
        self.assertNotIn("K047",saved)
        q=Quality(self.c,self.home)
        self.assertEqual(set(self.model["_probes"]),{"3","4"})
        self.assertTrue(eligible(self.model,4,"zh"))
        self.assertTrue(regression(self.model,3,"zh"))
        self.assertFalse(regression(self.model,3,"zh",compact=True))
        self.assertFalse(regression(self.model,3,"ko"))
        self.assertTrue(regression(self.model,3,"ko",compact=True))
        self.assertFalse(regression(self.model,3,"ja",compact=True))
        def request(text):
            job=Task("req","chat",dict(model=self.name,messages=[dict(role="user",content=text)]))
            job.variants={(self.name,3):GIB}
            job.precision_modes={self.name:"auto"}
            job.window=dict(kvBits=16,context=4096)
            job.deep=True
            job.prefix=[1,2,3]
            job.cursor=3
            job.bits=4
            job.charge=8*GIB
            return job
        chinese=request("请写一个程序")
        self.assertEqual(profiles(chinese,self.model,"warning"),[4])
        self.assertEqual(lighter_copy(chinese,self.model,"warning",0,1,10),0)
        chinese.precision_modes[self.name]="3"
        self.assertEqual(profiles(chinese,self.model,"warning"),[3])
        korean=request("한국어로 답해 주세요.")
        self.assertEqual(profiles(korean,self.model,"warning"),[3,4])
        korean.bits=3
        self.assertFalse(can_rebuild_kv(korean,self.model))
        japanese=request("日本語でお願いします。")
        japanese.bits=3
        self.assertTrue(can_rebuild_kv(japanese,self.model))
        self.model["_probes"]["3"]["languages"]["ja"]=sample(0)
        self.assertEqual(profiles(japanese,self.model,"warning"),[4])
        # Invalid matched evidence cannot silently block a healthy copy.
        for change in ("key","sourceKey","version","context","profiles"):
            raw=json.loads(saved)
            entry=raw["comparisons"][self.name]["3"]
            if change=="profiles":
                entry["profiles"]["compact"]["ko"]["passed"].append("arbitrary")
            else:
                entry[change]="invalid"
            self.q.file.write_text(json.dumps(raw))
            Quality(self.c,self.home)
            self.assertFalse(self.model["_comparisons"])
            self.assertIn("3",self.model["_probes"])
        self.q.file.write_text(saved)
        q.check_current()
        self.assertTrue(self.model["_comparisons"])
        (self.folder/"file").write_bytes(b"bbbb")
        q.check_current()
        self.assertFalse(self.model["_comparisons"])

    def test_damaged_cannot_be_enrolled(self):
        (self.folder/"file").write_bytes(b"bbbb")
        self.q.toggle(self.name,True)
        self.q.thread.join(4)
        self.assertFalse(member(self.model))
        self.assertIn("校验", self.q.problem[self.name])
        with self.assertRaises(RunError):
            self.q.start(self.name, bits=8)

    def test_bad_saved_input_is_ignored(self):
        for value in ([],{"schema":1,"models":{self.name:{"enabled": True,"reports":{"4":None}}}}):
            self.q.file.write_text(json.dumps(value))
            Quality(self.c,self.home)
            self.assertFalse(member(self.model))
