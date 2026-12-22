"""Exercise the release tool without invoking codesign or using any credentials."""
from pathlib import Path
from subprocess import CompletedProcess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import release


UNAVAILABLE = CompletedProcess([], 1, "", "component: The timestamp service is not available.")


@patch("builtins.print")
@patch("release.time.sleep")
@patch("release.subprocess.run")
class SigningTests(unittest.TestCase):
    def test_retry_preserves_signer_timestamp_runtime_and_entitlements(self, run, sleep, log):
        run.side_effect = [UNAVAILABLE, CompletedProcess([], 0, "", "")]
        release.sign(Path("Downloader.xpc"), "example.child", "test-identity")
        sleep.assert_called_once_with(2)
        self.assertEqual(len(run.call_args_list), 2)
        self.assertEqual(run.call_args_list[0], run.call_args_list[1])
        self.assertEqual(run.call_args.args[0], (
            "codesign", "--force", "--sign", "test-identity", "--timestamp",
            "--identifier", "example.child", "--options", "runtime",
            "--preserve-metadata=entitlements", Path("Downloader.xpc")))

    def test_timestamp_outage_still_fails_the_release(self, run, sleep, log):
        run.return_value = UNAVAILABLE
        with self.assertRaises(RuntimeError):
            release.sign(Path("test.dmg"), "example.dmg", "test-identity", image=True)
        self.assertEqual(run.call_count, 6)
        self.assertEqual(sleep.call_count, 5)
        self.assertTrue(all("--timestamp" in c.args[0] for c in run.call_args_list))

    def test_other_signing_errors_are_not_retried(self, run, sleep, log):
        run.return_value = CompletedProcess([], 1, "", "invalid identity")
        with self.assertRaises(RuntimeError):
            release.sign(Path("component"), None, "test-identity")
        run.assert_called_once()
        sleep.assert_not_called()
