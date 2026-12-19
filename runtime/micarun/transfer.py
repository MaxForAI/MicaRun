"""Bounded HTTPS transfers. Catalog verification is mandatory after reassembly."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import hashlib
import stat
from pathlib import Path
import re
import subprocess
import tempfile
import threading


CHUNK = 4 * 1024**2


def request(url, file, headers, lo, end, total, cancelled, abort):
    """Only accept bytes whose final HTTP response describes this exact range."""
    cmd = ["/usr/bin/curl", "--disable", "--silent", "--location", "--fail",
           "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "15",
           "--max-time", "180", "--speed-limit", "1024", "--speed-time", "40",
           "--range", f"{lo}-{end-1}", "--max-filesize", str(max(65536, end-lo)),
           "--dump-header", str(headers), "--output", str(file), "--write-out", "%{http_code}", url]
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            while proc.poll() is None:
                if cancelled.wait(.15) or abort.is_set():
                    return 0
            code = proc.stdout.read()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    if code == b"200":
        return None  # Host does not serve ranges.
    if code != b"206" or not file.is_file() or not headers.is_file():
        return 0
    if headers.stat().st_size > 256 * 1024:
        return 0
    # curl records both the redirect response and final response. Ignore
    # headers on earlier hops. Never log potentially signed redirect URLs.
    last = re.split(rb"(?im)^HTTP/\S+\s+\d{3}[^\n]*\n", headers.read_bytes())[-1]
    offsets = re.findall(rb"(?im)^content-range:[ \t]*bytes (\d+)-(\d+)/(\d+)[ \t]*\r?$", last)
    received = file.stat().st_size
    if (len(offsets) != 1 or tuple(map(int,offsets[0])) != (lo,end-1,total)
            or not 0 < received <= end-lo):
        return 0
    # A mid-stream timeout may leave a valid contiguous prefix. The next
    # attempt continues at that byte. A final digest protects the whole file.
    return received


def _open_private(path, mode):
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(fd)
        raise ValueError("Unsafe partial file")
    return os.fdopen(fd, mode, buffering=0)


def _validated(output, ledger, size, chunk, cancelled):
    # The journal is a cache hint. Re-read each range and still verify the final
    # digest against the signed catalog before publishing the model.
    saved = set()
    if os.fstat(ledger.fileno()).st_size > (size // chunk + 1) * 192:
        ledger.truncate(0)
    ledger.seek(0)
    for line in ledger:
        if cancelled.is_set():
            break
        item = re.fullmatch(rb"(\d{1,16}) ([0-9a-f]{64})\n", line)
        if not item:
            continue
        start = int(item[1])
        if start >= size or start % chunk or start in saved:
            continue
        count = min(chunk, size-start)
        data = os.pread(output.fileno(), count, start)
        if len(data) == count and hashlib.sha256(data).hexdigest().encode() == item[2]:
            saved.add(start)
    return saved


def ranges(url, dst, size, cancelled, progress, *, chunk=CHUNK, lanes=6, journal=None):
    """Retry individual short reads without restarting other shards."""
    abort = threading.Event()
    done = 0
    with tempfile.TemporaryDirectory(prefix=".parts-", dir=dst.parent) as temp:
        with _open_private(dst,"r+b") as output, _open_private(journal or Path(temp)/"map","a+b") as ledger:
            if journal is None:
                output.truncate(0)
            saved = _validated(output, ledger, size, chunk, cancelled)
            done = sum(min(chunk, size-start) for start in saved)
            if done:
                progress(done)
            if cancelled.is_set():
                return False
            output.truncate(size)
            def part(start):
                end = min(start+chunk,size)
                lo = start
                file, headers = Path(temp)/str(start), Path(temp)/(str(start)+".headers")
                for retry in range(12):
                    if abort.is_set() or cancelled.is_set():
                        return 0
                    file.unlink(missing_ok=True)
                    headers.unlink(missing_ok=True)
                    received = request(url,file,headers,lo,end,size,cancelled,abort)
                    if received is None:
                        abort.set()
                        return 0
                    if not received:
                        # Keep a failed connection local to this chunk. Check
                        # cancellation promptly even during a longer backoff.
                        for _ in range(min(40,2*(retry+1))):
                            if abort.is_set() or cancelled.wait(.2):
                                return 0
                        continue
                    with file.open("rb") as src:
                        while block := src.read(1024**2):
                            if os.pwrite(output.fileno(),block,lo)!=len(block):
                                raise OSError("Short write")
                            lo += len(block)
                    file.unlink()
                    headers.unlink()
                    if lo == end:
                        return end-start
                raise RuntimeError("网络多次中断，未能取回完整分片。请检查网络后重试。")

            with ThreadPoolExecutor(max_workers=lanes) as pool:
                jobs = {pool.submit(part,i):i for i in range(0,size,chunk) if i not in saved}
                try:
                    for future in as_completed(jobs):
                        count = future.result()
                        if abort.is_set() or cancelled.is_set():
                            return False
                        start = jobs[future]
                        if journal is not None:
                            block = os.pread(output.fileno(), count, start)
                            ledger.write(f"{start} {hashlib.sha256(block).hexdigest()}\n".encode())
                        done += count
                        progress(done)
                finally:
                    abort.set()
                    for future in jobs:
                        future.cancel()
    return done == size
