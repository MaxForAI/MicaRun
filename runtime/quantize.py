"""A disposable child. Only the controller can publish the resulting directory."""
import json
import os
from pathlib import Path
import sys
import threading
import time
import traceback

sys.path.insert(0,str(Path(__file__).resolve().parent))
from micarun.repack import convert


def watch(parent):
    while os.getppid() == parent:
        time.sleep(.4)
    os._exit(0)


def main():
    parent, src, dst, original, bits = sys.argv[1:]
    threading.Thread(target=watch,args=(int(parent),),daemon=True).start()
    last=-1
    def tick(done,total):
        nonlocal last
        pct = done*100//total
        if pct>last:
            last=pct
            print(json.dumps(dict(event="progress",percent=pct)),flush=True)
    record=convert(Path(src),Path(dst),int(original),int(bits),tick)
    print(json.dumps(dict(event="packed",**record)),flush=True)


if __name__=="__main__":
    try:
        main()
    except Exception:
        if os.getenv("MICA_DIAGNOSTICS")=="1":
            traceback.print_exc()
        sys.exit(1)
