# Bundled components

- The embedded GGUF text worker statically links [llama.cpp and GGML](https://github.com/ggml-org/llama.cpp/tree/b73db588ec6e54fec6a08850c596d951e0731901). The upstream MIT notice is in `llama.cpp.txt`. The license for the bundled nlohmann JSON headers is in `llama-json.txt`. No GGUF model weights are included.
- The Apple Foundation Models worker calls the on-device framework provided by macOS when it is available. MicaRun does not redistribute Apple system model weights.

- [Sparkle 2.11.0](https://github.com/sparkle-project/Sparkle/releases/tag/2.11.0) provides the signed macOS update installer. Its license and third-party notices are in `Sparkle.txt` inside the application's ThirdParty folder.

MicaRun includes an isolated CPython interpreter and the dependencies pinned in requirements.lock. Python's license is in engine/python/lib/python3.13/LICENSE.txt. Package credits and original license files are under engine/python/lib/python3.13/site-packages/*.dist-info. The bundle also provides a generated package inventory.

- MicaRun includes [Gemma 3 270M IT](https://huggingface.co/google/gemma-3-270m-it) by Google, [4-bit DWQ MLX conversion](https://huggingface.co/mlx-community/gemma-3-270m-it-4bit-DWQ). See [Notice.txt](Notice.txt) and [Gemma Terms of Use](https://gemma.ai/resources/terms/). Its weights are separate from the Apache-licensed application code. The use restrictions in section 3.2 are binding on use and distribution of the model and its derivatives. Offline copies of the [terms](Gemma-Terms.html) and [use policy](Gemma-Prohibited-Use.html) ship with the notice.
- Optional [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) by the Qwen team, [MLX 4-bit conversion](https://huggingface.co/mlx-community/Qwen3-0.6B-4bit) by mlx-community. Apache License 2.0. See LICENSE. The model library references the revision recorded in catalog.json.
- Optional [Whisper Base](https://github.com/openai/whisper) by OpenAI, [GGML conversion](https://huggingface.co/ggerganov/whisper.cpp) by Georgi Gerganov. See whisper-model.txt.
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp/tree/4979e04f5dcaccb36057e059bbaed8a2f5288315), including ggml, see whisper-cpp.txt and accompanying third-party notices.
- [MLX Audio](https://github.com/Neywa-Labs/mlx-audio) 0.6.12 by Prince Canuma, MIT. See `mlx_audio-0.6.12.dist-info/licenses/LICENSE`. The local build retains the VoxCPM2, Qwen3-TTS and Fish Qwen3 Omni speech models, their required codec modules and the Fish DAC. Codec package initializers have been changed to skip unused dependencies.
- Kokoro runs with [ONNX Runtime](https://github.com/microsoft/onnxruntime) 1.24.2. See `onnxruntime/LICENSE` and `onnxruntime/ThirdPartyNotices.txt`. [FlatBuffers](https://github.com/google/flatbuffers) 25.12.19 is licensed under Apache-2.0. A copy is included in LICENSE.
- Our front end uses the transcription module and US English lexicons from [Misaki](https://github.com/hexgrad/misaki) 0.9.4. See `misaki-0.9.4.dist-info/licenses/LICENSE`, the [pinyin-to-ipa](https://github.com/stefantaubert/pinyin-to-ipa) attribution in pinyin-to-ipa.txt, [pypinyin](https://github.com/mozillazg/python-pinyin) 0.55.0 in `pypinyin-0.55.0.dist-info/licenses/LICENSE.txt`, and [ordered-set](https://pypi.org/project/ordered-set/4.1.0/) in ordered-set.txt.
- System voices and macOS frameworks are provided by macOS and are not redistributed in this bundle.

Two additional text weights are bundled in the multi-model offline build and available by optional download in the full edition. They are [Qwen3-0.6B-8bit](https://huggingface.co/mlx-community/Qwen3-0.6B-8bit) and [Qwen3-4B-Instruct-2507-4bit](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit), by the Qwen team and converted by mlx-community. Both model cards identify Apache-2.0. Exact hashes are in catalog.json.

The bundled wheels for [SentencePiece](https://github.com/google/sentencepiece/blob/master/LICENSE), [Hugging Face Tokenizers](https://github.com/huggingface/tokenizers/blob/main/LICENSE) and [Hugging Face Kernels](https://github.com/huggingface/kernels/blob/main/LICENSE) have no standalone license file. See the linked upstream notices and the copy of the Apache License 2.0 in LICENSE.

The embedded CPython build has been relocated. Its dynamic library identifier and the installation prefix in its sysconfig metadata are adjusted for the application bundle. MicaRun does not distribute the upstream development environment.

## Optional models and implementation credits

The 0.13 catalog links to optional text checkpoints and identifies the upstream project, file provider, license label and pinned revision separately. The additional 0.5B–72B weights are not included in the application or covered by MicaRun's source license. Check both the original model card and the conversion repository before use or redistribution.

Moonshot AI publishes the tokenizer format used by [Kimi Linear](https://huggingface.co/moonshotai/Kimi-Linear-48B-A3B-Instruct/blob/main/tokenization_kimi.py) and [Moonlight](https://huggingface.co/moonshotai/Moonlight-16B-A3B-Instruct/blob/main/tokenization_moonshot.py). MicaRun reads the verified rank table and special-token metadata locally using Transformers and Tokenizers. No remote tokenizer code is loaded. The reference tiktoken package is used only in development comparisons.

The catalog pins the revisions for [Qwen3 8B](https://huggingface.co/mlx-community/Qwen3-8B-4bit), [Qwen3.5 9B](https://huggingface.co/mlx-community/Qwen3.5-9B-8bit) and [Qwen3 14B](https://huggingface.co/mlx-community/Qwen3-14B-4bit), converted by mlx-community. The P14 loader works only with a matching local derivative of the [Qwen3.6 35B A3B](https://huggingface.co/Qwen/Qwen3.6-35B-A3B) model. These optional weights are outside the application.

The user may create local lower-precision copies of supported MLX text models and Whisper Base. MicaRun stores these copies separately from the original checkpoints. The Qwen3.5 9B conversion keeps only the language model. The original models' licenses continue to apply. The included whisper-quantize tool is built from the same pinned whisper.cpp tree as the transcription engine.

The catalog also includes [DeepSeek-R1-Distill-Qwen-1.5B](https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Qwen-1.5B) and [Phi-4-mini-instruct](https://huggingface.co/microsoft/Phi-4-mini-instruct). The model pages document provenance and applicable terms. These optional MLX checkpoints are user downloads.

Users may separately download [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) from the [ONNX conversion](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX), including the ten style vectors in the catalog, or [Qwen3-TTS 0.6B CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice) from the [4-bit conversion](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit). The model cards identify Apache-2.0. Consult each upstream model card and the [Kokoro voice notes](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md) for details. No optional voice weights or recordings are distributed with MicaRun.

Other optional speech packs include [VoxCPM2](https://github.com/OpenBMB/VoxCPM) ([MLX 4-bit conversion](https://huggingface.co/mlx-community/VoxCPM2-4bit), Apache-2.0) and [Fish S2 Pro](https://huggingface.co/fishaudio/s2-pro) ([MLX 8-bit conversion](https://huggingface.co/mlx-community/fish-audio-s2-pro-8bit)). The latter weights are covered by the [Fish Research License](https://huggingface.co/fishaudio/s2-pro/blob/main/LICENSE.md). Commercial use requires separate permission. MicaRun does not bundle either checkpoint.

Additional Tiny, Small and Large v3 Turbo Q5 models from the [whisper.cpp conversions](https://huggingface.co/ggerganov/whisper.cpp) use the same Whisper license as Base. See whisper-model.txt.

The optional video pack combines [FastVideo FastMetal 1.3B QAD](https://huggingface.co/FastVideo/FastMetal-1.3B-QAD) and [PandacatAI UMT5 XXL encoder for MLX](https://huggingface.co/PandacatAI/umt5-xxl-enc-mlx-q8). Both repositories identify Apache-2.0. The second pack uses the [FastWan 2.1 1.3B Diffusers transformer](https://huggingface.co/FastVideo/FastWan2.1-T2V-1.3B-Diffusers), with the same VAE, tokenizer and text encoder as the first. The desktop client downloads only the files in the catalog.

The MLX video implementation follows the model conventions documented by [FastVideo](https://github.com/hao-ai-lab/FastVideo), [Wan2.1](https://github.com/Wan-Video/Wan2.1), [Hugging Face Diffusers](https://github.com/huggingface/diffusers) and [Transformers](https://github.com/huggingface/transformers). See their upstream Apache 2.0 notices and the bundled LICENSE. MicaRun implements its own stage scheduling, checkpointing, layer streaming, frame decoding, and AVFoundation export.
