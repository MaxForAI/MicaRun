import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from test_core import Machine, Simulation, SimulatedController, PROMPT, MODELS
from micarun.elastic import ELASTIC_ID, policy
NINE = "qwen35-9b-8bit"
from micarun.engines import RunError
from micarun.machine import GIB, MIB
from micarun.p14 import descriptor
from micarun.planner import Task, lighter_copy, plan, profiles, validate
from micarun.precision import PrecisionBank, WHISPER, VIDEO, modes, targets, Preparation
from micarun.repack import layout, rewrite


# Source IDs below are test fixtures. Eligibility must survive renaming.
SMALL_QWEN = "qwen3-06-4bit"


class Layout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def shard(self, filename, arrays):
        cursor, rows = 0, {}
        for name, dtype, shape, length in arrays:
            rows[name] = dict(dtype=dtype,shape=shape,data_offsets=[cursor,cursor+length])
            cursor += length
        header = json.dumps(rows).encode()
        path = self.root/filename
        path.write_bytes(struct.pack("<Q",len(header))+header+bytes(cursor))
        return path

    def test_cross_shard_affine_preserves_unpacked_values(self):
        a = self.shard("a",[("block.weight","U32",[2,16],128),("norm","BF16",[2],4)])
        b = self.shard("b",[("block.scales","BF16",[2,1],4),("block.biases","BF16",[2,1],4),
                            ("vision_tower.weight","BF16",[7],14)])
        for bits in (3,4,6):
            _, groups, _, out, _, size = layout([a,b],8,bits)
            self.assertEqual(len(groups),1)
            self.assertNotIn("vision_tower.weight",out)
            self.assertEqual(out["block.weight"]["shape"],[2,2*bits])
            self.assertEqual(size,16*bits+12)
        for paths in ([a],[b],[a,b,b]):
            with self.assertRaises(ValueError):
                layout(paths,8,4)

    def test_refuse_upgrade_or_mixed_source(self):
        for target in (4,5,8,16,True):
            with self.assertRaises(ValueError):
                layout([],4,target)
        src = dict(model_type="qwen3",quantization=dict(bits=4,group_size=64))
        self.assertEqual(rewrite(src,4,3)["quantization"]["bits"],3)
        src["quantization"].update(bits=4,proj={"bits":8})
        with self.assertRaises(ValueError):
            rewrite(src,4,3)
        self.assertEqual(targets(MODELS[NINE]),(6,4,3))
        self.assertEqual(targets(MODELS[SMALL_QWEN]),(3,))
        self.assertEqual(modes(MODELS[VIDEO]),("auto","8","6"))
        self.assertEqual(modes(descriptor()),("auto","source","light","compact"))

    def test_utf8_tail_at_token_limit(self):
        from micarun.language import final_segment
        self.assertEqual(final_segment("中文 \ufffd",False),"中文 ")
        self.assertEqual(final_segment("\ufffd",True),"\ufffd")
        self.assertEqual(final_segment("好🌇",False),"好🌇")

    def test_validate_quantize(self):
        self.assertTrue(validate("quantize",dict(model=NINE,bits=4,useAuto=True))["useAuto"])
        for args in (dict(model=NINE,bits=True),dict(model="../",bits=4),
                     dict(model=NINE,bits=4,useAuto=1),dict(bits="3")):
            with self.assertRaises(RunError):
                validate("quantize",args)


class Registry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.bank = PrecisionBank(self.data,MODELS)
        self.bank.root.mkdir()

    def stage(self, auto=False):
        task = Task("q","quantize",dict(model=WHISPER,bits=5,useAuto=auto))
        task.checkpoint = Preparation(self.bank.root)
        self.addCleanup(task.discard)
        (task.checkpoint.stage/"ggml-base.bin").write_bytes(b"data")
        self.bank.seal(task)
        return task

    def test_ownership_restart_and_removal(self):
        self.bank.finish(self.stage())
        saved = PrecisionBank(self.data,MODELS)
        self.assertEqual(saved.selected[WHISPER],"5")
        self.assertEqual(saved.available(),{(WHISPER,5):4})
        path = saved.path(WHISPER,5)
        other = path/"personal"
        other.write_text("keep")
        with self.assertRaises(RunError):
            saved.remove(WHISPER,5)
        self.assertTrue(other.is_file())
        other.unlink()
        saved.remove(WHISPER,5)
        self.assertFalse(path.exists())
        self.assertEqual(PrecisionBank(self.data,MODELS).selected[WHISPER],"auto")
        self.bank = PrecisionBank(self.data,MODELS)
        self.bank.finish(self.stage(auto=True))
        self.assertEqual(self.bank.selected[WHISPER],"auto")

    def test_runtime_calibration_does_not_invalidate_copy(self):
        self.bank.models={k:dict(row) for k,row in MODELS.items()}
        self.bank.finish(self.stage())
        self.bank.models[WHISPER].update(calibration={"cached":True},layerSavings=[0,3,4],
                                         inspection={"targets":[8,5],"layers":0},autoCandidate=True,
                                         _probes={"5":{}},_comparisons={"5":{}},_requiresProbe=True)
        self.assertEqual(self.bank.read(WHISPER,5),self.bank.versions[WHISPER,5])
        self.bank.remove(WHISPER,5)
        self.assertFalse(self.bank.path(WHISPER,5).exists())

    def test_cannot_retarget_revision_or_file(self):
        self.bank.finish(self.stage())
        marker=self.bank.path(WHISPER,5)/".micarun"
        row=json.loads(marker.read_text())
        for update in ({"revision":"older"},{"files":[dict(row["files"][0],name="../other")]}):
            marker.write_text(json.dumps({**row,**update}))
            bad=PrecisionBank(self.data,MODELS)
            self.assertFalse(bad.available())
            self.assertNotIn(WHISPER,bad.selected)
            self.assertIn("5",bad.information()[WHISPER]["damaged"])
            with self.assertRaises(RunError):
                bad.remove(WHISPER,5)
            self.assertTrue(marker.exists())

    def test_rollback_if_preferences_fail(self):
        task=self.stage()
        with patch("micarun.precision.write_json",side_effect=OSError):
            with self.assertRaises(RunError):
                self.bank.finish(task)
        self.assertFalse(self.bank.available())
        self.assertFalse(self.bank.path(WHISPER,5).exists())
        self.assertTrue(task.checkpoint.stage.is_dir())

    def test_never_touch_unknown_or_symlinked_files(self):
        outside=self.data/"unmanaged"
        outside.mkdir()
        self.bank.path(SMALL_QWEN,3).symlink_to(outside)
        for source,bits in ((SMALL_QWEN,3),(NINE,8),(NINE,2),(WHISPER,True),("../",3)):
            with self.assertRaises(RunError):
                self.bank.validate_new(source,bits)
            with self.assertRaises(RunError):
                self.bank.remove(source,bits)
        for mode in ("3","2","16","light",3,None):
            with self.assertRaises(RunError):
                self.bank.save(SMALL_QWEN,mode)
        self.assertTrue(outside.exists())

    def demand_controller(self):
        backend=Simulation()
        backend.bank=self.bank
        events=[]
        c=SimulatedController(Machine(),backend,events.append)
        self.addCleanup(c.close)
        with c.condition:
            c.installed.append(NINE)
            c.cap=9*GIB
        return c,events

    def test_deferred_permission_saved_once_and_cancelled(self):
        c,events=self.demand_controller()
        with self.assertRaises(RunError):
            c.change_precision(SMALL_QWEN,"auto4")
        with c.condition:
            c.change_precision(NINE,"auto4")
            self.assertEqual(PrecisionBank(self.data,MODELS).selected[NINE],"auto4")
            job=c.submit("prompt","chat",dict(PROMPT,model=NINE))
            self.assertTrue(c.condition.wait_for(lambda: "quantize" in c.busy,2))
            pack=c.busy["quantize"]
            self.assertEqual(job.waits_for,pack.id)
            self.assertTrue(pack.automatic_copy)
            self.assertEqual(pack.args,dict(model=NINE,bits=4,useAuto=True))
            self.assertEqual(PrecisionBank(self.data,MODELS).selected[NINE],"auto")
            c.cancel("prompt")
            self.assertTrue(pack.cancel.is_set())
            self.assertTrue(c.condition.wait_for(lambda: not c.busy,2))
            c.submit("again","chat",dict(PROMPT,model=NINE))
            self.assertTrue(c.condition.wait_for(lambda: not c.queue,2))
        self.assertEqual(len([e for e in events if e.get("kind")=="quantize" and e["event"]=="queued"]),1)

    def test_no_background_work_without_usable_budget_or_permission(self):
        c,events=self.demand_controller()
        with c.condition:
            for ident,mode,cap in (("standard","auto",9*GIB),("manual","8",9*GIB),
                                   ("no-room","auto4",5*GIB)):
                c.cap=cap
                c.change_precision(NINE,mode)
                task=c.submit(ident,"chat",dict(PROMPT,model=NINE))
                c._tick()
                self.assertNotIn(task,c.queue)
            c.cap=9*GIB
            api=c.submit("client","chat",dict(PROMPT,model=NINE),sink=events.append)
            self.assertFalse(api.on_demand)
            c._tick()
            self.assertNotIn(api,c.queue)
            self.assertFalse(c.busy or c.queue)
        self.assertEqual(4,len([e for e in events if e["event"]=="failed"]))
        self.assertFalse(any(e.get("kind")=="quantize" for e in events))

    def test_same_model_waiters_share_conversion(self):
        c,events=self.demand_controller()
        with c.condition:
            c.change_precision(NINE,"auto4")
            a=c.submit("first","chat",dict(PROMPT,model=NINE))
            c._tick()
            b=c.submit("second","chat",dict(PROMPT,model=NINE))
            c._tick()
            self.assertTrue(a.waits_for and b.waits_for==a.waits_for)
            self.assertTrue(c.condition.wait_for(lambda: "quantize" in c.busy,2))
            pack=c.busy["quantize"]
            c.cancel("first")
            self.assertFalse(pack.cancel.is_set())
            c.cancel(pack.id)
            self.assertTrue(c.condition.wait_for(lambda: not c.busy and not c.queue,2))
        self.assertTrue(any(e.get("id")=="second" and e["event"]=="failed" for e in events))

    def test_revoke_before_admission(self):
        c,_=self.demand_controller()
        with c.condition:
            c.change_precision(NINE,"auto4")
            c.submit("first","chat",dict(PROMPT,model=NINE))
            c.change_precision(NINE,"auto")
            c._tick()
            self.assertFalse(c.queue or c.busy)

    def test_desktop_snapshot_is_independent_of_api(self):
        backend=Simulation()
        backend.bank=self.bank
        c=SimulatedController(Machine(),backend,lambda m:None)
        self.addCleanup(c.close)
        with c.condition:
            c.installed.append(SMALL_QWEN)
            c.change_precision(SMALL_QWEN,"4")
            t=c.submit("a","chat",dict(PROMPT,model=SMALL_QWEN))
            c.change_precision(SMALL_QWEN,"auto")
            self.assertEqual(t.precision_modes[SMALL_QWEN],"4")
            self.assertFalse(c.submit("b","chat",PROMPT,sink=lambda m:None).precision_modes)
            c.cancel("a")
            c.cancel("b")
            q=c.submit("c","quantize",dict(model=SMALL_QWEN,bits=3))
            self.assertTrue(q.background)
            with self.assertRaises(RunError):
                c.change_precision(SMALL_QWEN,"4")
            with self.assertRaises(RunError):
                c.submit("d","quantize",dict(model=SMALL_QWEN,bits=3))
            c.cancel("c")


class Scheduling(unittest.TestCase):
    def decide(self,mode="auto",model=NINE,**overrides):
        models={**MODELS,ELASTIC_ID:descriptor()}
        args=dict(models=models,installed=list(models),preference="balanced",cap=24*GIB,
                  available=20*GIB,pressure="normal",busy={},warm="",footprints={})
        args.update(overrides)
        task=Task("a","chat",dict(model=model),precision_modes={model:mode},adaptive=True,
                  variants={(NINE,6):7_500_000_000,(NINE,4):5_100_000_000})
        return plan(task,**args)

    def test_choose_only_existing_copies(self):
        self.assertEqual(self.decide().bits,8)
        self.assertEqual(self.decide(available=11*GIB).bits,6)
        self.assertEqual(self.decide(available=9*GIB).bits,4)
        self.assertEqual(self.decide(pressure="warning").bits,6)
        self.assertEqual(self.decide("8",available=9*GIB).action,"wait")
        self.assertEqual(self.decide("8",cap=9*GIB).action,"reject")
        self.assertEqual(self.decide("6",pressure="warning").bits,6)
        self.assertEqual(self.decide("4",pressure="critical").action,"wait")
        self.assertEqual(self.decide("4",warm=NINE,warm_bits=8).action,"evict")
        self.assertEqual(self.decide("4",warm=NINE,warm_bits=4).action,"run")

    def test_refining_requires_the_original_source_budget_even_after_restart(self):
        args=dict(models=MODELS,installed=list(MODELS),preference="balanced",cap=24*GIB,
                  available=9*GIB,pressure="normal",busy={},warm="",footprints={})
        task=Task("compare","quantize",dict(model=NINE,bits=4,useAuto=True))
        self.assertEqual(plan(task,**args).action,"run")
        task.progress["refine"]=True
        self.assertEqual(plan(task,**args).action,"wait")
        args["available"]=20*GIB
        ready=plan(task,**args)
        self.assertEqual(ready.action,"run")
        self.assertGreaterEqual(ready.amount,MODELS[NINE]["bytes"]+GIB)

    def test_disk_and_memory_are_distinct_and_match_admission(self):
        from micarun.precision import reservations
        model=MODELS[NINE]
        charges=reservations(model)
        self.assertEqual(charges["8"],self.decide().amount)
        self.assertGreater(charges["4"],model["precisionBytes"]["4"])
        self.assertGreater(charges["8"],charges["6"])
        self.assertGreater(charges["6"],charges["4"])
        self.assertGreater(charges["4"],charges["3"])
        from micarun.planner import variant_cost
        task=Task("budget","chat",dict(model=NINE),variants={(NINE,4):model["precisionBytes"]["4"]})
        # Before conversion reserve the larger, regrouped layout. Once
        # installed the model library and scheduler both use actual bytes.
        self.assertGreater(charges["4"],variant_cost(task,model,4))
        measured=reservations(model,{(NINE,4):{"bytes":model["precisionBytes"]["4"]}})
        self.assertEqual(measured["4"],variant_cost(task,model,4))
        self.assertEqual(reservations(descriptor()),{})
        self.assertEqual(reservations(MODELS[VIDEO]),{})

    def test_balanced_keeps_three_bit_last(self):
        job=Task("j","chat",dict(model=SMALL_QWEN),variants={(SMALL_QWEN,3):270_000_000},
                 precision_modes={SMALL_QWEN:"auto"})
        self.assertEqual(profiles(job,MODELS[SMALL_QWEN],"warning"),[4,3])
        job.deep=True
        self.assertEqual(profiles(job,MODELS[SMALL_QWEN],"warning"),[3,4])
        job.precision_modes[SMALL_QWEN]="3"
        self.assertEqual(profiles(job,MODELS[SMALL_QWEN],"normal"),[3])

    def test_live_change_requires_sustained_warning_and_is_limited_to_one(self):
        row=MODELS[NINE]
        task=Task("j","chat",dict(model=NINE),adaptive=True,bits=8,cursor=12,
                  charge=row["estimateMiB"]*MIB,precision_modes={NINE:"auto"},
                  variants={(NINE,6):7_500_000_000,(NINE,4):5_100_000_000,
                            (SMALL_QWEN,3):270_000_000})
        self.assertFalse(lighter_copy(task,row,"warning",2*GIB,0,1))
        self.assertFalse(lighter_copy(task,row,"warning",2*GIB,1,4))
        self.assertFalse(lighter_copy(task,row,"normal",2*GIB,1,6))
        self.assertFalse(lighter_copy(task,row,"warning",2*GIB,1,8))
        self.assertFalse(lighter_copy(task,row,"warning",2*GIB,1,10))
        self.assertEqual(lighter_copy(task,row,"warning",2*GIB,1,11),6)
        task.deep=True
        self.assertEqual(lighter_copy(task,row,"warning",2*GIB,1,12),4)
        task.next_bits=6
        self.assertEqual(profiles(task,row,"normal"),[6])
        self.assertFalse(lighter_copy(task,row,"warning",500*MIB,1,13))
        task.next_bits=0
        task.reloads.append({"afterBits":6})
        task.bits=6
        self.assertFalse(lighter_copy(task,row,"warning",500*MIB,0,14))
        self.assertEqual(profiles(task,row,"warning"),[6])

    def test_live_change_excludes_unrelated_fixed_or_marginal_copies(self):
        row=MODELS[NINE]
        task=Task("j","chat",dict(model=NINE),bits=8,cursor=12,
                  charge=row["estimateMiB"]*MIB,precision_modes={NINE:"auto"},
                  variants={(SMALL_QWEN,6):345_000_000,(NINE,3):4_000_000_000})
        def urgent():
            return lighter_copy(task,row,"warning",500*MIB,0,1)
        self.assertFalse(urgent())
        task.deep=True
        self.assertEqual(urgent(),3)
        task.precision_modes.clear()
        self.assertFalse(urgent())
        task.precision_modes[NINE]="8"
        self.assertFalse(urgent())
        task.precision_modes[NINE]="auto"
        task.variants={(NINE,6):row["bytes"]-32*MIB}
        self.assertFalse(urgent())
        # A large KV window cannot be counted as savings on a weight swap.
        from micarun.memory_plan import window_charge
        long_row=dict(row,context=4096,kvBytesPerToken=128*1024,queryHeads=32)
        task.window=dict(context=32768,kvBits=16)
        task.charge=window_charge(long_row,row["estimateMiB"]*MIB,32768,16)
        self.assertFalse(lighter_copy(task,long_row,"warning",500*MIB,0,1))
        task.window={}
        task.charge=row["estimateMiB"]*MIB
        task.variants={(NINE,4):5_100_000_000}
        self.assertEqual(urgent(),4)
        task.cursor=0
        self.assertFalse(urgent())
        task.cursor=1
        task.yield_requested.set()
        self.assertFalse(urgent())

    def test_unknown_name_same_layout_and_measured_profile(self):
        from micarun.capabilities import supports_layers
        renamed=dict(MODELS[NINE],id="local-unknown-family")
        self.assertEqual(targets(renamed),(6,4,3))
        self.assertTrue(supports_layers(renamed))
        renamed["inspection"]=dict(status="fixed",targets=[],layers=0)
        self.assertFalse(targets(renamed))
        self.assertFalse(supports_layers(renamed))
        renamed["inspection"]=dict(status="pending",targets=[4,3],layers=8)
        self.assertTrue(supports_layers(renamed))
        self.assertEqual(targets(renamed),(4,3))

    def test_35b_fixed_tiers_and_9b_hysteresis(self):
        for mode,level in (("source",0),("light",1),("compact",2)):
            self.assertEqual(self.decide(mode,model=ELASTIC_ID).level,level)
        task=Task("a","chat",dict(model=NINE),adaptive=True,deep=True)
        policy(task,"warning",1500*MIB,1)
        self.assertEqual(task.target,2)
        for t in (2,8):
            policy(task,"normal",2900*MIB,t)
        self.assertEqual(task.target,2)
        for t in (9,14):
            policy(task,"normal",5000*MIB,t)
        self.assertEqual(task.target,0)
