"""v0.19 admission and invariants that do not require Apple hardware or model weights."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import time
import unittest
from unittest.mock import patch

from test_core import DEFAULT_MODEL, GIB, MIB, MODELS, PROMPT, RunError, Task, plan, validate
from micarun.api_inputs import Problem, chat_request
from micarun.catalog import valid
from micarun.context import Meter, limits
from micarun.diagnostics import observe
from micarun.history_compact import excerpts
from micarun.memory_plan import catalog_facts, choose_window, facts, kv_unit, snapshot, window_charge
from micarun.native_chat import APPLE, describe, discover, filename, foundation, parts
from micarun.planner import BackgroundTurns, kv_relief, can_rebuild_kv
from micarun.selection import eligible


CONFIG=dict(num_attention_heads=16,num_key_value_heads=8,num_hidden_layers=28,hidden_size=2048,
            max_position_embeddings=40960)
META=dict(architecture="example",layers=28,heads=8,width=128,valueWidth="128",trained=40960,
          size=300000000,quant="Q4_K - Medium",hybrid=False,name="Example 0.6B")
FILE=dict(name="model.gguf",bytes=396705472,sha256="a"*64)
ROW=describe([FILE],META)
UNIT=4*28*8*128


class Imports(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def shard(self,name,version=3,tensors=1):
        f=self.root/name
        f.write_bytes(struct.pack("<4sIQQ",b"GGUF",version,tensors,0))
        return f

    def test_shards_from_directory_or_middle_and_missing(self):
        files=[self.shard(filename(i,3)) for i in range(3)]
        self.assertEqual(parts(self.root),files)
        self.assertEqual(parts(files[1]),files)
        files[-1].unlink()
        with self.assertRaises(ValueError):
            parts(files[0])

    def test_ambiguous_directory_or_link(self):
        original=self.shard("one.GGUF")
        self.shard("mmproj-Q8.gguf")
        self.assertEqual(parts(self.root),[original])
        self.shard("two.gguf")
        link=self.root/"link.gguf"
        link.symlink_to(original)
        for invalid in (self.root,link,Path("one.gguf"),self.root/"mmproj-Q8.gguf"):
            with self.assertRaises(ValueError):
                parts(invalid)

    def test_header_bounds(self):
        for version,tensors in [(1,1),(4,1),(2,0),(3,2**20+1)]:
            with self.assertRaises(ValueError):
                parts(self.shard("invalid.gguf",version,tensors))
        for bad in (b"",b"GGUF",b"x"*25):
            f=self.root/"bad.gguf"
            f.write_bytes(bad)
            with self.assertRaises(ValueError):
                parts(f)

    def test_manifest_rejects_wrong_count_size_and_unsafe_architecture(self):
        for change in (dict(shards=2),dict(size=0),dict(size=FILE["bytes"]+1),dict(heads=False),
                       dict(trained=0),dict(architecture="../bad"),dict(architecture="mmproj")):
            with self.assertRaises(ValueError):
                describe([FILE],dict(META,**change))
        for change in (dict(name="../model.gguf"),dict(sha256="short"),dict(bytes=True)):
            with self.assertRaises(ValueError):
                describe([dict(FILE,**change)],META)

    def test_quant_label_independent_of_filename_and_kv(self):
        self.assertEqual((ROW["bits"],ROW["engine"],ROW["context"]),(4,"llama.cpp",8192))
        self.assertEqual(ROW["kvBytesPerToken"],UNIT)
        self.assertFalse(eligible(ROW,4,"en"))
        self.assertEqual(describe([FILE],dict(META,quant="IQ2_XS"))["bits"],2)
        self.assertNotIn("kv8",describe([FILE],dict(META,hybrid=True)))
        self.assertNotIn("kv8",describe([FILE],dict(META,valueWidth="64")))
        self.assertNotIn("<",describe([FILE],dict(META,name="<img>"))["title"])

    def test_restart_rediscovers_only_a_complete_managed_import(self):
        raw=b"G"*128
        files=[dict(FILE,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())]
        meta=dict(META,size=64)
        key=describe(files,meta)["id"]
        (self.root/"imports").mkdir()
        (self.root/"imports"/(key+".json")).write_text(json.dumps(dict(files=files,metadata=meta)))
        (self.root/"imports"/("gguf-"+"0"*20+".json")).write_text("{}")
        folder=self.root/"models"/key
        folder.mkdir(parents=True)
        (folder/"model.gguf").write_bytes(raw)
        registry={}
        discover(self.root,registry)
        self.assertEqual(list(registry),[key])
        self.assertTrue(valid(registry[key],folder))
        (folder/"model.gguf").write_bytes(b"Y"*128)
        self.assertFalse(valid(registry[key],folder))
        (folder/"arbitrary.py").touch()
        other={}
        discover(self.root,other)
        self.assertFalse(other)

    def test_system_availability_is_optional_and_probe_is_bounded(self):
        registry={}
        self.assertEqual(foundation(self.root,registry),"notBundled")
        (self.root/"bin").mkdir()
        (self.root/"bin/foundation-worker").touch()
        for raw,code in [(b'{"status":"disabled"}',"disabled"),(b"[]","unavailable"),
                         (b'{"status":"ready","context":true}',"unavailable"),(b"o","unavailable")]:
            with patch("subprocess.check_output",return_value=raw) as call:
                self.assertEqual(foundation(self.root,registry),code)
                self.assertEqual(call.call_args.kwargs["timeout"],4)
                self.assertFalse(registry)
        with patch("subprocess.check_output",return_value=b'{"status":"ready","context":8192,"languages":["en","other"]}'):
            self.assertEqual(foundation(self.root,registry),"ready")
        apple=registry[APPLE]
        self.assertEqual(apple["languages"],["en"])
        self.assertTrue(apple["manualOnly"])
        self.assertEqual(apple["bytes"],0)
        self.assertTrue(valid(apple,self.root/"bin"))


class Windows(unittest.TestCase):
    def test_grouped_kv_and_packed_scale_cost(self):
        self.assertEqual(facts(CONFIG,4096)["kvBytesPerToken"],UNIT)
        self.assertEqual(facts({"text_config":CONFIG},4096),facts(CONFIG,4096))
        self.assertEqual(kv_unit(ROW,8),UNIT*17//32)
        self.assertEqual(kv_unit(ROW,16),UNIT)

    def test_unknown_shapes_are_not_advertised_as_quantizable(self):
        for change in (dict(sliding_window=4096),dict(layer_types=["full_attention","linear_attention"]),
                       dict(kv_lora_rank=8),dict(num_key_value_heads=0),dict(attention_chunk_size=2),
                       dict(linear_num_key_heads=8),dict(head_dim=96),dict(full_attention_interval=8)):
            self.assertFalse(facts(dict(CONFIG,**change),4096).get("kv8"))
        self.assertTrue(facts(dict(CONFIG,sliding_window=1024,use_sliding_window=False),8192)["kv8"])

    def test_catalog_pins_real_config_blobs(self):
        rows=[dict(model) for model in MODELS.values()]
        catalog_facts(rows)
        by_id={r["id"]:r for r in rows}
        self.assertEqual(by_id["qwen3-14b-4bit"]["kvBytesPerToken"]*32768,5*GIB)
        self.assertEqual(by_id["qwen3-06-4bit"]["kvBytesPerToken"],UNIT)
        self.assertFalse(by_id[DEFAULT_MODEL].get("kv8"))
        self.assertGreaterEqual(sum(bool(r.get("trainedContext")) for r in rows),70)

    def choose(self,room=2*GIB,row=ROW,pressure="normal",**args):
        return choose_window(row,args,row["estimateMiB"]*MIB,room,pressure)

    def test_forced_kv_never_silently_changes(self):
        self.assertEqual(self.choose(contextWindow=8192)["kvBits"],16)
        self.assertEqual(self.choose(1536*MIB,contextWindow=8192)["kvBits"],8)
        fixed=self.choose(1536*MIB,contextWindow=8192,kvBits=16)
        self.assertEqual(fixed["kvBits"],16)
        self.assertGreater(fixed["bytes"],1536*MIB)
        self.assertEqual(self.choose(pressure="warning")["kvBits"],8)
        self.assertEqual(self.choose(pressure="warning",kvBits=16)["kvBits"],16)

    def test_auto_shrinks_and_grows_but_never_exceeds_trained_limit(self):
        small=self.choose(1536*MIB,kvBits=16)
        self.assertLess(small["context"],8192)
        self.assertEqual(small["context"]%256,0)
        self.assertEqual(self.choose(10*GIB,messages=[dict(content="字"*15000)])["context"],32768)
        self.assertTrue(self.choose(row=dict(ROW,trainedContext=8192),contextWindow=16384)["windowError"])
        self.assertTrue(self.choose(row=dict(ROW,kv8=False),kvBits=8)["windowError"])

    def test_mlx_scratch_is_separate_from_kv_bytes(self):
        row=dict(ROW,engine="mlx",queryHeads=16)
        result=self.choose(8*GIB,row,kvBits=8,contextWindow=32768)
        self.assertEqual(result["kvBytes"],UNIT*17//32*32768)
        self.assertGreaterEqual(result["bytes"],row["bytes"]+1280*MIB+result["kvBytes"]+512*MIB)

    def test_non_chat_and_pending_work_are_not_reclaimable(self):
        base=dict(cap=9*GIB,available=4*GIB,asrReserve=475*MIB,pressure="normal",
                  reservations={"video":GIB},footprints={"video":256*MIB,"chat":512*MIB})
        r=snapshot(ROW,base)
        self.assertEqual(r["roomBytes"],4*GIB+512*MIB-384*MIB-768*MIB-475*MIB)
        self.assertEqual(snapshot(ROW,dict(base,pressure="critical"))["fit"],"wait")
        self.assertEqual(snapshot(ROW,dict(base,reservations={"chat":GIB}))["fit"],"wait")
        self.assertEqual(snapshot(ROW,dict(base,cap=650*MIB))["fit"],"wait")
        self.assertEqual(snapshot(dict(kind="video"),base),{})

    def test_active_asr_is_not_reserved_twice(self):
        state=dict(cap=4*GIB,available=None,pressure="normal",asrReserve=GIB,reservations={"asr":GIB})
        self.assertEqual(snapshot(ROW,state)["roomBytes"],3*GIB)
        self.assertEqual(snapshot(ROW,dict(state,pressure="warning"))["roomBytes"],3*GIB-384*MIB)


class BackendRouting(unittest.TestCase):
    def decision(self,row=ROW,*,args=None,extra=(),pressure="normal",cap=5*GIB,task=None):
        job=task or Task("test","chat",dict(PROMPT,model=row["id"],**(args or {})))
        models={r["id"]:r for r in [row,*extra]}
        return plan(job,models=models,installed=list(models),preference="balanced",cap=cap,
                    available=12*GIB,pressure=pressure,busy={},warm="",footprints={},asr_reserve=0)

    def test_manual_only_even_if_large(self):
        task=Task("test","chat",dict(PROMPT,model="auto"))
        self.assertEqual(self.decision(task=task).action,"reject")
        self.assertEqual(self.decision(extra=(MODELS[DEFAULT_MODEL],),task=task).model,DEFAULT_MODEL)
        self.assertEqual(self.decision().model,ROW["id"])

    def test_measured_language_and_revision_only(self):
        row=dict(ROW,autoCandidate=True,_probes={"4":{"languages":{"zh":{"eligible":True}}}})
        self.assertTrue(eligible(row,4,"zh"))
        self.assertFalse(eligible(row,4,"en"))
        self.assertFalse(eligible(row,8,"zh"))
        self.assertFalse(eligible(dict(row,system=True,languages=["en"]),4,"zh"))

    def test_no_native_structured_or_batch_fallback_for_pinned_requests(self):
        for item in ("embedding","contract","batch"):
            task=Task("test","chat",dict(PROMPT,model=ROW["id"]))
            if item=="batch":
                task.batch=True
            else:
                task.args[item]={"required":True}
            self.assertEqual(self.decision(task=task,extra=(MODELS[DEFAULT_MODEL],)).action,"reject")

    def test_system_kv_and_nonreplayable_requests(self):
        apple=dict(ROW,id=APPLE,system=True,engine="foundation",bits=0,kv8=False)
        self.assertEqual(self.decision(apple).window["kvBits"],0)
        for args in (dict(kvBits=8),dict(kvBits=16),dict(contextWindow=60000)):
            self.assertEqual(self.decision(apple,args=args).action,"reject")
        job=Task("id","chat",dict(PROMPT,model=APPLE),background=True)
        self.assertEqual(self.decision(apple,task=job).action,"reject")
        job.probing=True
        self.assertEqual(self.decision(apple,task=job).action,"run")

    def test_auto_excludes_apple_for_jobs_but_can_use_it_for_fresh_desktop_turns(self):
        apple=dict(ROW,id=APPLE,system=True,engine="foundation",bits=0,kv8=False,languages=["zh"],
                   autoCandidate=True,_probes={"0":{"languages":{"zh":{"eligible":True}}}})
        job=Task("example","chat",dict(PROMPT,model="auto"),record=object())
        self.assertEqual(self.decision(apple,task=job).action,"reject")
        job.provisional_autosave=True
        self.assertEqual(self.decision(apple,task=job).model,APPLE)
        job.resumed=1
        self.assertEqual(self.decision(apple,task=job).action,"reject")
        job.resumed,job.background=0,True
        self.assertEqual(self.decision(apple,task=job).action,"reject")

    def test_critical_wait_and_explicit_budget_rejection(self):
        self.assertEqual(self.decision(pressure="critical").action,"wait")
        self.assertEqual(self.decision(cap=1536*MIB,args=dict(kvBits=16,contextWindow=8192)).action,"reject")
        self.assertEqual(self.decision(cap=1536*MIB,args=dict(contextWindow=8192)).window["kvBits"],8)

    def test_resume_preserves_kv_and_window(self):
        job=Task("x","chat",dict(PROMPT,model=ROW["id"]),prefix=[8],window=dict(kvBits=8,context=4096))
        d=self.decision(task=job)
        self.assertEqual((d.window["kvBits"],d.window["context"]),(8,4096))

    def active(self,row,kv=0,context=8192):
        job=Task("live","chat",dict(PROMPT,model=row["id"],kvBits=kv,contextWindow=context,maxTokens=128))
        d=self.decision(row,task=job)
        self.assertEqual(d.action,"run")
        job.charge,job.window,job.bits=d.amount,d.window,d.bits
        job.cursor,job.prefix,job.prompt_tokens=3,[12,15,6],5000
        return job

    def test_replay_changes_only_auto_kv_and_keeps_exact_window(self):
        mlx=dict(MODELS["qwen3-06-4bit"])
        catalog_facts([mlx])
        for row,cap in [(ROW,1536*MIB),(mlx,2380*MIB)]:
            for bits in [0,8,16]:
                with self.subTest(engine=row["engine"],kv=bits):
                    task=self.active(row,bits)
                    task.resumed=1
                    d=self.decision(row,task=task,cap=cap)
                    if bits==16:
                        self.assertEqual(d.action,"reject")
                        continue
                    self.assertEqual((d.action,d.window["context"],d.window["kvBits"]),("run",8192,8))
                    self.assertEqual((d.model,d.bits),(row["id"],task.bits))
                    self.assertLessEqual(d.amount,cap)
                    if not bits:
                        self.assertEqual(d.window["kvReliefBytes"],task.charge-d.amount)
                    task.window=d.window
                    self.assertEqual(self.decision(row,task=task).window["kvBits"],8)
                    self.assertEqual(task.prefix,[12,15,6])
            job=self.active(row)
            job.args["overflow"]="compact"
            self.assertEqual(self.decision(row,task=job).window["kvBits"],16)
            self.assertEqual(self.decision(row,task=job,cap=1024*MIB).action,"reject")

    def test_relief_requires_persistent_pressure_and_measurable_savings(self):
        task=self.active(ROW)
        self.assertFalse(kv_relief(task,ROW,"warning",GIB,1))
        self.assertFalse(kv_relief(task,ROW,"normal",GIB,2))
        self.assertFalse(kv_relief(task,ROW,"warning",GIB,3))
        self.assertFalse(kv_relief(task,ROW,"warning",GIB,4.99))
        self.assertEqual(kv_relief(task,ROW,"warning",GIB,5),"pressure")
        task.kv_pending="pressure"
        self.assertFalse(kv_relief(task,ROW,"warning",GIB,6))
        d=self.decision(ROW,task=task)
        self.assertEqual(d.window["kvBits"],8)
        task.kv_pending=""
        task.window=d.window
        self.assertFalse(kv_relief(task,ROW,"warning",GIB,10))
        task=self.active(ROW)
        self.assertEqual(kv_relief(task,ROW,"normal",-32*MIB,11),"budget")
        self.assertFalse(kv_relief(task,ROW,"normal",-GIB,11))

    def test_no_live_rebuild_for_fixed_unsupported_or_nonreplayable(self):
        self.assertFalse(kv_relief(self.active(ROW),ROW,"critical",-MIB,5))
        for option in ("contract","embedding","fixed","batch","probing","preparing","cancel","no-prefix"):
            task=self.active(ROW,16 if option=="fixed" else 0)
            if option in ("contract","embedding"):
                task.args[option]=True
            elif option=="cancel":
                task.cancel.set()
            elif option=="no-prefix":
                task.prefix=[]
            elif option!="fixed":
                setattr(task,option,True)
            self.assertFalse(kv_relief(task,ROW,"normal",-MIB,5),option)
        task=self.active(ROW)
        for row in (dict(ROW,kv8=False),dict(ROW,engine="foundation"),
                    dict(ROW,engine="mlx",queryHeads=128)):
            self.assertFalse(can_rebuild_kv(task,row))

    def test_short_mlx_prefix_does_not_trigger_warning_replay(self):
        row=dict(MODELS["qwen3-06-4bit"])
        catalog_facts([row])
        task=self.active(row)
        task.prompt_tokens=60
        for t in (1,5,9):
            self.assertFalse(kv_relief(task,row,"warning",GIB,t))
        task.prompt_tokens=5000
        self.assertFalse(kv_relief(task,row,"warning",GIB,10))
        self.assertEqual(kv_relief(task,row,"warning",GIB,12),"pressure")

    def test_planned_and_live_charge_agree_for_both_kv_layouts(self):
        row=dict(ROW,engine="mlx",queryHeads=16)
        for base in (1200*MIB,1900*MIB,3000*MIB):
            for bits in (8,16):
                for n in (512,8192,32768):
                    d=choose_window(row,dict(kvBits=bits,contextWindow=n),base,8*GIB,"normal")
                    self.assertEqual(d["bytes"],window_charge(row,base,n,bits))

    def test_three_backlogs_rotate_after_a_foreground_turn(self):
        turns=BackgroundTurns()
        jobs=[Task(n+str(i),"chat",{},background=True,client=n) for n in "ABC" for i in range(3)]
        live=Task("live","chat",{})
        turns.started(jobs[0])
        order=turns.order([*jobs[1:],live],{},time.monotonic())
        self.assertEqual(order[0],live)
        self.assertEqual("".join(j.client for j in order[1:]),"BCABCABC")


class Contracts(unittest.TestCase):
    def setUp(self):
        self.messages=[dict(role="system",content="Be brief.")]
        for i in range(6):
            self.messages.extend([dict(role="user",content=("Earlier question %d. "%i)*30),
                                  dict(role="assistant",content="Earlier answer.")])
        self.messages.append(dict(role="user",content="Repeat the last item."))

    def test_all_policy_fields_are_validated_twice(self):
        for field,wrong in [("kvBits",True),("kvBits",4),("kvBits",8.0),("kvBits","8"),
                            ("contextWindow",255),("contextWindow",-1),("contextWindow",32769),
                            ("contextWindow",False),("overflow","silently-cut")]:
            with self.assertRaises(RunError):
                validate("chat",dict(PROMPT,**{field:wrong}))
            api={"kvBits":"kv_bits","contextWindow":"context_window"}.get(field,field)
            with self.assertRaises(Problem):
                chat_request(json.dumps(dict(PROMPT,**{api:wrong})).encode())

    def test_api_and_sdk_fields(self):
        fields,stream,usage=chat_request(json.dumps(dict(PROMPT,kv_bits=8,context_window=2048,
                    overflow="compact",stream=True,stream_options=dict(include_usage=True))).encode())
        self.assertTrue(stream and usage)
        self.assertEqual((fields["kvBits"],fields["contextWindow"],fields["overflow"]),(8,2048,"compact"))
        self.assertNotIn("kvBits",validate("chat",PROMPT))

    def test_history_envelope_requires_explicit_consent(self):
        messages=self.messages[1:3]*50+self.messages[-1:]
        self.assertEqual(len(validate("chat",dict(messages=messages,overflow="compact"))["messages"]),101)
        with self.assertRaises(RunError):
            validate("chat",dict(messages=messages))
        with self.assertRaises(RunError):
            validate("chat",dict(messages=messages*3,overflow="compact"))
        with self.assertRaises(Problem):
            chat_request(json.dumps(dict(messages=messages,overflow="compact",
                                         response_format=dict(type="json_object"))).encode())

    def test_compaction_keeps_roles_system_final_and_recent_pair(self):
        summary,turns=excerpts(self.messages,512,128,0)
        self.assertEqual(summary[0],self.messages[0])
        self.assertEqual(summary[-5:],self.messages[-5:])
        self.assertEqual(turns,4)
        self.assertEqual([m["role"] for m in summary[1:3]],["user","assistant"])
        self.assertLess(len(str(summary)),len(str(self.messages)))
        self.assertEqual(excerpts(self.messages,512,128,0)[0],summary)
        again,n=excerpts(self.messages,512,128,2)
        self.assertEqual(n,6)
        self.assertEqual(again[-1],self.messages[-1])
        self.assertEqual(len(again),4)

    def test_short_greeting_does_not_block_compaction_of_the_following_turn(self):
        body=[dict(role="user",content="Hi"),dict(role="assistant",content="Hello"),
              *self.messages[1:3],self.messages[-1]]
        self.assertIsNone(excerpts(body,512,32,0))
        meter=Meter("unused",Path("."))
        args=dict(messages=body,maxTokens=32,overflow="compact")
        with patch.object(meter,"_measure_once",side_effect=[limits(1050,512,32,{}),limits(63,512,32,{})]) as fn:
            result=meter.measure({},None,args)
            self.assertEqual(fn.call_args.args[2]["messages"],excerpts(body,512,32,1)[0])
            self.assertEqual((result["compactedTurns"],result["promptTokens"]),(2,63))

    def test_very_short_turns_also_have_role_overhead(self):
        body=[dict(role=r,content="x") for r in ("user","assistant")]*100+[dict(role="user",content="Hi")]
        summary,turns=excerpts(body,512,128,0)
        self.assertEqual(turns,98)
        self.assertEqual(len(summary),7)

    def test_never_shorten_unpaired_or_oversize_final_question(self):
        for body in (self.messages[:2],self.messages[2:],self.messages[:-1],self.messages[-1:],
                     [*self.messages[:3],self.messages[0],*self.messages[3:]]):
            self.assertIsNone(excerpts(body,512,128,0))
        self.assertIsNone(excerpts(self.messages,512,450,0))

    def test_measure_and_engine_share_excerpt_order(self):
        meter=Meter("unused",Path("."))
        full=limits(900,512,50,{})
        fit=limits(122,512,50,{})
        args=dict(messages=self.messages,maxTokens=50,overflow="compact")
        with patch.object(meter,"_measure_once",side_effect=[full,full,fit]) as fn:
            result=meter.measure({},None,args)
            self.assertEqual(fn.call_args.args[2]["messages"],excerpts(self.messages,512,50,1)[0])
            self.assertEqual(result["compactedTurns"],6)
            self.assertEqual((result["originalPromptTokens"],result["promptTokens"]),(900,122))
        with patch.object(meter,"_measure_once",return_value=full) as fn:
            self.assertEqual(meter.measure({},None,dict(args,contract={"tools":1})),full)
            self.assertEqual(fn.call_count,1)

    def test_terminal_counters_are_scoped_and_never_contain_inputs(self):
        job=Task("test","chat",PROMPT,charge=5*MIB,window=dict(engine="foundation",context=8192,kvBits=0))
        observe(job,"started",dict(waitMs=14))
        observe(job,"delta",dict(text="private"))
        event=dict(peakBytes=1234,tps=15.678,timing={"decodeMs":123,"loadMs":45,"extra":"private"})
        observe(job,"done",event)
        metrics=event["diagnostics"]
        self.assertNotIn("private",json.dumps(metrics))
        self.assertEqual((metrics["rateScope"],metrics["longestStage"]),("endToEnd","decode"))
        self.assertEqual(metrics["reservedBytes"],5*MIB)
        self.assertEqual(metrics["tokensPerSecond"],15.68)
        self.assertIn("firstTextMs",metrics)
