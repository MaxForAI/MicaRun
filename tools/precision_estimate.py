"""Verify a catalog storage estimate using only safetensors headers and config."""
import argparse
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE/"runtime"))
from micarun.catalog import read_catalog, valid
from micarun.precision import auxiliary, targets, TEXT
from micarun.repack import layout, metadata, rewrite


def estimate(model, folder):
    if model["id"] not in TEXT or not valid(model,folder,full=False):
        raise ValueError("Expected a pinned text model with all required files")
    files = sorted(folder.glob("model*.safetensors"))
    aux = sum(f["bytes"] for f in auxiliary(model))
    sizes = {}
    for bits in targets(model):
        table, _, _, _, header, size = layout(files, model["bits"], bits)
        config = rewrite(json.loads((folder/"config.json").read_text()), model["bits"], bits)
        extra = sum(map(len, metadata(config,table,size).values()))
        sizes[str(bits)] = size+len(header)+aux+extra
    return sizes


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    row = read_catalog(BASE/"resources/catalog.json")[args.folder.name]
    result = estimate(row,args.folder)
    print(json.dumps(result,indent=2))
    if row.get("precisionBytes") != result:
        raise SystemExit("Update precisionBytes for this revision and recipe")
