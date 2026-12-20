import json
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

from test_core import DEFAULT_MODEL, MODELS
from micarun.capabilities import inspect, candidate, block_tag, supports_layers
from micarun.calibration import apply_cached, identity, checksum, read_cache, layouts, risk, acceptable, SCHEMA
from micarun.imported import config_at, local_title, describe, discover
from micarun.planner import Task, profiles, lighter_copy
from micarun.precision import modes, estimate
from micarun.repack import BlockLog, layout, private_file, refine_needed


class Recognition(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)

    def stack(self,bits=6,group=32):
        data={"model_type":"unlisted_architecture"}
        if bits!=16:
            data["quantization"]=dict(bits=bits,group_size=group,mode="affine")
        (self.root/"config.json").write_text(json.dumps(data))
        table={}
        at=0

        def put(k,shape,typ):
            nonlocal at
            size=shape[0]*shape[1]*(4 if typ=="U32" else 2)
            table[k]=dict(shape=shape,dtype=typ,data_offsets=[at,at+size])
            at+=size

        for idx in range(12):
            for leaf in ("fc1","fc2"):
                prefix=f"deep.backbone.blocks.{idx}.ffn.{leaf}."
                if bits==16:
                    put(prefix+"weight",[4,128],"F16")
                else:
                    put(prefix+"weight",[4,128*bits//32],"U32")
                    put(prefix+"scales",[4,128//group],"BF16")
                    put(prefix+"biases",[4,128//group],"BF16")
        header=json.dumps(table).encode()
        path=self.root/"model.safetensors"
        path.write_bytes(struct.pack("<Q",len(header))+header+bytes(at))
        files=[dict(name=path.name,bytes=path.stat().st_size)]
        return dict(id="random",kind="chat",bits=bits,files=files,revision="abc")

    def test_no_id_or_family_allowlist(self):
        for bits,group,expected in [(4,64,(3,)),(6,32,(4,3)),(8,128,(6,4,3)),(16,64,(8,6,4,3))]:
            row=self.stack(bits,group)
            inspect(row,self.root)
            self.assertEqual(candidate(row),expected)
            self.assertEqual(row["inspection"]["architecture"],"unlisted_architecture")
            self.assertEqual(row["inspection"]["layers"],8)
            self.assertEqual(row["inspection"]["group"],group)
            self.assertEqual(row["inspection"]["projections"],24)
            self.assertTrue(supports_layers(row))
            self.assertIn("auto",modes(row))
            self.assertEqual(modes(row),modes(dict(row,id="renamed")))

    def test_reblocking_does_not_change_matrix_columns_or_omit_scale_overhead(self):
        for bits,group in ((8,128),(8,64),(6,64),(16,64)):
            with self.subTest(bits=bits,group=group):
                row=self.stack(bits,group)
                inspect(row,self.root)
                file=self.root/"model.safetensors"
                _,groups,_,dst,header,size=layout([file],bits,4,group,target_group=32)
                self.assertEqual(len(groups),24)
                for w,s,b in groups:
                    self.assertEqual(dst[w]["shape"],[4,16])
                    for key in (s,b):
                        self.assertEqual(dst[key]["shape"],[4,4])
                self.assertEqual(size,24*4*(64+16))
                self.assertGreaterEqual(estimate(row,4),len(header)+size)
                _,_,_,_,original_header,_=layout([file],bits,4,group)
                self.assertNotEqual(original_header,header)
                for invalid in (0,16,128.0):
                    with self.assertRaises(ValueError):
                        layout([file],bits,4,group,target_group=invalid)

    def test_smaller_groups_only_after_a_failed_paired_four_bit_comparison(self):
        r=dict(group=64,bits=4)
        fail=dict(automatic=False)
        self.assertTrue(refine_needed(r,fail,True))
        self.assertTrue(refine_needed(dict(r,group=128),None,True))
        self.assertFalse(refine_needed(dict(r,group=32),fail,True))
        self.assertFalse(refine_needed(dict(r,bits=6),fail,True))
        self.assertFalse(refine_needed(r,dict(automatic=True),True))
        self.assertFalse(refine_needed(r,fail,False))

    def test_bad_shape_overrides_catalog_hint(self):
        row=self.stack()
        self.assertTrue(candidate(row))
        source=self.root/"model.safetensors"
        source.write_bytes(source.read_bytes()[:-8])
        inspect(row,self.root)
        self.assertFalse(candidate(row))
        self.assertEqual(modes(row),("6",))

    def test_unquantized_weights_emit_scales_and_biases(self):
        self.stack(16)
        _,groups,used,output,_,size=layout([self.root/"model.safetensors"],16,8)
        self.assertEqual(len(used),len(groups))
        self.assertEqual(size,24*4*(128+2*4))
        w,s,b=groups[0]
        self.assertEqual(output[w]["shape"],[4,32])
        self.assertEqual(output[s]["dtype"],"F16")
        self.assertEqual(output[b]["shape"],[4,2])

    def test_declared_mode_and_unknown_group_not_trusted(self):
        row=self.stack()
        for mode,group in (("q4",32),("affine",17),("affine",128)):
            info=dict(model_type="not_listed",quantization=dict(bits=6,group_size=group,mode=mode))
            (self.root/"config.json").write_text(json.dumps(info))
            inspect(row,self.root)
            self.assertFalse(row["inspection"]["targets"])
            self.assertFalse(supports_layers(row))

    def test_asr_header_over_name(self):
        path=self.root/"renamed.bin"
        row=dict(id="renamed",kind="asr",bits=16,files=[{"name":path.name}])
        for kind,targets in ((1,(8,5)),(1001,(8,5)),(7,()),(8,())):
            path.write_bytes(struct.pack("<12i",0x67676d6c,*range(1,11),kind))
            inspect(row,self.root)
            self.assertEqual(candidate(row),targets)
        path.write_bytes(b"invalid")
        inspect(row,self.root)
        self.assertFalse(candidate(row))

    def test_import_name_and_alt_depth_fields_are_not_model_ids(self):
        self.stack()
        config=self.root/"config.json"
        cfg=json.loads(config.read_text())
        config.write_text(json.dumps(dict(cfg,n_layer=12,n_positions=2048)))
        (self.root/"tokenizer_config.json").write_text(json.dumps(dict(chat_template="synthetic")))
        (self.root/"tokenizer.json").write_text("{}")
        import hashlib
        specs=[dict(name=p.name,bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
               for p in sorted(self.root.iterdir())]
        a=describe(self.root,specs,"My Chat Model")
        b=describe(self.root,specs,"另一个名字")
        self.assertEqual(a["title"],"My Chat Model")
        self.assertEqual(a["id"],b["id"])
        self.assertEqual(a["context"],2048)
        self.assertTrue(a["manualOnly"])
        self.assertEqual(a["inspection"]["architecture"],"unlisted_architecture")
        for name in ("../outside","<div>","x\\y","a"*48+"0","0123456789abcdef"*3):
            self.assertEqual(local_title(name,"demo",10,"abcdef12"),"demo · 10L · abcdef")
        # Reload both older list manifests and the named format.
        manifests=self.root/"imports"
        manifests.mkdir()
        dest=self.root/"models"/a["id"]
        dest.mkdir(parents=True)
        for spec in specs:
            (self.root/spec["name"]).rename(dest/spec["name"])
        for entry in (specs,dict(files=specs,label=a["title"])):
            (manifests/(a["id"]+".json")).write_text(json.dumps(entry))
            registry={}
            discover(self.root,registry)
            self.assertIn(a["id"],registry)
            if isinstance(entry,dict):
                self.assertEqual(registry[a["id"]]["title"],a["title"])

    def test_untrusted_loader_fields(self):
        for item in ({"auto_map":{"foo":"bad"}},{"model_file":"custom.py"},
                     {"text_config":{"trust_remote_code":True}},{"tokenizer_file":"../tokenizer.json"}):
            (self.root/"config.json").write_text(json.dumps(item))
            with self.assertRaises(ValueError):
                config_at(self.root,"config.json")

    def test_leave_attention_and_experts_unchanged(self):
        self.assertTrue(block_tag("stack.layers.5.feed_forward.w2"))
        self.assertTrue(block_tag("model.h.14.mlp.c_fc"))
        for key in ("model.layers.4.self_attn.k_proj","model.layers.2.mlp.experts.2.down_proj",
                    "lm_head","model.layers.3.mlp.router","model.layers.1.input_layernorm"):
            self.assertIsNone(block_tag(key))

    def test_layouts_compare_unique_joint_subsets_and_keep_a_nested_prefix(self):
        scores={i:float(i) for i in range(2,12)}
        sizes={i:50 for i in scores}
        options=list(layouts(scores,sizes,14,[11,2],6))
        self.assertGreater(len(options),1)
        unique=set()
        for _,order in options:
            self.assertEqual(order[:2],[11,2])
            self.assertEqual(sorted(order),sorted(scores))
            self.assertNotIn(frozenset(order[:6]),unique)
            unique.add(frozenset(order[:6]))
        self.assertEqual(len(list(layouts(scores,sizes,14,[],10))),1)

    def test_joint_selection_accounts_for_worst_group_and_final_gate(self):
        uniform=dict(kl=.02,worstKL=.025,agreement=.8,leastAgreement=.75)
        skewed=dict(uniform,worstKL=.08,leastAgreement=.4)
        self.assertLess(risk(uniform),risk(skewed))
        self.assertTrue(acceptable(uniform,1))
        self.assertFalse(acceptable(dict(uniform,kl=.042),1))
        self.assertFalse(acceptable(dict(uniform,agreement=.49),2))

    def test_revision_and_device_invalidate_calibration(self):
        row=self.stack()
        a=identity(row,"chip")
        self.assertEqual(a,identity(dict(row,id="unrelated-title"),"chip"))
        self.assertNotEqual(a,identity(row,"another"))
        self.assertNotEqual(a,identity(dict(row,revision="changed"),"chip"))

    def test_cache_with_edited_layer_order_is_ignored(self):
        path=self.root/"plan.json"
        note=dict(key="source",schema=SCHEMA,scores={1:.2,12:.1},order=[12,1])
        note["checksum"]=checksum(note)
        path.write_text(json.dumps(note))
        self.assertEqual(read_cache(path,"source")["order"],[12,1])
        note["order"].reverse()
        path.write_text(json.dumps(note))
        self.assertIsNone(read_cache(path,"source"))

    def test_cache_must_agree_with_current_layers_and_thresholds(self):
        adapter=SimpleNamespace(blocks={2:[],3:[]},low=3,savings={2:20,3:40},workspace=15)
        note=dict(order=[3,2],counts=[0,1,2],savings=[0,40,60],workspace=15,low=3,
                  elapsedMs=200,quality=[dict(kl=.01,agreement=.9)]*2)
        self.assertTrue(apply_cached(adapter,note))
        for override in (dict(order=[2,2]),dict(counts=[0,1,3]),dict(low=2),dict(workspace=0),
                         dict(quality=[dict(kl=.9,agreement=.3)]*2),dict(savings=[0,4000,7000]),
                         dict(quality=[dict(kl=False,agreement=True)]*2),
                         dict(quality=[dict(kl=0,agreement=float("nan"))]*2),
                         dict(quality=[dict(kl=0,agreement=.9)]*3),
                         dict(quality=[dict(kl=.01,agreement=.91)]),
                         dict(quality=[dict(kl=.01,agreement=.9,selection=dict(kl=.5,agreement=.4))]*2)):
            self.assertFalse(apply_cached(adapter,dict(note,**override)))

    def test_manual_only_copy_does_not_leak_into_auto(self):
        row=MODELS[DEFAULT_MODEL]
        job=Task("t","chat",dict(model=DEFAULT_MODEL))
        job.precision_modes[DEFAULT_MODEL]="auto"
        job.variants[DEFAULT_MODEL,3]=1
        job.manual_copies.add((DEFAULT_MODEL,3))
        job.deep=True
        job.bits=4
        job.cursor=500
        job.charge=10**10
        self.assertEqual(profiles(job,row,"warning"),[4])
        self.assertEqual(lighter_copy(job,row,"warning",100,1,30),0)
        job.precision_modes[DEFAULT_MODEL]="3"
        self.assertEqual(profiles(job,row,"normal"),[3])


class Blocks(unittest.TestCase):
    def test_torn_metadata_wrong_revision_and_corrupted_output(self):
        with tempfile.TemporaryFile() as file, tempfile.TemporaryFile() as ledger:
            ranges=[(0,3),(5,2)]
            payload=lambda:[b"abc",b"xy"]
            log=BlockLog(ledger,file,b"a")
            self.assertEqual(log.update(ranges,payload),5)
            retry=BlockLog(ledger,file,b"a")
            self.assertEqual(retry.update(ranges,lambda:self.fail("recomputed")),5)
            self.assertEqual(retry.reused,5)
            os.pwrite(file.fileno(),b"!",1)
            retry=BlockLog(ledger,file,b"a")
            retry.update(ranges,payload)
            self.assertEqual(retry.repaired,1)
            retry=BlockLog(ledger,file,b"b")
            retry.update(ranges,payload)
            self.assertFalse(retry.reused)
            ledger.truncate(18)
            retry=BlockLog(ledger,file,b"b")
            retry.update(ranges,payload)
            self.assertFalse(retry.reused)

    def test_output_cannot_follow_hardlink_or_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"target"
            p.write_bytes(b"trusted")
            q=Path(tmp)/"link"
            q.symlink_to(p)
            with self.assertRaises(OSError):
                private_file(q)
            q.unlink()
            q.hardlink_to(p)
            with self.assertRaises(ValueError):
                private_file(q)
            self.assertEqual(p.read_bytes(),b"trusted")
