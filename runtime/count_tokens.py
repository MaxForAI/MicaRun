"""Keep all tokenizer and template dependencies out of the long-running controller."""
import json
import os
from pathlib import Path
import sys

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  TOKENIZERS_PARALLELISM="false", TRANSFORMERS_VERBOSITY="error")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from micarun.chat_format import ChatFormat, load_chat_tokenizer

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    messages = json.loads(sys.stdin.buffer.read(512 * 1024))
    tok = load_chat_tokenizer(folder, json.loads((folder/"config.json").read_bytes()))
    print(len(ChatFormat(tok, messages).prompt))
