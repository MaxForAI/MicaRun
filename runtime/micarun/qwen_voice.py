"""Pinned Qwen3-TTS CustomVoice loader, decoder only and offline."""
import json
import re
from pathlib import Path

import mlx.core as mx
from mlx_audio.tts.models.qwen3_tts import Model, ModelConfig
from mlx_audio.tts.models.qwen3_tts.config import Qwen3TTSTokenizerConfig, filter_dict_for_dataclass
from mlx_audio.tts.models.qwen3_tts.speech_tokenizer import Qwen3TTSSpeechTokenizer
from mlx_audio.utils import apply_quantization
from transformers.models.qwen2.tokenization_qwen2 import Qwen2Tokenizer


def load_model(folder: Path):
    config = json.loads((folder/"config.json").read_text())
    if config["tts_model_type"]!="custom_voice" or config["tts_model_size"]!="0b6":
        raise ValueError("Wrong speech model")
    model = Model(ModelConfig.from_dict(config))
    weights = model.sanitize(mx.load(str(folder/"model.safetensors")))
    apply_quantization(model,config,weights,getattr(model,"model_quant_predicate",None))
    model.load_weights(list(weights.items()),strict=True)
    del weights
    mx.eval(model.parameters())
    model.eval()
    model.tokenizer = Qwen2Tokenizer.from_pretrained(str(folder),local_files_only=True)
    for name in ("im_start","im_end"):
        if model.tokenizer.encode("<|"+name+"|>") != [config[name+"_token_id"]]:
            raise ValueError("Invalid speech tokenizer")
    # Text-to-speech has no reference input. Never instantiate the reference
    # encoder, and load only decoder parameters from this exact codec file.
    data = json.loads((folder/"speech_tokenizer-config.json").read_text())
    data["encoder_config"] = None
    codec = Qwen3TTSSpeechTokenizer(Qwen3TTSTokenizerConfig(
        **filter_dict_for_dataclass(Qwen3TTSTokenizerConfig,data)))
    weights = mx.load(str(folder/"speech_tokenizer-model.safetensors"))
    decoder = codec.sanitize({k:v for k,v in weights.items() if k.startswith("decoder.")})
    del weights
    codec.load_weights(list(decoder.items()),strict=True)
    del decoder
    mx.eval(codec.parameters())
    codec.eval()
    model.load_speech_tokenizer(codec)
    model.load_generate_config(json.loads((folder/"generation_config.json").read_text()))
    mx.clear_cache()
    return model


def generate(model, text, voice, limit):
    # For short Hangul and Kana prompts, explicit language conditioning avoids
    # extending the utterance with an unrelated second phrase in auto mode.
    language = ("korean" if re.search(r"[\uac00-\ud7af]", text) else
                "japanese" if re.search(r"[\u3040-\u30ff]", text) else "auto")
    for result in model.generate_custom_voice(text=text,speaker=voice,language=language,
                                              max_tokens=limit,stream=True,streaming_interval=.48):
        if result.sample_rate != 24000:
            raise ValueError("Unexpected rate")
        if result.audio.size:
            yield result.audio
