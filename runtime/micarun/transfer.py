"""Bounded HTTPS range transfers. Final files always pass the catalog digest."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import os
import subprocess
import tempfile
import threading


def ranges(url, dst, size, cancelled, progress, *, chunk=32*1024**2, lanes=4):
    """Stage disjoint ranges in a private file. A non-206 response requests fallback."""
    abort = threading.Event()
    done = 0
    with tempfile.TemporaryDirectory(prefix=".parts-", dir=dst.parent) as temp:
        with dst.open("wb") as output:
            def part(start):
                end = min(start+chunk, size)
                file = Path(temp)/str(start)
                if abort.is_set() or cancelled.is_set():
                    return 0
                cmd = ["/usr/bin/curl", "--disable", "--silent", "--location", "--fail",
                       "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "15",
                       "--max-time", "480", "--speed-limit", "2048", "--speed-time", "45",
                       "--retry", "3", "--retry-all-errors", "--retry-max-time", "720",
                       "--range", f"{start}-{end-1}", "--max-filesize", str(end-start),
                       "--output", str(file), "--write-out", "%{http_code}", url]
                with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL) as p:
                    try:
                        while p.poll() is None:
                            if cancelled.wait(.2) or abort.is_set():
                                return 0
                        if p.returncode or p.stdout.read() != b"206" or file.stat().st_size != end-start:
                            abort.set()
                            return 0
                    finally:
                        if p.poll() is None:
                            p.kill()
                            p.wait()
                with file.open("rb") as src:
                    offset = start
                    while block := src.read(1024**2):
                        if os.pwrite(output.fileno(), block, offset) != len(block):
                            raise OSError("Short write")
                        offset += len(block)
                file.unlink()
                return offset-start

            with ThreadPoolExecutor(max_workers=lanes) as pool:
                jobs = [pool.submit(part, i) for i in range(0,size,chunk)]
                try:
                    for result in as_completed(jobs):
                        done += result.result()
                        if abort.is_set() or cancelled.is_set():
                            return False
                        progress(done)
                finally:
                    abort.set()
                    for job in jobs:
                        job.cancel()
    return done == size
