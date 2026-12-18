# Bundled components

MicaRun includes an isolated CPython interpreter and the dependencies pinned in requirements.lock. Python's license is in engine/python/lib/python3.13/LICENSE.txt. Package credits and original license files are under engine/python/lib/python3.13/site-packages/*.dist-info. The bundle also provides a generated package inventory.

- [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) by the Qwen team, [MLX 4-bit conversion](https://huggingface.co/mlx-community/Qwen3-0.6B-4bit) by mlx-community. Apache License 2.0. See LICENSE. MicaRun distributes the conversion at the revision recorded in catalog.json.
- [Whisper Base](https://github.com/openai/whisper) by OpenAI, [GGML conversion](https://huggingface.co/ggerganov/whisper.cpp) by Georgi Gerganov. See whisper-model.txt.
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp/tree/4979e04f5dcaccb36057e059bbaed8a2f5288315), including ggml, see whisper-cpp.txt and accompanying third-party notices.
- System voices and macOS frameworks are provided by macOS and are not redistributed in this bundle.

Two additional weights are bundled in the full offline edition and available by optional download in the standard edition. They are [Qwen3-0.6B-8bit](https://huggingface.co/mlx-community/Qwen3-0.6B-8bit) and [Qwen3-4B-Instruct-2507-4bit](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit), by the Qwen team and converted by mlx-community. Both model cards identify Apache-2.0. Exact hashes are in catalog.json.

The bundled wheels for [SentencePiece](https://github.com/google/sentencepiece/blob/master/LICENSE), [Hugging Face Tokenizers](https://github.com/huggingface/tokenizers/blob/main/LICENSE) and [Hugging Face Kernels](https://github.com/huggingface/kernels/blob/main/LICENSE) have no standalone license file. See the linked upstream notices and the copy of the Apache License 2.0 in LICENSE.

The embedded CPython build has been relocated. Its dynamic library identifier and the installation prefix in its sysconfig metadata are adjusted for the application bundle. MicaRun does not distribute the upstream development environment.
