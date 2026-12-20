"""Local byte-rank tokenization for the 163584 + 256 Moonshot vocabulary.

The rank file does not describe its splitting rules. Only use the known
vocabulary fingerprint and the matching tokenizer layout, never a model ID,
an arbitrary remote Python class, or a guessed split rule.
"""
from base64 import b64decode
import hashlib
import json

VOCAB_SHA256 = "b6c497a7469b33ced9c38afb1ad6e47f03f5e5dc05f15930799210ec050c5103"
BASE = 163584
SIZE = BASE + 256


def split_pattern():
    # Keep Han runs separate. Attach a possible prefix and English contractions
    # to alphabetic runs, and split numeric runs in groups of at most three.
    upper = r"[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}&&[^\p{Han}]]"
    lower = r"[\p{Ll}\p{Lm}\p{Lo}\p{M}&&[^\p{Han}]]"
    lead = r"[^\r\n\p{L}\p{N}]?"
    suffix = r"(?i:'s|'t|'re|'ve|'m|'ll|'d)?"
    return "|".join((r"[\p{Han}]+", f"{lead}{upper}*{lower}+{suffix}",
                     f"{lead}{upper}+{lower}*{suffix}", r"\p{N}{1,3}",
                     r" ?[^\s\p{L}\p{N}]+[\r\n]*", r"\s*[\r\n]+", r"\s+(?!\S)", r"\s+"))


def special_table(config):
    given = {int(k):v["content"] for k, v in config["added_tokens_decoder"].items()}
    if config.get("tokenizer_class") != "TikTokenTokenizer" or not given or not all(
            BASE <= i < SIZE and isinstance(s, str) and s for i, s in given.items()):
        raise ValueError("Invalid rank tokenizer layout")
    tokens = [given.get(i, f"<|reserved_token_{i}|>") for i in range(BASE, SIZE)]
    if len(set(tokens)) != len(tokens) or not all(
            config.get(k) in tokens for k in ("bos_token", "eos_token", "unk_token", "pad_token")):
        raise ValueError("Invalid special tokens")
    return tokens


def load_rank_tokenizer(folder, model):
    path = folder/"tiktoken.model"
    if path.is_symlink() or path.stat().st_size != 2795286 or model.get("vocab_size") != SIZE:
        raise ValueError("Unsupported rank vocabulary")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != VOCAB_SHA256:
        raise ValueError("Unknown rank vocabulary")
    config = json.loads((folder/"tokenizer_config.json").read_bytes())
    specials = special_table(config)
    external = folder/"chat_template.jinja"
    template = external.read_text(encoding="utf-8") if external.is_file() else config.get("chat_template")
    if not isinstance(template, str) or not template:
        raise ValueError("Missing chat template")

    from transformers import PreTrainedTokenizerFast
    from transformers.convert_slow_tokenizer import TikTokenConverter
    from mlx_lm.tokenizer_utils import TokenizerWrapper

    class LocalRanks(TikTokenConverter):
        @staticmethod
        def load_tiktoken_bpe(_):
            # Use the exact checked bytes. No downloader or external tiktoken dependency.
            return {b64decode(encoded, validate=True):int(rank)
                    for encoded, rank in (line.split() for line in data.splitlines())}

    backend = LocalRanks(pattern=split_pattern(), extra_special_tokens=specials).converted()
    tokens = {k:config[k] for k in ("bos_token", "eos_token", "unk_token", "pad_token")}
    tokenizer = PreTrainedTokenizerFast(tokenizer_object=backend, chat_template=template,
                                        clean_up_tokenization_spaces=False, **tokens)
    if len(tokenizer) != SIZE or tokenizer.convert_tokens_to_ids(specials) != list(range(BASE, SIZE)):
        raise ValueError("Special token IDs changed")
    stops = model["eos_token_id"]
    return TokenizerWrapper(tokenizer, eos_token_ids=[stops] if isinstance(stops, int) else stops)
