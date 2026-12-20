"use strict";
// Downloadable entries take their file list and revision from the signed runtime catalog.
let providers;
localized(()=>{providers={
  "gemma3-270m-dwq": {"vendor":"Google","source":"https://huggingface.co/google/gemma-3-270m-it","license":L("Gemma 条款"),"fmt":L("MLX · 4 位 DWQ"),"desc":L("内置轻量模型，用于首次对话和本机测速。复杂问题建议使用更大的模型。")},
  "deepseek-r1-distill-15b-4bit": {"vendor":"DeepSeek","source":"https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Qwen-1.5B","license":L("原模型 MIT · 另见 Qwen 来源说明"),"fmt":L("MLX · 4 位"),"desc":L("小型推理模型。回答可能含推理过程，建议为复杂问题留足输出长度。仅手动选择。")},
  "gemma": {"vendor":"Google","source":"https://huggingface.co/google/gemma-3-1b-it","license":L("Gemma 条款"),"fmt":L("MLX · 4 位"),"desc":L("纯文本指令版。先核对模型条款和对话模板，暂不自动下载。"),"title":"Gemma 3 1B IT","kind":"chat","link":"https://huggingface.co/mlx-community/gemma-3-1b-it-4bit/tree/2d44e83dc9e80843d22fb941d3d699a0b1351aa6","repo":"mlx-community/gemma-3-1b-it-4bit","rev":"2d44e83dc9e80843d22fb941d3d699a0b1351aa6","size":771863590},
  "llama": {"vendor":"Meta","source":"https://huggingface.co/meta-llama/Llama-3.2-3B-Instruct","license":"Llama 3.2 Community License","fmt":L("MLX · 4 位"),"desc":L("指令对话模型。请先查看原作者的许可与使用条件。"),"title":"Llama 3.2 3B Instruct","kind":"chat","link":"https://huggingface.co/mlx-community/Llama-3.2-3B-Instruct-4bit/tree/7f0dc925e0d0afb0322d96f9255cfddf2ba5636e","repo":"mlx-community/Llama-3.2-3B-Instruct-4bit","rev":"7f0dc925e0d0afb0322d96f9255cfddf2ba5636e","size":1824825759},
  "phi-4-mini-4bit": {"vendor":"Microsoft","source":"https://huggingface.co/microsoft/Phi-4-mini-instruct","license":"MIT","fmt":L("MLX · 4 位"),"desc":L("轻量指令对话模型，适合英文写作和多轮问答。仅手动选择。")},
  "mistral": {"vendor":"Mistral AI","source":"https://huggingface.co/mistralai/Mistral-7B-Instruct-v0.3","license":"Apache 2.0","fmt":L("MLX · 4 位"),"desc":L("通用指令对话模型。接入前需验证分词器、指令模板和停止标记。"),"title":"Mistral 7B Instruct v0.3","kind":"chat","link":"https://huggingface.co/mlx-community/Mistral-7B-Instruct-v0.3-4bit/tree/a4b8f870474b0eb527f466a03fbc187830d271f5","repo":"mlx-community/Mistral-7B-Instruct-v0.3-4bit","rev":"a4b8f870474b0eb527f466a03fbc187830d271f5","size":4080222853},
  "qwen3-06-4bit": {"vendor":L("阿里通义"),"source":"https://huggingface.co/Qwen/Qwen3-0.6B","license":"Apache 2.0","fmt":L("MLX · 4 位"),"desc":L("可参与对话模型的自动选择。")},
  "qwen3-06-8bit": {"vendor":L("阿里通义"),"source":"https://huggingface.co/Qwen/Qwen3-0.6B","license":"Apache 2.0","fmt":L("MLX · 8 位"),"desc":L("可参与对话模型的自动选择。")},
  "qwen3-4b-instruct": {"vendor":L("阿里通义"),"source":"https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507","license":"Apache 2.0","fmt":L("MLX · 4 位"),"desc":L("可参与对话模型的自动选择。")},
  "qwen3-8b-4bit": {"vendor":L("阿里通义"),"source":"https://huggingface.co/Qwen/Qwen3-8B","license":"Apache 2.0","fmt":L("MLX · 4 位"),"desc":L("需在对话或本地 API 中手动指定，自动模式不会启动这个版本。")},
  "qwen3-14b-4bit": {"vendor":L("阿里通义"),"source":"https://huggingface.co/Qwen/Qwen3-14B","license":"Apache 2.0","fmt":L("MLX · 4 位"),"desc":L("需在对话或本地 API 中手动指定，自动模式不会启动这个版本。")},
  "qwen35-9b-8bit": {"vendor":L("阿里通义"),"source":"https://huggingface.co/Qwen/Qwen3.5-9B","license":"Apache 2.0","fmt":L("MLX · 8 位"),"desc":L("需在对话或本地 API 中手动指定，自动模式不会启动这个版本。")},
  "qwen3-tts-06-4bit": {"vendor":L("阿里通义"),"source":"https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice","license":"Apache 2.0","fmt":L("MLX · 4 位"),"desc":L("九种固定人声，包含北京话和四川话。此 0.6B 版本按说话人选择，使用默认语速。")},
  "sense": {"vendor":"FunAudioLLM","source":"https://huggingface.co/FunAudioLLM/SenseVoiceSmall","license":L("SenseVoice 模型许可"),"fmt":L("原始权重 · PyTorch"),"desc":L("中、粤、英、日、韩转写候选。原始权重不能直接交给现有 whisper.cpp 引擎。"),"title":"SenseVoiceSmall","kind":"asr","link":"https://huggingface.co/FunAudioLLM/SenseVoiceSmall/tree/4fc3c8672be577c524b60dc91b119a70f164ded1","repo":"FunAudioLLM/SenseVoiceSmall","rev":"4fc3c8672be577c524b60dc91b119a70f164ded1","size":943983511},
  "kokoro-82m": {"vendor":"Hexgrad","source":"https://huggingface.co/hexgrad/Kokoro-82M","license":"Apache 2.0","fmt":L("ONNX · 8 位"),"desc":L("8 种普通话和 2 种英语音色。模型与音色文件按需下载，在 CPU 上离线朗读。")},
  "whisper-tiny": {"vendor":"OpenAI","source":"https://huggingface.co/openai/whisper-tiny","license":"MIT","fmt":"whisper.cpp · FP16","desc":L("本地语音转写。下载页对应本版本所用的单个模型文件。")},
  "whisper-base": {"vendor":"OpenAI","source":"https://huggingface.co/openai/whisper-base","license":"MIT","fmt":"whisper.cpp · FP16","desc":L("本地语音转写。下载页对应本版本所用的单个模型文件。")},
  "whisper-small": {"vendor":"OpenAI","source":"https://huggingface.co/openai/whisper-small","license":"MIT","fmt":"whisper.cpp · FP16","desc":L("本地语音转写。下载页对应本版本所用的单个模型文件。")},
  "whisper-large-v3-turbo-q5": {"vendor":"OpenAI","source":"https://huggingface.co/openai/whisper-large-v3-turbo","license":"MIT","fmt":"whisper.cpp · Q5","desc":L("本地语音转写。下载页对应本版本所用的单个模型文件。")},
  "fastmetal-1-3b-qad": {"vendor":"FastVideo","source":"https://huggingface.co/FastVideo/FastMetal-1.3B-QAD","license":"Apache 2.0","fmt":L("QAD · 8 位"),"desc":L("本地文字生成短视频。应用按清单取所需文件，仓库还包含其他文件。")},
  "fastwan-2-1-1-3b": {"vendor":"FastVideo","source":"https://huggingface.co/FastVideo/FastWan2.1-T2V-1.3B-Diffusers","license":"Apache 2.0","fmt":L("Diffusers · 16 位"),"desc":L("本地文字生成短视频。应用按清单取所需文件，仓库还包含其他文件。")},
  "voxcpm2-4bit": {"vendor":"OpenBMB","source":"https://huggingface.co/openbmb/VoxCPM2","license":"Apache 2.0","fmt":L("MLX · 4 位"),"desc":L("通过语言描述设计音色。可流式播放，相同描述未必生成相同的人声。")},
  "fish-s2-pro-8bit": {"vendor":"Fish Audio","source":"https://huggingface.co/fishaudio/s2-pro","license":"Fish Audio Research License","fmt":L("MLX · 8 位"),"desc":L("支持流式播放和语气标记。商业用途需另行取得 Fish Audio 书面许可。")},
};});
