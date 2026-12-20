"""Language coverage without depending on Node, Xcode or the user's locale."""
import json
from pathlib import Path
import plistlib
import re
import unittest


APP = Path(__file__).resolve().parents[1] / "app"
LOCALES = {"zh-Hans", "en", "ja", "ko"}


def unique(entries):
    if len(entries) != len(dict(entries)):
        raise ValueError("Duplicate message key")
    return dict(entries)


class Localization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words = json.loads((APP / "Messages.json").read_text(), object_pairs_hook=unique)

    def test_static_interface_strings_are_translated(self):
        # Interface literals in both Swift and JavaScript use L("…"). Source
        # language is the lookup key. User documents do not enter this table.
        required = set()
        for f in [*APP.glob("*.swift"), *(APP / "web").glob("*.js")]:
            for value in re.findall(r'\bL\("((?:[^"\\]|\\.)*)"', f.read_text()):
                required.add(json.loads('"' + value + '"'))
        self.assertGreater(len(required), 800)
        self.assertEqual(required - self.words.keys(), set())

    def test_translations_keep_placeholders_and_are_safe_as_attributes(self):
        for key, texts in self.words.items():
            self.assertEqual(len(texts), 3, key)
            placeholders = sorted(re.findall(r"\{\d+\}", key))
            for value in texts:
                self.assertIsInstance(value, str)
                self.assertTrue(value.strip(), key)
                self.assertNotRegex(value, r'["<>]', key)
                self.assertEqual(sorted(re.findall(r"\{\d+\}", value)), placeholders, key)
            for index in (0, 2):
                self.assertNotRegex(texts[index], r"[\u3400-\u9fff]", key)

    def test_bundle_and_privacy_strings(self):
        info = plistlib.loads((APP / "Info.plist").read_bytes())
        self.assertEqual(set(info["CFBundleLocalizations"]), LOCALES)
        prompts = [(APP / f"{code}.lproj/InfoPlist.strings").read_text() for code in LOCALES]
        self.assertEqual(len(set(prompts)), 4)
        for prompt in prompts:
            self.assertIn("NSMicrophoneUsageDescription", prompt)

    def test_update_errors_and_menu_titles_are_covered(self):
        for name in ("AppUpdates.swift", "Sidebar.swift", "WindowChrome.swift"):
            source = (APP / name).read_text()
            labels = set(re.findall(r'"([^"\n]*[\u3400-\u9fff][^"\n]*)"', source))
            self.assertEqual(labels - self.words.keys(), set(), name)
