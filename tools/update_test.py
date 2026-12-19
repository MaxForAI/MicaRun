"""Exercise MicaRun's real updater on macOS without publishing or replacing MicaRun."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess as sp
import tempfile
import threading
import time
import uuid

import sparkle
import update_feed

ROOT = sparkle.ROOT
CACHE = ROOT / ".build/swift-cache"
APP = "MicaRunUpdateCheck.app"
SCENARIOS = ("bad-feed", "wrong-bundle", "wrong-size", "bad-image", "cancel", "cancel-ready", "upgrade")


def compile_host(folder):
    exe = folder / "UpdateCheck"
    sp.run(["swiftc", "-swift-version", "5", "-target", "arm64-apple-macosx14.0",
            "-module-cache-path", CACHE, "-parse-as-library", "-D", "UPDATE_TESTS",
            "-F", sparkle.SDK, "-framework", "Sparkle", "-Xlinker", "-rpath", "-Xlinker",
            "@executable_path/../Frameworks", "app/Bridge.swift", "app/UpdateCatalog.swift",
            "app/AppUpdates.swift", "tools/UpdateCheck.swift", "-o", exe], check=True, cwd=ROOT)
    return exe


def temporary_keys():
    # Test-only key held in process memory. No access to the publisher's Keychain.
    return sp.check_output(["swift", "-module-cache-path", CACHE, "-e", """
        import Foundation
        import CryptoKit
        let k = Curve25519.Signing.PrivateKey()
        print(k.rawRepresentation.base64EncodedString())
        print(k.publicKey.rawRepresentation.base64EncodedString())
    """]).splitlines()


def bundle(exe, folder, info):
    app = folder / APP
    target = app / "Contents/MacOS"
    target.mkdir(parents=True)
    shutil.copy2(exe, target / exe.name)
    (target.parent / "Info.plist").write_bytes(plistlib.dumps(info))
    sparkle.embed(app)
    sp.run(["codesign", "--sign", "-", "--options", "runtime", "--force", app], check=True)
    return app


def run_test(exe, root, scenario, private, public):
    print("Testing", scenario, flush=True)
    web = root / "web"
    candidate = plistlib.loads((ROOT / "app/Info.plist").read_bytes())
    version = candidate["CFBundleShortVersionString"]
    build = candidate["CFBundleVersion"]
    assert int(build) > 1100
    directory = web / f"releases/download/v{version}"
    directory.mkdir(parents=True)
    requests = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            try:
                super().do_GET()
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(web)))
    repo = f"http://127.0.0.1:{server.server_port}"
    info = candidate.copy()
    info.pop("CFBundleIconFile", None)
    info.update(CFBundleIdentifier="app.micarun.updatetest." + uuid.uuid4().hex,
                CFBundleName="MicaRunUpdateCheck", CFBundleExecutable=exe.name, MicaRunEdition="full",
                CFBundleDisplayName="MicaRunUpdateCheck", CFBundleVersion="1100",
                CFBundleShortVersionString="0.11.0", SUPublicEDKey=public.decode(), TestRepository=repo,
                SUFeedURL=repo + "/unused", NSAppTransportSecurity={"NSAllowsLocalNetworking": True})
    installed = bundle(exe, root, info)
    info.update(CFBundleVersion=build, CFBundleShortVersionString=version, TestUpgraded=True)
    bundle(exe, root / "volume", info)
    os.symlink("/Applications", root / "volume/Applications")
    archive = directory / update_feed.archive_name(info)
    sp.run(["hdiutil", "create", "-quiet", "-fs", "HFS+", "-format", "UDZO",
            "-volname", "MicaRunUpdateTest", "-srcfolder", root / "volume", archive], check=True)
    if scenario == "wrong-bundle":
        info["CFBundleIdentifier"] = "app.micarun.updatetest.unrelated"
    feed = update_feed.create(archive, info, repository=repo, test_key=private)
    if scenario == "bad-feed":
        original = feed.read_bytes()
        edited = original.replace(b"<title>MicaRun</title>", b"<title>MicaRun!</title>")
        assert original != edited
        feed.write_bytes(edited)
    if scenario == "bad-image":
        with archive.open("r+b") as stream:
            original = stream.read(1)
            stream.seek(0)
            stream.write(bytes([original[0] ^ 1]))
    (root / "scenario").write_text(scenario)
    (root / "latest.json").write_text(json.dumps({
        "tag_name": f"v{version}", "draft": False, "prerelease": False,
        "assets": [{"name": x.name, "state": "uploaded",
                    "size": x.stat().st_size + int(scenario == "wrong-size" and x == archive)}
                   for x in (archive, feed)],
    }))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    events = root / "events"
    try:
        result = sp.run([installed / "Contents/MacOS/UpdateCheck"], timeout=80)
        deadline = time.monotonic() + 18
        while scenario == "upgrade" and result.returncode == 0 and events.exists() and time.monotonic() < deadline:
            if any(w in events.read_text() for w in ("relaunched", "rejected", "timeout", "unexpected")):
                break
            time.sleep(0.25)
        states = events.read_text().splitlines() if events.exists() else []
        print(scenario, result.returncode, states, requests, flush=True)
        result.check_returncode()
        got = plistlib.loads((installed / "Contents/Info.plist").read_bytes())
        assert got["CFBundleVersion"] == (build if scenario == "upgrade" else "1100")
        assert requests and requests[0].startswith(f"/releases/download/v{version}/appcast.xml")
        if scenario == "upgrade":
            assert states[-1] == "relaunched" and "waiting" in states and states.count("restarting") == 2
        elif scenario.startswith("cancel"):
            assert states[-1] == "cancelled" and "downloading" in states
            assert ("waiting" in states) == (scenario == "cancel-ready")
        else:
            assert states[-1] == "rejected" and "restarting" not in states
            assert ("downloading" in states) == (scenario == "bad-image")
        sp.run(["codesign", "--verify", "--strict", "--deep", installed], check=True)
    finally:
        server.shutdown()
        server.server_close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=SCENARIOS)
    args = parser.parse_args()
    sparkle.prepare()
    with tempfile.TemporaryDirectory(prefix="update-check-", dir=ROOT / ".build") as tmp:
        exe = compile_host(Path(tmp))
        private, public = temporary_keys()
        for scenario in (args.scenario,) if args.scenario else SCENARIOS:
            run_test(exe, Path(tmp) / scenario, scenario, private, public)
    print("MicaRun updater checks passed")


if __name__ == "__main__":
    main()
