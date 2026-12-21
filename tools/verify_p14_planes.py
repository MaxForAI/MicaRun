"""Exercise real P14 refinements a layer at a time without loading the full model.

Run in the kit Python. Open counts and logical tensor bytes are not physical disk IO.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import mlx.core as mx
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"runtime"))
from micarun.catalog import valid
from micarun.experts import Planes, protected_order
from micarun.p14 import descriptor


def run(folder):
    if not valid(descriptor(), folder):
        raise RuntimeError("The input is not the expected signed-off P14 bank")
    order = np.array(json.loads((folder/"order.json").read_text()))
    assert order.shape == (40,256)
    ranks = order.argsort(axis=1)
    floors = set(protected_order(40)[:20])
    mx.set_cache_limit(16*1024**2)
    mx.reset_peak_memory()
    report = dict(layers=[], openedShards=0, previousOpenedShards=0, restoredPlaneBytes=0,
                  freedPlaneBytes=0, checkedTensors=0)
    for index in range(40):
        bank = Planes(folder,index,ranks[index],2)
        target = 0 if index in floors else 1
        assert bank.resize(2) == (0,0,0)
        original = [a for group in (bank.gu,bank.down) for a in group[1:3]]
        opened,loaded,freed = bank.resize(target)
        assert opened == loaded == 0
        assert all(group[2] is None and (group[1] is None) == (target == 0)
                   for group in (bank.gu,bank.down))
        start = time.monotonic()
        opened,restored,dropped = bank.resize(2)
        elapsed = round((time.monotonic()-start)*1000,2)
        assert opened == (2 if target == 1 else 5) and restored == freed and dropped == 0
        new = [a for group in (bank.gu,bank.down) for a in group[1:3]]
        assert all(a.dtype == b.dtype and a.shape == b.shape and mx.array_equal(a,b).item()
                   for a,b in zip(original,new))
        report["layers"].append(dict(layer=index,depth=target,opened=opened,restored=restored,
                                      restoreMs=elapsed))
        report["openedShards"] += opened
        report["previousOpenedShards"] += 5
        report["restoredPlaneBytes"] += restored
        report["freedPlaneBytes"] += freed
        report["checkedTensors"] += 2*(2-target)
        del bank,original,new
        mx.clear_cache()
        if index%10 == 9:
            print("PASS",index+1,"layers",flush=True)
    assert report["openedShards"] == 140 and report["restoredPlaneBytes"] == 1320*1024**2
    return dict(report, exact=True, peakMLXBytes=mx.get_peak_memory(), fullInference=False)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--weights",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    args = p.parse_args()
    result = run(args.weights.resolve())
    args.output.write_text(json.dumps(result,indent=2)+"\n")
    print("PASS", {k:v for k,v in result.items() if k!="layers"})
