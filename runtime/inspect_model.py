"""Resolve an imported architecture using only the packaged MLX-LM registry."""
import json
import os
from pathlib import Path
import sys

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
                  TRANSFORMERS_VERBOSITY="error", HF_HUB_DISABLE_PROGRESS_BARS="1")


def main(folder):
    from mlx_lm.utils import _get_classes, load_tokenizer

    cfg=json.loads((folder/"config.json").read_bytes())
    # No model instantiation, remote loader or repository-supplied module.
    _, args=_get_classes(cfg)
    args.from_dict(cfg)
    tok=load_tokenizer(folder,{"local_files_only":True,"trust_remote_code":False})
    ids=tok.apply_chat_template([{"role":"user","content":"Hi"}],tokenize=True,
                                add_generation_prompt=True,enable_thinking=False)
    if not ids or len(ids)>4096 or any(type(t) is not int or t<0 for t in ids):
        raise ValueError("Cannot format a local chat turn")


if __name__=="__main__":
    main(Path(sys.argv[1]))
