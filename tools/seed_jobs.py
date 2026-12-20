"""Seed one real interrupted chat job for the isolated native UI harness."""
from contextlib import closing
import argparse
from pathlib import Path
import tempfile

from handoff_bench import TEXTS
from jobs_smoke import Client
from smoke import Bridge


def prepare(engine, output):
    dest=output/"QA-data"
    dest.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=output,prefix="job-prep-") as tmp:
        home=Path(tmp)
        with closing(Bridge(engine/"python/bin/python3.13",engine,home)) as b:
            c=Client(b)
            key=c.submit(dict(kind="chat",request=dict(model="auto",temperature=0,max_tokens=512,
                         messages=[dict(role="user",content=TEXTS["en"][0])])))
            active=c.wait(key,goal=10)
            assert active["status"]=="running" and active["cursor_unit"]=="tokens"
        (home/"support"/"api-jobs").rename(dest/"api-jobs")
    print("Prepared one interrupted job")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    prepare(args.engine.resolve(),args.output.resolve())
