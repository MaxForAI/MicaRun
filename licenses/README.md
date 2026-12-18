# Bundled components

MicaRun includes an isolated CPython interpreter and the dependencies pinned in requirements.lock. Python's license is in engine/python/lib/python3.13/LICENSE.txt. Package credits and original license files are under engine/python/lib/python3.13/site-packages/*.dist-info. The bundle also provides a generated package inventory.

- [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) by the Qwen team, [MLX 4-bit conversion](https://huggingface.co/mlx-community/Qwen3-0.6B-4bit) by mlx-community. Apache License 2.0. See LICENSE. MicaRun distributes the conversion at the revision recorded in catalog.json.
- [Whisper Base](https://github.com/openai/whisper) by OpenAI, [GGML conversion](https://huggingface.co/ggerganov/whisper.cpp) by Georgi Gerganov. See whisper-model.txt.
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp/tree/4979e04f5dcaccb36057e059bbaed8a2f5288315), including ggml, see whisper-cpp.txt and accompanying third-party notices.
- System voices and macOS frameworks are provided by macOS and are not redistributed in this bundle.
