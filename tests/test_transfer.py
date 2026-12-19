import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_core import MODELS
from micarun.transfer import ranges, request


class Response:
    def __init__(self, code=b"206", exit_code=0):
        self.stdout=io.BytesIO(code)
        self.returncode=exit_code

    def poll(self):
        return self.returncode

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.stdout.close()


class Transfers(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work=Path(temp.name)
        self.dest=self.work/"test"
        self.abort=threading.Event()
        self.cancel=threading.Event()
        self.url="https://example.com/weights"
        self.data=b"abcdefghi"

    def test_short_read_resumes_at_first_missing_byte(self):
        requested=[]
        def response(cmd,**options):
            value=lambda name:cmd[cmd.index(name)+1]
            start,end=map(int,value("--range").split("-"))
            requested.append((start,end))
            with Path(value("--dump-header")).open("wb") as h:
                h.write(b"HTTP/2 302\r\nContent-Range: bytes 0-9/10\r\n\r\n")
                h.write(f"HTTP/2 206 \r\ncontent-range: bytes {start}-{end}/9\r\n\r\n".encode())
            cut=2 if start==0 else end+1
            Path(value("--output")).write_bytes(self.data[start:cut])
            return Response(exit_code=28 if start==0 else 0)
        progress=[]
        with patch("micarun.transfer.subprocess.Popen",side_effect=response):
            self.assertTrue(ranges(self.url,self.dest,9,self.cancel,progress.append,chunk=4,lanes=1))
        self.assertEqual(requested,[(0,3),(2,3),(4,7),(8,8)])
        self.assertEqual(self.dest.read_bytes(),self.data)
        self.assertEqual(progress[-1],len(self.data))
        self.assertEqual(list(self.work.iterdir()),[self.dest])

    def test_incorrect_range_and_redirect_header_discarded(self):
        file=self.work/"chunk"
        header=self.work/"header"
        file.write_bytes(b"abc")
        for fields in ("","Content-Range: bytes 0-2/9","Content-Range: bytes 3-5/8",
                       "Content-Range: bytes 3-5/9\r\nContent-Range: bytes 3-5/9"):
            header.write_bytes(("HTTP/2 302 \r\nContent-Range: bytes 3-5/9\r\n\r\n"
                                "HTTP/2 206 \r\n"+fields+"\r\n\r\n").encode())
            with patch("micarun.transfer.subprocess.Popen",return_value=Response()):
                self.assertEqual(request(self.url,file,header,3,6,9,self.cancel,self.abort),0)

    def test_full_response_requests_fallback_and_cancel_stops_work(self):
        with patch("micarun.transfer.subprocess.Popen",return_value=Response(b"200")):
            self.assertFalse(ranges(self.url,self.dest,9,self.cancel,self.fail))
        self.cancel.set()
        with patch("micarun.transfer.subprocess.Popen",side_effect=AssertionError):
            self.assertFalse(ranges(self.url,self.dest,9,self.cancel,self.fail))
        self.assertEqual(list(self.work.iterdir()),[self.dest])
