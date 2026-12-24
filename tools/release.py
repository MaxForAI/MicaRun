"""Prepare a local, notarized full release. Only 'submit' uploads the DMG to Apple."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

import sparkle
from update_feed import archive_name, check_key, create, sha256, verify_feed

ROOT = sparkle.ROOT
INFO = plistlib.loads((ROOT / "app/Info.plist").read_bytes())
VERSION = INFO["CFBundleShortVersionString"]
NAME = archive_name(INFO)
APP_ID = "app.micarun.desktop"
WORK = ROOT / ".build/releases" / VERSION
DEST = ROOT / "dist/notarized" / VERSION
SOURCE = ROOT / "dist/full/MicaRun.app"
MAGIC = {bytes.fromhex(v) for v in ("cffaedfe", "cefaedfe", "feedface", "feedfacf",
                                     "cafebabe", "cafebabf", "bebafeca", "bfbafeca")}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(*args, capture=False):
    # Retry only Apple's transient timestamp failure, keeping the exact flags
    # and identity. A keychain, entitlement or signature error must stop here.
    delays = iter((2, 5, 10, 20, 30))
    while True:
        proc = subprocess.run(args, cwd=ROOT, text=True, capture_output=capture)
        if not (proc.returncode and args[0] == "codesign" and "--timestamp" in args
                and "timestamp service is not available" in (proc.stderr or "").lower()):
            break
        delay = next(delays, None)
        if delay is None:
            break
        print(f"Timestamp unavailable for {Path(args[-1]).name}. Retrying in {delay}s.", flush=True)
        time.sleep(delay)
    if proc.returncode:
        if capture and args[:2] == ("xcrun", "notarytool") and "No Keychain password item" in proc.stderr:
            profile = args[args.index("--keychain-profile") + 1]
            raise SystemExit(f"No Apple credentials for {profile}. Restore this profile in Keychain using "
                             "xcrun notarytool store-credentials in an interactive terminal. "
                             "Keep the signed job and retry the same command.")
        if capture:
            print((proc.stderr or proc.stdout)[-850:], file=sys.stderr)
        raise RuntimeError(f"{Path(args[0]).name} {args[1]} failed ({proc.returncode})")
    return proc.stdout.strip() if capture else None


def save(path, data):
    tmp = path.with_suffix(".partial")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def revision():
    require(not run("git", "status", "--porcelain", capture=True), "Commit the source before signing")
    return run("git", "rev-parse", "HEAD", capture=True)


def identity(fingerprint):
    output = run("security", "find-identity", "-v", "-p", "codesigning", capture=True)
    found = re.findall(r'(?m)^\s*\d+\)\s+([0-9A-Fa-f]{40}) "Developer ID Application: .+ \(([A-Z0-9]{10})\)"\s*$', output)
    choices = [v for v in found if not fingerprint or v[0].upper() == fingerprint.upper()]
    require(len(choices) == 1, "Select one Developer ID Application certificate with --identity FINGERPRINT")
    return choices[0]


@contextmanager
def mount(image, folder):
    folder.mkdir()
    run("hdiutil", "attach", "-quiet", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", folder, image)
    try:
        require(os.readlink(folder / "Applications") == "/Applications", "Unexpected Applications link")
        app = folder / "MicaRun.app"
        require(not app.is_symlink() and app.is_dir(), "No MicaRun bundle")
        yield app
    finally:
        run("hdiutil", "detach", "-quiet", folder)
        if folder.exists():
            folder.rmdir()


def components(app):
    """Yield each nested code object before the bundle containing it."""
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    require(info == {**INFO, sparkle.EDITION: "full"} and info["CFBundleIdentifier"] == APP_ID,
            "Wrong application, edition or update configuration")
    sparkle.verify_layout(app)
    engine = app / "Contents/Resources/engine"
    main = app / "Contents/MacOS/MicaRun"
    files = []
    for item in sorted(app.rglob("*")):
        if item.is_relative_to(app / sparkle.FRAMEWORK):
            continue
        require(not item.is_symlink(), "Unexpected link in application")
        if item.is_file():
            with item.open("rb") as stream:
                if stream.read(4) in MAGIC:
                    files.append(item)
    workers = {"gguf-worker", "foundation-worker", "voice-worker", "video-worker",
               "movie-writer", "whisper-cli", "whisper-quantize"}
    require(main in files and len(files) == 44 and
            {engine / "bin" / name for name in workers} <= set(files) and
            {"libonnxruntime.1.24.2.dylib", "onnxruntime_pybind11_state.so"} <= {p.name for p in files},
            "Native component inventory changed. Review it before signing.")
    for item in files:
        if item != main:
            require(item.is_relative_to(engine), "Unexpected native component")
            label = re.sub("[^A-Za-z0-9.-]+", "-", item.name).strip("-.")
            suffix = hashlib.sha256(str(item.relative_to(app)).encode()).hexdigest()[:10]
            yield item, f"{APP_ID}.engine.{label}.{suffix}"
    for item in sparkle.signing_order(app):
        yield item, None
    yield app, APP_ID


def sign(path, identifier, signer, image=False):
    flags = ["--force", "--sign", signer, "--timestamp"]
    if identifier:
        flags.extend(["--identifier", identifier])
    if not image:
        flags.extend(["--options", "runtime"])
    if path.name == "Downloader.xpc":
        flags.append("--preserve-metadata=entitlements")
    run("codesign", *flags, path, capture=True)


def verify(path, identifier, team, image=False):
    require(re.fullmatch("[A-Z0-9]{10}", team), "Invalid developer team")
    requirement = ('anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists '
                   'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
                   f'and certificate leaf[subject.OU] = "{team}"')
    run("codesign", "--verify", "--strict", *(["--deep"] if path.is_dir() else []),
        "-R=" + requirement, path, capture=True)
    proc = subprocess.run(["codesign", "-d", "--verbose=4", path], text=True, capture_output=True, check=True)
    output = proc.stderr + proc.stdout
    if identifier:
        require(f"Identifier={identifier}" in output.splitlines(), "Unexpected signature identifier")
    if not image:
        require(re.search(r'flags=.*\([^)]*\bruntime\b', output), "Missing hardened runtime")
    require(f"TeamIdentifier={team}" in output.splitlines() and "Timestamp=" in output
            and "Authority=Developer ID Application:" in output, "Wrong signer or missing secure timestamp")


def test_image(image, job, team, *, notarized):
    run("hdiutil", "verify", "-quiet", image)
    verify(image, APP_ID + ".dmg", team, image=True)
    if notarized:
        run("xcrun", "stapler", "validate", image)
        run("spctl", "--assess", "--type", "open", "--context", "context:primary-signature", image)
    with mount(image, job / "check") as app:
        for item, identifier in components(app):
            verify(item, identifier, team)
        run(sys.executable, "-B", "tools/verify.py", app)
        if notarized:
            run("spctl", "--assess", "--type", "execute", app)
        else:
            for suite in ("smoke", "api_smoke", "video_smoke", "routing_smoke"):
                run(sys.executable, "-B", f"tools/{suite}.py", "--app", app)
            probe = job / "launch-probe"
            run("swiftc", "-swift-version", "5", "-target", "arm64-apple-macosx14.0", "-module-cache-path",
                ROOT / ".build/swift-cache", "tools/LaunchProbe.swift", "-o", probe)
            run(probe, app)
    print("Read-only image checks passed.")


def prepare(signer, team):
    commit = revision()
    job = Path(tempfile.mkdtemp(prefix="job-", dir=WORK))
    print("Signing job", job.name, flush=True)
    run(sys.executable, "-B", "tools/stage.py", "--full")
    run(sys.executable, "-B", "tools/verify.py", SOURCE)
    image = job / NAME
    with tempfile.TemporaryDirectory(dir=job) as tmp:
        volume = Path(tmp)
        volume.chmod(0o755)
        app = volume / "MicaRun.app"
        run("ditto", "--norsrc", "--noextattr", SOURCE, app)
        files = list(components(app))
        print(f"Signing {len(files)} code objects including Sparkle", flush=True)
        for item, identifier in files:
            sign(item, identifier, signer)
        (volume / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-quiet", "-volname", "MicaRun " + VERSION, "-srcfolder", volume,
            "-fs", "HFS+", "-format", "UDZO", "-imagekey", "zlib-level=6", image)
    sign(image, APP_ID + ".dmg", signer, image=True)
    test_image(image, job, team, notarized=False)
    require(commit == revision(), "Source changed during build")
    save(job / "signed.json", dict(commit=commit, team=team, sha256=sha256(image)))
    print(f"Ready locally. Submit to Apple with python3 -B tools/release.py submit --job {job.name}")


def service(profile, action, *args):
    output = run("xcrun", "notarytool", action, *args, "--keychain-profile", profile,
                 "--output-format", "json", capture=True)
    return json.loads(output)


def finish(job, profile, *, submit):
    image = job / NAME
    receipt = job / "submission.json"
    signed = json.loads((job / "signed.json").read_text())
    require(image.is_file() and not image.is_symlink() and signed["sha256"] == sha256(image),
            "Signed image changed")
    team = signed["team"]
    verify(image, APP_ID + ".dmg", team, image=True)
    if submit:
        require(signed["commit"] == revision(), "Sign from the current commit before submitting")
        require(not receipt.exists(), "Already submitted. Use resume with this job.")
        service(profile, "history")
        print("Submitting the signed image to Apple", flush=True)
        reply = service(profile, "submit", image, "--no-wait")
        save(receipt, {"id": reply["id"], **signed})
    state = json.loads(receipt.read_text())
    sid = str(uuid.UUID(state["id"]))
    require(state == {"id": sid, **signed}, "Submission receipt mismatch")
    print(f"Checking Apple submission {sid}. To continue later use resume --job {job.name}", flush=True)
    status = service(profile, "info", sid)
    if status["status"] == "In Progress":
        service(profile, "wait", sid, "--timeout", "30m")
        status = service(profile, "info", sid)
    save(job / "status.json", status)
    log = job / "apple-log.json"
    if status["status"] in {"Accepted", "Invalid", "Rejected"} and not log.exists():
        run("xcrun", "notarytool", "log", sid, "--keychain-profile", profile, log)
    require(status["status"] == "Accepted" and status["id"] == sid, "Apple did not accept this upload")
    report = json.loads(log.read_text())
    require(report["jobId"] == sid and report["status"] == "Accepted" and report["archiveFilename"] == NAME
            and report["sha256"] == signed["sha256"], "Apple log does not match this image")
    print("Apple accepted this exact submission. Stapling a copy.", flush=True)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="staple-", dir=job) as candidate:
        final = Path(candidate) / NAME
        shutil.copyfile(image, final)
        run("xcrun", "stapler", "staple", final)
        test_image(final, job, team, notarized=True)
        (final.parent / (NAME + ".sha256")).write_text(f"{sha256(final)}  {NAME}\n")
        create(final, INFO)
        verify_feed(final, INFO)
        require(not DEST.exists(), "Refusing to overwrite a previous notarized release")
        Path(candidate).rename(DEST)
    print("Prepared locally only", DEST)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("doctor", "sign", "submit", "resume", "verify"))
    parser.add_argument("--identity", help="Developer ID Application certificate fingerprint")
    parser.add_argument("--profile", default="MicaRun-Notary", help="notarytool Keychain profile")
    parser.add_argument("--job", help="Local job directory name printed by sign")
    args = parser.parse_args()
    # Keep job directories private (mkdtemp), while the app itself must be readable by all users.
    os.umask(0o022)
    WORK.mkdir(parents=True, exist_ok=True)
    sparkle.prepare()
    check_key(INFO)
    for tool in ("notarytool", "stapler"):
        run("xcrun", "--find", tool, capture=True)
    if args.action in {"doctor", "sign", "verify"}:
        signer, team = identity(args.identity)
        if args.action == "doctor":
            service(args.profile, "history")
            print("Developer ID, notary profile and Sparkle public key verified.")
            return
        if args.action == "verify":
            verify_feed(DEST / NAME, INFO)
            with tempfile.TemporaryDirectory(dir=WORK) as tmp:
                test_image(DEST / NAME, Path(tmp), team, notarized=True)
            return
    require(not DEST.exists(), "Refusing to overwrite a previous notarized release")
    if args.action == "sign":
        prepare(signer, team)
    else:
        require(args.job and re.fullmatch("job-[A-Za-z0-9_-]+", args.job), "Expected --job from sign")
        job = WORK / args.job
        require(job.is_dir() and not job.is_symlink(), "Invalid submission directory")
        finish(job, args.profile, submit=args.action == "submit")


if __name__ == "__main__":
    main()
