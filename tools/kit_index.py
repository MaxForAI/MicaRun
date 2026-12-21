"""Build a relocatable static Transformers index from the exact packaged wheel.

Run only against a newly staged private interpreter. No models, network, GPU
or user site directories are involved. Never mutate the shared build cache.
"""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import sys

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  TRANSFORMERS_VERBOSITY="error", TOKENIZERS_PARALLELISM="false")

ORIGINAL = """    import_structure = create_import_structure_from_path(module_path)
    spread_dict = spread_import_structure(import_structure)
"""
REPLACEMENT = '''    # MicaRun: the shipped models directory is immutable. This is the exact
    # precomputed import map, not a restriction on model or tokenizer families.
    _root = os.path.join(os.path.dirname(os.path.dirname(__file__)), "models")
    if os.fspath(module_path) in (_root, os.path.join(_root, "__init__.py")):
        with open(os.path.join(os.path.dirname(__file__), "_micarun_index.json"), "rb") as index:
            spread_dict = {frozenset(deps): {name: set(objects) for name, objects in rows.items()}
                           for deps, rows in json.load(index)}
    else:
        import_structure = create_import_structure_from_path(module_path)
        spread_dict = spread_import_structure(import_structure)
'''


def flatten(structure):
    return [[sorted(deps), {name:sorted(items) for name,items in rows.items()}]
            for deps,rows in sorted(structure.items(), key=lambda pair:sorted(pair[0]))]


def compile_imports(target):
    # Compile only modules needed for local startup. Checked hashes reject
    # stale files. Relative traceback paths keep developer paths out of the kit.
    import py_compile
    from transformers import AutoTokenizer, PreTrainedTokenizerFast
    from huggingface_hub import snapshot_download
    import jinja2
    lib = target.resolve() / "python/lib/python3.13"
    paths = {Path(f).resolve() for module in list(sys.modules.values())
             if (f := getattr(module, "__file__", None)) and f.endswith(".py")}
    paths.update((lib/"site-packages/mlx_lm"/p) for p in
                 ("__init__.py", "tokenizer_utils.py", "convert.py", "utils.py", "generate.py",
                  "sample_utils.py", "models/cache.py"))
    total = 0
    for path in sorted(paths):
        if not path.is_relative_to(lib) or path.stat().st_size < 2048:
            continue
        output = py_compile.compile(str(path), dfile=str(path.relative_to(lib)), doraise=True,
                                    invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
        total += Path(output).stat().st_size
    print("Relocatable import cache", total, "bytes")


def prepare(target, verify):
    from transformers.utils import import_utils
    util = Path(import_utils.__file__).resolve()
    if not util.is_relative_to(target.resolve()/"python/lib/python3.13/site-packages/transformers"):
        raise ValueError("Refusing to index an external interpreter")
    models = util.parents[1]/"models"
    index = util.parent/"_micarun_index.json"
    code = util.read_text()
    expected = import_utils.spread_import_structure(import_utils.create_import_structure_from_path(models))
    data = json.dumps(flatten(expected), separators=(",",":"), sort_keys=True).encode()
    if not verify:
        if code.count(ORIGINAL) != 1 or index.exists():
            raise ValueError("Transformers import logic changed. Recheck the package before staging.")
        index.write_bytes(data)
        util.write_text(code.replace(ORIGINAL, REPLACEMENT))
    else:
        if code.count(REPLACEMENT) != 1 or index.read_bytes() != data:
            raise ValueError("Invalid bundled Transformers index")
        # Transformers.__init__ adds its own non-model modules to its cached
        # dictionary after reading it. Compare fresh values from the function.
        import_utils.define_import_structure.cache_clear()
        if import_utils.define_import_structure(str(models/"__init__.py")) != expected:
            raise ValueError("Indexed model definitions differ from the original wheel")
        prefixed = {deps:{"models."+k:v for k,v in rows.items()} for deps,rows in expected.items()}
        if import_utils.define_import_structure(models, prefix="models") != prefixed:
            raise ValueError("Indexed package exports differ from the original wheel")
    print("Transformer index", importlib.metadata.version("transformers"), len(data), "bytes",
          "verified" if verify else "built")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("engine", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--compile-imports", action="store_true")
    args = parser.parse_args()
    prepare(args.engine, args.verify)
    if args.compile_imports:
        compile_imports(args.engine)
