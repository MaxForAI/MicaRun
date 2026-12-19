"""Bounded HTTPS transfers. Catalog verification is mandatory after reassembly."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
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


def ranges(url, dst, size, cancelled, progress, *, chunk=CHUNK, lanes=6):
    """Retry individual short reads without restarting other shards."""
    abort = threading.Event()
    done = 0
    with tempfile.TemporaryDirectory(prefix=".parts-", dir=dst.parent) as temp:
        with dst.open("wb",buffering=0) as output:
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
                jobs = [pool.submit(part,i) for i in range(0,size,chunk)]
                try:
                    for future in as_completed(jobs):
                        done += future.result()
                        if abort.is_set() or cancelled.is_set():
                            return False
                        progress(done)
                finally:
                    abort.set()
                    for future in jobs:
                        future.cancel()
    return done == size
