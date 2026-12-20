"""Chat protocol differences discovered from the active tokenizer and template."""

import json

FINAL = "<|channel|>final<|message|>"


def local_tokenizer_options(folder):
    """Never execute a repository tokenizer or resolve files from the network."""
    options = {"local_files_only": True, "trust_remote_code": False}
    config = json.loads((folder/"config.json").read_bytes())
    if config.get("auto_map") and (folder/"tokenizer.json").is_file():
        tok = json.loads((folder/"tokenizer_config.json").read_bytes())
        if tok.get("tokenizer_class") in ("PreTrainedTokenizerFast", "TokenizersBackend") and not tok.get("auto_map"):
            # A complete native tokenizer has its own vocabulary and template.
            # Avoid instantiating an unrelated custom RoPE config for tokenization.
            from transformers.configuration_utils import PreTrainedConfig
            options["config"] = PreTrainedConfig()
    return options


def load_chat_tokenizer(folder, model):
    if (folder/"tiktoken.model").is_file() and not (folder/"tokenizer.json").exists():
        from .rank_tokenizer import load_rank_tokenizer
        return load_rank_tokenizer(folder, model)
    from mlx_lm.utils import load_tokenizer
    return load_tokenizer(folder, local_tokenizer_options(folder), eos_token_ids=model.get("eos_token_id"))


def encode_turn(tokenizer, messages, **options):
    def apply(turns):
        return list(tokenizer.apply_chat_template(
            turns, add_generation_prompt=True, tokenize=True, enable_thinking=False, **options))

    try:
        return apply(messages)
    except Exception as error:
        # Some instruct templates allow exactly alternating user and assistant
        # messages. Retry just a rejected initial system preamble. Never drop it,
        # mutate the saved turns, or turn an unrelated tokenizer error into text.
        from jinja2.exceptions import TemplateError
        if not isinstance(error, TemplateError):
            raise
        start = 0
        while start < len(messages) and messages[start]["role"] == "system":
            start += 1
        if not start or start == len(messages) or messages[start]["role"] != "user":
            raise
        first = "\n\n".join(m["content"] for m in messages[:start + 1])
        return apply([{"role": "user", "content": first}, *messages[start + 1:]])


class ChatFormat:
    """Keep the full token stream for resumption, emit only the response body."""

    def __init__(self, tokenizer, messages):
        template = getattr(tokenizer, "chat_template", None) or ""
        self.stop = set(tokenizer.eos_token_ids)
        self.header = ()
        self.position = 0
        self.visible = True
        if isinstance(template, str) and "<end_of_turn>" in template:
            # Some checkpoints specify only <eos> in generation_config.
            token = tokenizer.convert_tokens_to_ids("<end_of_turn>")
            if type(token) is int and tokenizer.convert_ids_to_tokens(token) == "<end_of_turn>":
                self.stop.add(token)

        options = {}
        if isinstance(template, str) and FINAL in template:
            # Harmony uses <|end|> between channels. It isn't an end of generation.
            self.header = tuple(tokenizer.encode(FINAL, add_special_tokens=False))
            if len(self.header) < 3 or tokenizer.decode(list(self.header)) != FINAL:
                raise ValueError("Invalid final channel marker")
            self.visible = False
            options["reasoning_effort"] = "low"
        self.prompt = encode_turn(tokenizer, messages, **options)

    def include(self, token):
        if self.visible:
            return True
        if token == self.header[self.position]:
            self.position += 1
            if self.position == len(self.header):
                self.visible = True
        else:
            self.position = int(token == self.header[0])
        return False
