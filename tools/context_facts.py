"""Build the offline model budget table from digest-verified, pinned small configs."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"runtime"))
from micarun.catalog import matches, read_catalog
from micarun.memory_plan import facts


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--fetch",action="store_true",help="Retrieve missing public config.json files only")
    parser.add_argument("--directory",type=Path,default=ROOT/".build/r19/configs")
    args=parser.parse_args()
    args.directory.mkdir(exist_ok=True,parents=True)
    def process(m):
        spec=next(s for s in m["files"] if s["name"]=="config.json")
        target=args.directory/(m["id"]+".json")
        if not matches(target,spec) and args.fetch:
            url=("https://huggingface.co/"+spec.get("repository",m["repository"])+"/resolve/"
                 +spec.get("revision",m["revision"])+"/"+spec.get("remote",spec["name"]))
            subprocess.run(["curl","-fsSL","--max-time","60","--retry","2","--max-filesize",
                            "4194304","-o",target,url],check=True)
        if not matches(target,spec):
            raise ValueError("Unverified config for "+m["id"])
        return spec.get("gitBlob") or spec["sha256"], facts(json.loads(target.read_bytes()),m["context"])
    rows=[r for r in read_catalog(ROOT/"resources/catalog.json").values() if r["kind"]=="chat"]
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        result=dict(pool.map(process,rows))
    dest=ROOT/"runtime/micarun/context_specs.json"
    dest.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    print(len(rows),"verified models,",len(result),"distinct configurations")


if __name__=="__main__":
    main()
