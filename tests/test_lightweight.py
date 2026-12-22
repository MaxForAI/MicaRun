"""The 0.13 welcome flow must work before the user downloads anything."""
import plistlib
import sys
import unittest
from test_core import BASE, MODELS, PROMPT
sys.path.insert(0, str(BASE / "tools"))
from editions import PREVIEW_ID, PREVIEW_NAME, product_info
from update_feed import REPOSITORY
from micarun import VERSION
from micarun.machine import GIB
from micarun.planner import DEFAULT_MODEL, Task, plan
from micarun.precision import modes, targets
from micarun.profile import rank
from micarun.routing import WHISPER, available_models


class Lightweight(unittest.TestCase):
    def setUp(self):
        self.installed = [k for k, row in MODELS.items() if row["bundled"]]

    def test_only_one_small_text_model(self):
        self.assertEqual(self.installed, [DEFAULT_MODEL])
        model = MODELS[DEFAULT_MODEL]
        self.assertTrue(model["starter"])
        self.assertEqual(model["kind"], "chat")
        self.assertLess(model["bytes"], 200_000_000)
        self.assertEqual(modes(model), ("auto", "4", "3"))
        self.assertEqual(targets(model),(3,))
        self.assertFalse(MODELS[WHISPER]["bundled"])
        self.assertFalse(MODELS["qwen3-06-4bit"]["bundled"])
        exposed = available_models(MODELS, self.installed)
        self.assertEqual(exposed["chat"], ["auto", DEFAULT_MODEL])
        self.assertEqual(exposed["tts"], ["macos-speech"])
        self.assertFalse(exposed.get("asr"))

    def choose(self, task, **updates):
        opts = dict(models=MODELS, installed=self.installed, preference="balanced", cap=4*GIB,
                    available=6*GIB, pressure="normal", busy={}, warm="", footprints={}, asr_reserve=0)
        return plan(task, **{**opts, **updates})

    def test_offline_and_explicit_choice(self):
        for policy in ("balanced", "quality", "speed", "compact"):
            task = Task("a","chat",dict(PROMPT,model="auto"))
            self.assertEqual(self.choose(task,preference=policy).model, DEFAULT_MODEL)
        bigger = "qwen3-4b-instruct"
        self.installed.append(bigger)
        self.assertEqual(self.choose(task,cap=6*GIB).model,bigger)
        task = Task("a","chat",dict(PROMPT,model=DEFAULT_MODEL))
        self.assertEqual(self.choose(task).model,DEFAULT_MODEL)

    def test_video_does_not_require_speech(self):
        self.assertEqual(self.choose(Task("v","video",dict(audio=False))).action,"run")
        self.assertEqual(self.choose(Task("v","video",dict(audio=True,audioModel=WHISPER))).action,"reject")
        self.assertEqual(self.choose(Task("a","asr",dict(model=WHISPER))).action,"reject")

    def test_probe_does_not_download(self):
        state = dict(installed=self.installed, available=12*GIB, total=16*GIB, cap=8*GIB,
                     pressure="normal",asrReserve=0)
        sample = {"tps": 300}
        self.assertEqual(rank(MODELS,state,sample,0)["recommended"], DEFAULT_MODEL)
        self.assertEqual(rank(MODELS,state,sample,8*GIB)["recommended"], "qwen3-4b-instruct")
        self.assertEqual(state["installed"],[DEFAULT_MODEL])

    def test_isolated_build(self):
        source = plistlib.loads((BASE/"app/Info.plist").read_bytes())
        self.assertEqual(source["CFBundleShortVersionString"], VERSION)
        preview = product_info(source,"preview")
        self.assertNotIn("SUFeedURL",preview)
        self.assertEqual(preview["CFBundleIdentifier"], PREVIEW_ID)
        major,minor,_ = VERSION.split(".")
        self.assertEqual(PREVIEW_ID, "app.micarun.preview.v"+major+minor)
        self.assertEqual(preview["MicaRunPreviewDirectory"],f"MicaRun Preview {major}.{minor}")
        self.assertNotIn("MicaRunPreviewDirectory", product_info(source,"full"))
        self.assertEqual(preview["CFBundleName"], PREVIEW_NAME)
        self.assertNotEqual(PREVIEW_ID, source["CFBundleIdentifier"])
        self.assertEqual(REPOSITORY, "https://github.com/MicaHub/MicaRun")
        self.assertEqual(product_info(source, "full")["SUFeedURL"],
                         REPOSITORY + "/releases/latest/download/appcast.xml")
        self.assertEqual(set(source["CFBundleLocalizations"]), {"zh-Hans","en","ja","ko"})
