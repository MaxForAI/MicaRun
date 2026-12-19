"""Offline, text-only loaders for the two pinned neural speech packs.

Imported in the MLX child only. Keep the catalog check and the strict model
shape checks separate. No reference recording is accepted by this process.
"""
import json

from .routing import FISH, VOX
from .voice_decode import VoxDecoder, prepare_fish_decoder


class VoxTokenizer:
    """The two operations used by the bundled VoxCPM2 Chinese token splitter."""
    def __init__(self, path):
        from tokenizers import Tokenizer, pre_tokenizers
        self.path = path
        self.extended = None
        self.backend = Tokenizer.from_file(str(path/"tokenizer.json"))
        # Match the pinned Llama tokenizer's legacy spaces, even adjacent to
        # special tokens. The serialized JSON alone inserts an extra prefix.
        self.backend.normalizer = None
        self.backend.pre_tokenizer = pre_tokenizers.Metaspace(
            replacement="▁", prepend_scheme="always", split=False)
        self.unknown = self.backend.token_to_id("<unk>")

    def tokenize(self, text):
        if "<" in text and self.extended is None:
            # Special IDs are remapped by tokenizer_config.json. Defer the
            # larger loader to input that can actually use those tokens.
            from transformers import AutoTokenizer
            self.extended = AutoTokenizer.from_pretrained(str(self.path),local_files_only=True)
        if self.extended is not None:
            return self.extended.tokenize(text)
        return self.backend.encode(text, add_special_tokens=False).tokens

    def convert_tokens_to_ids(self, tokens):
        if self.extended is not None:
            return self.extended.convert_tokens_to_ids(tokens)
        ids = (self.backend.token_to_id(t) for t in tokens)
        return [self.unknown if i is None else i for i in ids]


def codec_parameters(codec, weights):
    from mlx.utils import tree_flatten
    skip = ("encoder.", "quantizer.pre_module.", "quantizer.downsample.")
    params = {k:v for k,v in codec.sanitize(weights).items() if not k.startswith(skip)}
    # Causal weight-norm layers expose their own weight_v/bias twice. The
    # checkpoint stores each just once. Restore those exact aliases so strict
    # loading still checks every tensor before fold_weight_norm runs.
    slots = dict(tree_flatten(codec.parameters()))
    for key in slots.keys() - params.keys():
        for tail, source in ((".conv.conv.weight", ".weight_v"), (".conv.conv.bias", ".bias")):
            if key.endswith(tail):
                alias = key[:-len(tail)] + source
                if alias in params and slots[key] is slots.get(alias):
                    params[key] = params[alias]
    return params


def fish_codec(path, config):
    import mlx.core as mx
    from mlx_audio.codec.models.fish_s1_dac.fish_s1_dac import build_ae
    codec = build_ae(**config)
    # The published DAC also contains a reference encoder and downsampler.
    # Trim *before* evaluating tensors or folding weight norms.
    prepare_fish_decoder(codec)
    weights = codec_parameters(codec, mx.load(str(path/"codec.safetensors")))
    codec.load_weights(list(weights.items()), strict=True)
    del weights
    mx.eval(codec.parameters())
    codec.fold_weight_norm()
    return codec


def prepare_loader(name):
    """Overlap Python imports with parent-side digest checks. No model I/O yet."""
    import mlx.core as mx
    from mlx_audio.utils import apply_quantization
    if name == VOX:
        from mlx_audio.tts.models.voxcpm2 import Model, ModelConfig
    elif name == FISH:
        from mlx_audio.tts.models.fish_qwen3_omni import Model, ModelConfig
        from mlx_audio.tts.models.fish_qwen3_omni.tokenizer import FishTokenizer, IM_END_TOKEN
    else:
        raise ValueError("Unsupported voice model")

    def load(path):
        config = json.loads((path/"config.json").read_text())
        config["model_path"] = str(path)
        network = Model(ModelConfig.from_dict(config))
        # Both registry entries have exactly one language model file. Fish's
        # separate codec must not be read a second time by a directory glob.
        weights = network.sanitize(mx.load(str(path/"model.safetensors")))
        apply_quantization(network, config, weights, getattr(network,"model_quant_predicate",None))
        network.load_weights(list(weights.items()), strict=True)
        del weights
        if name == VOX:
            del network.audio_vae.encoder
        mx.eval(network.parameters())
        network.eval()
        if name == VOX:
            network.tokenizer = VoxTokenizer(path)
            network.audio_vae = VoxDecoder(network.audio_vae)
        else:
            network.tokenizer = FishTokenizer(str(path))
            network.codec = fish_codec(path, config)
            size = max(network.tokenizer.vocab_size, network.config.text_config.vocab_size)
            bias = mx.full((1,size), -1e9, dtype=mx.float32)
            bias[:, network.config.semantic_start_token_id:network.config.semantic_end_token_id+1] = 0
            bias[:, network.tokenizer.get_token_id(IM_END_TOKEN)] = 0
            network.semantic_logit_bias = bias
            from .fish_decode import prepare_speech_model
            prepare_speech_model(network)
        mx.clear_cache()
        return network
    return load
