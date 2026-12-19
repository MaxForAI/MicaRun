# 本机接口使用指南

在「本地 API」选择端口并开启，复制地址和密钥。默认地址为 `http://127.0.0.1:11439/v1`。若端口已占用，请更换或留空自动分配。每次开启生成新密钥，关闭或退出后失效，重开应用默认关闭。更换密钥只影响新的请求。原生宿主持有密钥，页面只接收末四位提示，复制密钥会将它写入系统剪贴板。

接口只面向同一台 Mac 上的非浏览器客户端，支持下列 OpenAI 风格的请求子集。无管理、任意文件路径、远程 URL、插件、工具调用或浏览器跨域接口。请勿通过代理将端口转发到公网。API 和界面共享任务队列、模型、取消、空闲回收与暂停状态。关闭接口会取消它自己的任务。暂停会取消所有推理任务并保留本地监听，直到恢复接单。用户数据只在处理期间进入工作进程，状态页显示接口任务的类型和阶段。

模型库中的逐模型精度偏好作用于桌面请求。API 调用指定模型 ID 时延续原有约定，读取对应源模型。桌面创建的低位副本不作为新的 API 模型 ID 对外提供。客户端无法经由接口触发模型下载、量化或移除。

## 快速验证

在程序中开启接口，将密钥保存在客户端的密钥设置中。以下命令假设已设置 `MICARUN_API_KEY` 环境变量，并使用默认端口。请勿把密钥放进仓库、截图或共享终端日志。

```sh
base="http://127.0.0.1:11439/v1"
curl -fsS "$base/models" -H "Authorization: Bearer $MICARUN_API_KEY"
curl -N "$base/chat/completions" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"请把 hello 翻译成中文"}],"max_tokens":128,"stream":true}'
```

将一句中文合成为 WAV，再把同一个文件交给本机转写。

```sh
voice_dir=$(mktemp -d)
curl -fsS "$base/audio/speech" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"macos-speech","voice":"auto","input":"今天天气很好，我们一起去公园散步。","response_format":"wav"}' \
  --output "$voice_dir/example.wav"
curl -fsS "$base/audio/transcriptions" \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -F model=whisper-base -F language=zh -F "file=@$voice_dir/example.wav"
```

## 请求范围

| 请求 | 契约 |
|---|---|
| GET /v1/models | 列出本机已就绪模型。字段 kind 为 chat、asr 或 tts。auto 代表按调度策略选择文本模型 |
| POST /v1/chat/completions | JSON。messages 接受 system、user、assistant 纯文本。模型可选 auto、qwen3-06-4bit 或已安装的可选 ID。temperature 取 0 到 2，max_tokens 或 max_completion_tokens 取 1 到 2048，二者选一。stream 为布尔值。可用 stream_options.include_usage |
| POST /v1/audio/speech | JSON。model 取 macos-speech。input 最多 5000 字符，voice 可选 auto、Tingting、Samantha、Meijia、Daniel、Karen，须有本地可用声音。speed 取 0.55 到 1.63。仅返回 WAV |
| POST /v1/audio/transcriptions | multipart/form-data。model 取 whisper-base，file 为 WAV、AIFF、MP3 或 M4A 文件。language 可选 auto、zh、en、ja、ko、fr、de、es。返回 JSON 文本 |

每次仅生成一份回答。聊天最多 80 条消息、48000 个输入字符，渲染后的提示与输出上限之和还须在 8192 tokens 内。SSE 输出使用 `data:` 事件并以 `[DONE]` 结束，若中途失败会先发送 error 对象。网络断开会请求取消当前任务，取消正在生成的对话会卸载所在文本进程。

请求需要 Content-Length，不接受压缩或分块上传。JSON 不超过 512 KiB，音频请求含表单开销不超过 25 MiB。并发连接最多 4 个。Host 仅接受带实际端口的 127.0.0.1 或 localhost，拒绝带 Origin 的浏览器请求。鉴权错误返回 401，模型不匹配返回 404，无法推理返回 422，队列已满返回 429，暂停或暂时不可用返回 503。请检查客户端是否会附加本版未实现的参数。
