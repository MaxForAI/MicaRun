"""Measure the shipped CLI on deterministic loopback results. No models, real keys or user data."""
import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import threading
import wave

BLOCK = bytes(range(256))*256
JOB = "job_"+"0"*32
MIB = 1024**2


def header(size):
    buf=io.BytesIO()
    with wave.open(buf,"wb") as wav:
        wav.setparams((1,2,24000,size//2,"NONE","not compressed"))
        wav.writeframesraw(b"")
        return buf.getvalue()


def expected(size):
    checksum=sha256(header(size))
    for _ in range(size//len(BLOCK)):
        checksum.update(BLOCK)
    return checksum.hexdigest()


class Fixture(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        host=self.server
        if (self.path != "/v1/jobs/"+JOB+"/result" or
                self.headers.get("Authorization")!="Bearer "+host.token or
                self.headers.get("X-MicaRun-Job-Key")!=host.secret):
            self.send_error(403)
            return
        mode,size=host.mode,host.size
        raw=header(size)
        if mode=="conflict":
            host.output.write_bytes(b"another export")
        if mode=="error":
            raw=b'{"error":{"message":"not ready"}}'
        if mode=="json":
            raw=b'{"ok":true}'
        is_json=mode in ("json","error")
        self.send_response(409 if mode=="error" else 200)
        self.send_header("Content-Type","application/json" if is_json else "audio/wav")
        self.send_header("Content-Length",str(len(raw)+(0 if is_json else size)))
        self.end_headers()
        try:
            self.wfile.write(raw)
            if not is_json:
                for _ in range(1 if mode=="partial" else size//len(BLOCK)):
                    self.wfile.write(BLOCK)
        except (BrokenPipeError,ConnectionResetError):
            pass


def verify(cli,folder,server,large=64):
    service,key=folder/"endpoint",folder/"client"
    server.token="mica-"+secrets.token_urlsafe(32)
    server.secret=secrets.token_hex(32)
    service.write_text(json.dumps(dict(port=server.server_port,key=server.token)))
    key.write_text(server.secret)
    service.chmod(0o600)
    key.chmod(0o600)
    target=server.output=folder/"导出 Audio.wav"
    cmd=[cli,"--connect",service,"--job-key",key,"job","result",JOB]
    def invoke(mode="success",mib=1,*,output=True,ok=True):
        server.mode,server.size=mode,mib*MIB
        p=subprocess.run(["/usr/bin/time","-l",*cmd,*(["--output",target] if output else [])],
                         capture_output=True,timeout=90)
        assert (p.returncode==0)==ok,(mode,p.returncode,p.stderr[:300])
        assert all(s.encode() not in p.stdout+p.stderr for s in (server.secret,server.token))
        rss=re.search(rb"(\d+)\s+maximum resident set size",p.stderr)
        assert rss,p.stderr[:300]
        return p.stdout, int(rss[1])
    summary=[]
    for size in (1,large):
        out,peak=invoke(mib=size)
        assert out==b"OK\n" and target.stat().st_mode&0o777==0o600
        digest=sha256()
        with target.open("rb") as stream:
            while chunk:=stream.read(len(BLOCK)):
                digest.update(chunk)
        assert digest.hexdigest()==expected(server.size)
        summary.append(dict(bytes=target.stat().st_size,maxRssBytes=peak,sha256=digest.hexdigest()))
        target.unlink()
    assert invoke("json",output=False)[0]==b'{"ok":true}\n'
    invoke("success",output=False,ok=False)
    for mode in ("partial","error"):
        invoke(mode,ok=False)
        assert not target.exists()
    invoke("conflict",ok=False)
    invoke(ok=False)
    assert target.read_bytes()==b"another export"
    assert set(folder.iterdir())=={service,key,target}
    return summary


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--cli",type=Path,default=Path("dist/MicaRunKit/micactl"))
    p.add_argument("--output",type=Path)
    p.add_argument("--baseline",action="store_true")
    p.add_argument("--large",type=int,choices=(64,256),default=64)
    args=p.parse_args()
    with tempfile.TemporaryDirectory() as root, ThreadingHTTPServer(("127.0.0.1",0),Fixture) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            rows=verify(args.cli.resolve(),Path(root),server,args.large)
        finally:
            server.shutdown()
            thread.join()
    report=json.dumps(rows,indent=2)
    print(report)
    if args.output:
        args.output.write_text(report+"\n")
    if not args.baseline:
        # Allow the transport's queued chunks, but not a whole 64 MiB result.
        assert rows[1]["maxRssBytes"]-rows[0]["maxRssBytes"]<32*MIB,"export buffered its result"


if __name__=="__main__":
    main()
