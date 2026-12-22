"""Build a local ZIP per developer kit. No upload, account access or Developer ID signing."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "MANIFEST.sha256"
MAGIC = {bytes.fromhex(v) for v in ("cffaedfe", "cefaedfe", "feedface", "feedfacf",
                                    "cafebabe", "cafebabf", "bebafeca", "bfbafeca")}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def files(folder):
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder).as_posix()
        if (path.is_symlink() or any(c in relative for c in ("\r","\n","\\"))
                or not (path.is_file() or path.is_dir())):
            raise ValueError("Unexpected package entry")
        if path.is_file():
            yield path


def manifest(folder):
    return "".join(f"{sha256(f)}  {f.relative_to(folder).as_posix()}\n"
                   for f in files(folder) if f != folder/MANIFEST)


def check_signatures(folder):
    count = 0
    for path in files(folder):
        with path.open("rb") as stream:
            native = stream.read(4) in MAGIC
        if native:
            subprocess.run(["/usr/bin/codesign","--verify","--strict",path],check=True)
            count += 1
    if not count:
        raise ValueError("Missing executables")
    return count


def verify(folder):
    if (folder/MANIFEST).read_text() != manifest(folder):
        raise ValueError("Developer kit contents differ from the manifest")
    return check_signatures(folder)


def offline_reply(cli, root):
    """Only the test client and its children are offline. Deny outbound IP and verify it."""
    from offline_test import PROFILE
    offline = ["/usr/bin/sandbox-exec", "-p", PROFILE]
    probe = ("import sys;sys.path.insert(0,sys.argv[1]);"
             "from offline_test import verify_denial;verify_denial()")
    subprocess.run([*offline,sys.executable,"-I","-B","-c",probe,str(ROOT/"tools")],
                   cwd=root,check=True,timeout=15)
    env = {"HOME":str(root), "PATH":"/usr/bin:/bin", "LANG":"en_US.UTF-8", "TMPDIR":str(root)}
    return subprocess.check_output([*offline,cli,"--data",root/"offline","ask","请用一句中文打招呼。"],
                                   cwd=root,text=True,env=env,timeout=150).strip()


def archive(kit, output):
    kit = kit.resolve()
    version = (kit/"version.txt").read_text().strip()
    if not version.replace(".","").isdigit():
        raise ValueError("Unexpected kit version")
    count = verify(kit)
    out = output/f"{kit.name}-{version}-arm64.zip"
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="Archive 核验 ",dir=output) as directory:
        root = Path(directory)
        pending = root/out.name
        with zipfile.ZipFile(pending,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for f in files(kit):
                z.write(f,f.relative_to(kit.parent))
        # Test the same macOS extractor a downstream user can use.
        unpacked = root/"Unpacked 开发包"
        subprocess.run(["/usr/bin/ditto","-x","-k",pending,unpacked],check=True)
        dest = unpacked/kit.name
        if (kit/MANIFEST).read_bytes() != (dest/MANIFEST).read_bytes() or verify(dest) != count:
            raise ValueError("Package changed during extraction")
        cli = dest/"micactl"
        if subprocess.check_output([cli,"version"],cwd=root,text=True).strip()!=version:
            raise ValueError("Unexpected CLI version")
        result = offline_reply(cli, root)
        if not result:
            raise ValueError("Empty offline reply")
        pending.rename(out)
        digest = sha256(out)
        with out.with_suffix(".zip.sha256").open("x") as checksum:
            checksum.write(f"{digest}  {out.name}\n")
        print(out.name, out.stat().st_size, digest, count, "native signatures checked, offline reply OK",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("kits",type=Path,nargs="+")
    opts=p.parse_args()
    for kit in opts.kits:
        archive(kit,opts.output.resolve())
