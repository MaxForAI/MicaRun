"""Produce an immutable Sparkle feed for one GitHub Release. Never publish it here."""
from email.utils import formatdate
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
from xml.etree import ElementTree as ET

import sparkle

ACCOUNT = "app.micarun.desktop.updates"
REPOSITORY = "https://github.com/MaxForAI/MicaRun"
NS = "http://www.andymatuschak.org/xml-namespaces/sparkle"
ET.register_namespace("sparkle", NS)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_name(info):
    version = info["CFBundleShortVersionString"]
    if not re.fullmatch(r"(?:0|[1-9]\d{0,7})(?:\.(?:0|[1-9]\d{0,7})){2}", version, re.ASCII):
        raise ValueError("Use a stable X.Y.Z version")
    if not re.fullmatch(r"[1-9][0-9]{0,8}", info["CFBundleVersion"]):
        raise ValueError("Use an increasing integer build number")
    return f"MicaRun-{version}-full-arm64.dmg"


def check_key(info):
    public = subprocess.check_output([sparkle.SDK / "bin/generate_keys", "--account", ACCOUNT, "-p"],
                                     text=True).strip()
    if not public or public != info["SUPublicEDKey"]:
        raise ValueError("The Sparkle Keychain public key must match the application")


def sign(*args, test_key=None):
    options = ["--account", ACCOUNT] if test_key is None else ["--ed-key-file", "-"]
    return subprocess.check_output([sparkle.SDK / "bin/sign_update", *options, *args],
                                   input=test_key).decode().strip()


def create(archive: Path, info: dict, *, repository=REPOSITORY, test_key=None):
    """Sign the final stapled image, then sign and verify the entire appcast."""
    if archive.name != archive_name(info) or not 0 < archive.stat().st_size <= 2**31:
        raise ValueError("Unexpected archive name or size")
    if repository == REPOSITORY:
        if test_key is not None or info["CFBundleIdentifier"] != "app.micarun.desktop":
            raise ValueError("Refusing test credentials for a release")
        check_key(info)
    elif test_key is None or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", repository):
        raise ValueError("Use an ephemeral key for loopback tests")
    version = info["CFBundleShortVersionString"]
    base = repository + "/releases"
    signature = sign("-p", archive, test_key=test_key)
    sign("--verify", archive, signature, test_key=test_key)
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "MicaRun"
    ET.SubElement(channel, "link").text = base
    ET.SubElement(channel, "description").text = "MicaRun for Apple silicon"
    ET.SubElement(channel, f"{{{NS}}}bundleIdentifier").text = info["CFBundleIdentifier"]
    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = f"MicaRun {version}"
    ET.SubElement(item, "pubDate").text = formatdate(usegmt=True)
    for name, source in [("version", "CFBundleVersion"), ("shortVersionString", "CFBundleShortVersionString"),
                         ("minimumSystemVersion", "LSMinimumSystemVersion")]:
        ET.SubElement(item, f"{{{NS}}}{name}").text = info[source]
    ET.SubElement(item, "enclosure", {
        "url": f"{base}/download/v{version}/{archive.name}", "length": str(archive.stat().st_size),
        "type": "application/octet-stream", f"{{{NS}}}edSignature": signature,
    })
    ET.indent(rss)
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        feed = Path(tmp) / "appcast.xml"
        ET.ElementTree(rss).write(feed, encoding="utf-8", xml_declaration=True)
        sign(feed, test_key=test_key)
        sign("--verify", feed, test_key=test_key)
        if ET.parse(feed).find("channel/item/enclosure").get(f"{{{NS}}}edSignature") != signature:
            raise ValueError("Invalid signed feed")
        os.replace(feed, archive.parent / feed.name)
    return archive.parent / "appcast.xml"


def verify_feed(archive: Path, info: dict):
    check_key(info)
    name = archive_name(info)
    expected = f"{sha256(archive)}  {name}\n"
    if archive.name != name or (archive.parent / (name + ".sha256")).read_text() != expected:
        raise ValueError("Checksum or archive name mismatch")
    feed = archive.parent / "appcast.xml"
    sign("--verify", feed)
    channel = ET.parse(feed).find("channel")
    if channel.findtext(f"{{{NS}}}bundleIdentifier") != info["CFBundleIdentifier"] or len(channel.findall("item")) != 1:
        raise ValueError("Unexpected feed identifier or item count")
    item = channel.find("item")
    version = info["CFBundleShortVersionString"]
    if (item.findtext(f"{{{NS}}}version") != info["CFBundleVersion"]
            or item.findtext(f"{{{NS}}}shortVersionString") != version
            or item.findtext(f"{{{NS}}}minimumSystemVersion") != info["LSMinimumSystemVersion"]):
        raise ValueError("Unexpected appcast version requirements")
    file = item.find("enclosure")
    if (file.get("url") != f"{REPOSITORY}/releases/download/v{version}/{name}"
            or file.get("length") != str(archive.stat().st_size)):
        raise ValueError("Unexpected appcast download URL or length")
    sign("--verify", archive, file.attrib[f"{{{NS}}}edSignature"])
