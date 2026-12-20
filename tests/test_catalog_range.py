"""Catalog integration without network, user data or a GPU."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_core import MODELS, DEFAULT_MODEL, PROMPT
from micarun.catalog import read_catalog
from micarun.chat_format import ChatFormat, FINAL
from micarun.engines import RunError
from micarun.imported import catalog_match, install, supported
from micarun.machine import GIB, MIB
from micarun.planner import Task, budget, plan, validate
from micarun.precision import modes, reservations, targets
from micarun.rank_tokenizer import BASE, SIZE, load_rank_tokenizer, special_table
from micarun.routing import accepts, available_models, updated_routes
from micarun.store import Store

NEW = {key:row for key,row in MODELS.items() if row.get("upstream")}


def route(name, gib, *, installed=None, free=None):
    args = validate("chat", dict(PROMPT, model=name))
    return plan(Task("test", "chat", args), models=MODELS,
                installed=list(MODELS) if installed is None else installed,
                cap=budget(gib*GIB), available=gib*GIB if free is None else free,
                preference="quality", pressure="normal", busy={}, warm="", footprints={}, asr_reserve=0)


class CatalogRange(unittest.TestCase):
    def test_sources_not_bundled_or_downloaded_by_auto(self):
        self.assertGreaterEqual(len(NEW), 67)
        self.assertGreaterEqual(len({m["publisher"] for m in NEW.values()}), 20)
        self.assertGreaterEqual(len({m["upstream"] for m in NEW.values()}), 65)
        self.assertEqual({k for k,m in MODELS.items() if m["bundled"]}, {DEFAULT_MODEL})
        self.assertEqual(len({(m["repository"],m["revision"]) for m in NEW.values()}), len(NEW))
        for name,row in NEW.items():
            with self.subTest(name=name):
                self.assertTrue(row["manualOnly"] and row["optional"] and row["license"])
                self.assertFalse(row["bundled"])
                self.assertTrue(0.5 <= row["sizeB"] <= 72)
                self.assertGreater(row["estimateMiB"] * MIB, row["bytes"])
                self.assertTrue(2048 <= row["context"] <= 8192)
                files = {s["name"] for s in row["files"]}
                self.assertTrue({"config.json","tokenizer_config.json"} <= files)
                self.assertTrue({"tokenizer.json","tokenizer.model","tiktoken.model"} & files)
                shards = [s for s in row["files"] if s["name"].endswith(".safetensors")]
                self.assertTrue(shards and all("sha256" in s for s in shards))
                self.assertTrue(all(supported(s["name"]) for s in row["files"]))
                self.assertEqual(row["bytes"], sum(s["bytes"] for s in row["files"]))
        self.assertEqual(route("auto",192,installed=[DEFAULT_MODEL,*NEW]).model, DEFAULT_MODEL)
        self.assertEqual(route("auto",192,installed=list(NEW)).action,"reject")

    def test_installed_ids_and_budgets(self):
        all_chat = available_models(MODELS, list(NEW))["chat"]
        self.assertEqual(set(all_chat), set(NEW))
        self.assertEqual(available_models(MODELS,[DEFAULT_MODEL])["chat"], ["auto",DEFAULT_MODEL])
        for name,row in NEW.items():
            with self.subTest(name=name):
                self.assertTrue(accepts(MODELS,"chat",name))
                self.assertFalse(accepts(MODELS,"asr",name))
                routes=updated_routes(MODELS,{},{"api:chat":name,"chat":DEFAULT_MODEL})
                self.assertEqual(routes["api:chat"],name)
                self.assertEqual(routes["chat"],DEFAULT_MODEL)
                self.assertEqual(route(name,192,installed=[DEFAULT_MODEL]).action,"reject")
                # A simulated admission is not a claim of successful hardware inference.
                decision=route(name,192)
                self.assertEqual((decision.action,decision.model,decision.bits),("run",name,row["bits"]))
                self.assertEqual(route(name,192,free=256*MIB).action,"wait")

    def test_published_test_labels_match_the_exact_revisions(self):
        folder = Path(__file__).resolve().parents[1]/"docs/measurements"
        checks = json.loads((folder/"catalog-13.json").read_bytes())
        self.assertCountEqual((m["id"] for m in checks), NEW.keys())
        for record in checks:
            name = record["id"]
            row = NEW[name]
            with self.subTest(name=name):
                self.assertEqual(record["revision"],row["revision"])
                self.assertRegex(record["headerSha256"],r"^[a-f0-9]{64}$")
                self.assertEqual(record["shards"],sum(s["name"].endswith(".safetensors") for s in row["files"]))
                self.assertGreater(record["tensors"],record["layers"])
                self.assertEqual(record["conversionTargets"],list(targets(row)))
                self.assertEqual(len(record["templateTokens"]),3)
                self.assertTrue(all(0 < n < row["context"] for n in record["templateTokens"]))
                self.assertTrue(record["stopTokens"])
        samples = json.loads((folder/"catalog-smoke-13.json").read_bytes())
        self.assertCountEqual((m["id"] for m in samples),[key for key,m in NEW.items() if m.get("generated")])
        for run in samples:
            row = NEW[run["id"]]
            self.assertEqual((run["revision"],run["bits"]),(row["revision"],row["bits"]))
            self.assertCountEqual([(r["language"],r["trial"]) for r in run["samples"]],
                                  [(language,n) for language in ("zh","en") for n in (1,2,3)])
            self.assertTrue(all(r["peakBytes"]>0 and r["tokens"]>0 and r["tps"]>0 for r in run["samples"]))
            self.assertTrue(run["api"]["streamMatches"])

    def test_range_edges(self):
        self.assertEqual(route("qwen25-0-5b-4bit",8).action,"run")
        large = {row["bits"]:row for row in NEW.values() if row["sizeB"]==72}
        self.assertEqual(set(large),{3,4,8})
        for width,row in large.items():
            self.assertEqual(route(row["id"],36).action,"reject")
            self.assertEqual(reservations(row)[str(width)],row["estimateMiB"]*MIB)
        self.assertEqual(route(large[3]["id"],64).action,"run")
        self.assertEqual(route(large[4]["id"],96).action,"run")
        self.assertEqual(route(large[8]["id"],96).action,"reject")
        self.assertEqual(route(large[8]["id"],192).action,"run")
        self.assertEqual(modes(large[3]),("3",))
        self.assertEqual(targets(large[8]),(6,4,3))
        self.assertIn("auto4",modes(large[8]))

    def test_precisions_follow_verified_layout(self):
        for key,row in NEW.items():
            with self.subTest(name=key):
                if row.get("sourceOnly"):
                    self.assertEqual(modes(row),(str(row["bits"]),))
                    self.assertEqual(targets(row),())
                else:
                    self.assertIn("auto",modes(row))
                    self.assertTrue(targets(row))
        self.assertEqual(modes(NEW["qwen35-35b-a3b-4bit"]),("4",))
        self.assertEqual(modes(NEW["gpt-oss-20b-mxfp4-q8"]),("4",))

    def test_insufficient_disk_blocks_large_download_before_any_network(self):
        row = NEW["qwen25-72b-4bit"]
        control=SimpleNamespace(bank=SimpleNamespace(root=Path("weights"),versions={}))
        with patch("micarun.store.shutil.disk_usage",return_value=SimpleNamespace(free=20*GIB)):
            with self.assertRaisesRegex(RunError,"剩余空间"):
                Store(control)._intent(row,{"mode":"auto"})

    def test_reject_unsafe_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"catalog.json"
            for field,value in (("upstream","../app"),("publisher","<a>"),("architecture","unsafe/path"),
                                ("sizeB",True),("manualOnly",False),("bundled",True)):
                row=dict(next(iter(NEW.values())), **{field:value})
                path.write_text(json.dumps([row]))
                with self.assertRaises(ValueError):
                    read_catalog(path)

    def test_matched_import_releases_transfer_slot_only_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"download"
            source.mkdir()
            (source/"config.json").write_text("{}")
            model=next(iter(NEW.values()))
            events=[]
            control=SimpleNamespace(condition=threading.Condition(), bank=SimpleNamespace(root=Path(tmp)/"versions"),
                                    engines=SimpleNamespace(models=NEW), emit=events.append)
            store=Store(control)
            def transfer(row,path,cancel):
                events.append({"result":"installed","name":row["id"]})
                # A subsequent transfer could already own the slot.
                store.current={"name":"next"}
            with patch("micarun.imported.catalog_match",return_value=model), \
                    patch.object(store,"install_matched",side_effect=transfer):
                install(store,source,threading.Event())
            self.assertEqual(events,[{"result":"installed","name":model["id"]}])
            self.assertEqual(store.current,{"name":"next"})

    def test_folder_match_checks_weights_template_and_auxiliary_blobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            text=b"abc"
            (folder/"config.json").write_bytes(text)
            config=dict(name="config.json",bytes=3,gitBlob=hashlib.sha1(b"blob 3\0abc",usedforsecurity=False).hexdigest())
            shard=dict(name="model.safetensors",bytes=42,sha256="9"*64)
            row=dict(kind="chat",files=[shard,config],upstream="author/model")
            specs=[shard,dict(name="config.json",bytes=3,sha256=hashlib.sha256(text).hexdigest())]
            def match(files):
                return catalog_match(folder,files,[row],threading.Event())
            self.assertIs(match(specs),row)
            self.assertIsNone(match([dict(shard,sha256="a"*64),specs[1]]))
            self.assertIsNone(match([*specs,dict(name="chat_template.jinja")]))
            (folder/"config.json").write_bytes(b"def")
            self.assertIsNone(match(specs))


class ToyTokenizer:
    eos_token_ids = {1}
    chat_template = "<end_of_turn>"

    def apply_chat_template(self,messages,**options):
        self.last = messages
        self.options = options
        return [1,2]

    def convert_tokens_to_ids(self,token):
        return 106

    def convert_ids_to_tokens(self,token):
        return "<end_of_turn>"

    def encode(self,text,**options):
        return [ord(c) for c in text]

    def decode(self,tokens):
        return "".join(map(chr,tokens))


class ChatTemplates(unittest.TestCase):
    def test_rank_tables_preserve_sparse_ids_and_reject_collisions(self):
        tokens = {"bos_token":"[BOS]", "eos_token":"[EOS]", "pad_token":"[PAD]", "unk_token":"[UNK]"}
        given = {str(i):{"content":s} for i,s in zip((BASE,BASE+1,SIZE-1,SIZE-2),tokens.values())}
        config = dict(tokens, tokenizer_class="TikTokenTokenizer", added_tokens_decoder=given)
        table = special_table(config)
        self.assertEqual(table[:2],["[BOS]","[EOS]"])
        self.assertEqual(table[-2:],["[UNK]","[PAD]"])
        self.assertEqual(len(table),SIZE-BASE)
        for key in (BASE-1,BASE+8,SIZE):
            with self.subTest(key=key), self.assertRaises(ValueError):
                special_table(dict(config,added_tokens_decoder={**given,str(key):{"content":"[EOS]"}}))

    def test_foreign_rank_table_is_never_interpreted_even_with_same_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with (path/"tiktoken.model").open("wb") as data:
                data.truncate(2795286)
            with self.assertRaisesRegex(ValueError,"Unknown rank"):
                load_rank_tokenizer(path,dict(vocab_size=SIZE))

    def test_stop_marker_must_roundtrip(self):
        tokenizer=ToyTokenizer()
        turn=ChatFormat(tokenizer,PROMPT["messages"])
        self.assertTrue(turn.include(42))
        self.assertEqual(turn.stop,{1,106})
        self.assertEqual(tokenizer.eos_token_ids,{1})
        tokenizer.convert_ids_to_tokens=lambda value:"<unk>"
        self.assertEqual(ChatFormat(tokenizer,PROMPT["messages"]).stop,{1})

    def test_channel_marker_does_not_leak_or_duplicate_on_resume(self):
        tokenizer=ToyTokenizer()
        tokenizer.chat_template=FINAL
        tokens=tokenizer.encode("<|channel|>analysis<|message|>test<|end|>"+FINAL+"Answer")
        for boundary in range(len(tokens)+1):
            fmt=ChatFormat(tokenizer,PROMPT["messages"])
            prefix=[i for i in tokens[:boundary] if fmt.include(i)]
            resumed=ChatFormat(tokenizer,PROMPT["messages"])
            for token in tokens[:boundary]:
                resumed.include(token)
            suffix=[i for i in tokens[boundary:] if resumed.include(i)]
            self.assertEqual(tokenizer.decode(prefix+suffix),"Answer")

    def test_alternating_role_fallback_preserves_text_and_original_turns(self):
        class RejectedRole(Exception):
            pass
        class Alternating(ToyTokenizer):
            def apply_chat_template(self,messages,**options):
                if messages[0]["role"]!="user":
                    raise RejectedRole
                return super().apply_chat_template(messages,**options)
        tok=Alternating()
        turns=[{"role":"system","content":"One"},{"role":"system","content":"Two"},*PROMPT["messages"]]
        before=deepcopy(turns)
        module=SimpleNamespace(TemplateError=RejectedRole)
        with patch.dict("sys.modules",{"jinja2.exceptions":module}):
            ChatFormat(tok,turns)
            self.assertEqual(tok.last,[dict(role="user",content="One\n\nTwo\n\n北京是什么？")])
            self.assertEqual(turns,before)
            with self.assertRaises(RejectedRole):
                ChatFormat(tok,turns[:1])
