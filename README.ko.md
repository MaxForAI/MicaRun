<p align="center">
  <img src="app/web/mark.svg" width="64" height="64" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>Apple Silicon용 오픈 소스 로컬 AI 런타임</strong><br>
  텍스트, 음성, 동영상 처리를 Mac 앱에 내장하고 Swift, CLI 또는 로컬 HTTP API로 호출할 수 있습니다.
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <strong>한국어</strong>
</p>

<p align="center">
  <a href="https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg"><strong>Mac용 다운로드</strong></a> ·
  <a href="#빠른-시작">빠른 시작</a> ·
  <a href="#개발-키트">개발 키트</a> ·
  <a href="#벤치마크">벤치마크</a> ·
  <a href="#런타임-비교">비교</a>
</p>

<p align="center">
  <a href="https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0">v0.18.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg.sha256">SHA-256</a>
</p>

**두 앱이 메모리에 한 번 불러온 모델을 함께 쓸 수 있습니다.** 글쓰기 앱에서 초안을 생성하던 중 음성 비서에 질문하면 MicaRun은 초안 작성을 잠시 멈추고 질문에 답한 뒤 작성을 이어갑니다. 일정 시간 사용하지 않은 모델은 메모리에서 해제합니다.

**MicaRunKit**은 데스크톱 앱을 열지 않고도 실행됩니다. 기본적으로 앱마다 독립된 호스트를 사용합니다. 호스트가 초대한 클라이언트는 모델과 작업 대기열, 메모리 예산을 공유합니다. **데스크톱 앱**에서는 모델 관리, 문서 검색, 회의록 정리도 할 수 있습니다.

**[v0.18.0의 새로운 기능](https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0)** · 용도에 맞는 개발 키트를 바로 다운로드할 수 있습니다. 작업을 보내기 전에 필요한 리소스를 확인하고, 앱을 다시 시작한 뒤에도 저장해 둔 텍스트, 음성, 동영상 작업을 이어서 처리할 수 있습니다.

## 빠른 시작

[데스크톱 앱](#데스크톱-앱에서-시작하기) · [명령줄](#gui-없이-실행하기) · [로컬 API](#로컬-api-호출하기) · [Swift 연동](docs/integration.md#embed-in-swift)

### 데스크톱 앱에서 시작하기

1. [서명과 Apple 공증을 마친 DMG](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg)를 열고 MicaRun을 응용 프로그램 폴더로 드래그한 뒤 실행합니다. 이미 설치했다면 **설정 → 소프트웨어 업데이트**에서 새 버전을 확인할 수 있습니다.
2. “안녕하세요”라고 입력해 보세요. 기본 제공 모델은 **Gemma 3 270M IT 4비트** 하나입니다. 첫 대화에는 계정 생성, Python 설치, 추가 모델 다운로드가 필요하지 않습니다.
3. **모델 라이브러리**에서 다른 모델을 추가할 수 있습니다. 일상적인 글쓰기에는 사용 가능한 메모리가 충분하다면 Qwen3 4B Instruct를 사용해 보세요.

### GUI 없이 실행하기

[MicaRunKit-Text](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip)와 [SHA-256 체크섬](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip.sha256)을 다운로드합니다. ZIP 파일의 압축을 풀고 터미널에서 `micactl`이 있는 폴더로 이동한 뒤 아래 명령을 실행합니다. 처음 실행할 때는 macOS의 공증 정보 확인을 위해 인터넷 연결이 필요할 수 있습니다.

```sh
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl status
./micactl plan chat --persistent
./micactl ask "한국어로 짧게 인사해 주세요."
```

새 데이터 폴더를 사용하면 `status` 결과에 `0 workers`가 표시됩니다. `plan`은 가중치를 불러오지 않고 모델과 메모리 상태를 확인합니다. `ask`로 첫 질문을 보내면 Gemma가 로드됩니다. 여러 요청이 같은 프로세스를 사용하도록 하려면 [`serve`와 `--connect`](docs/integration.md#share-one-model)를 함께 쓰거나 `./micactl ask --jsonl`에 서로 독립된 질문을 한 줄씩 전달하세요.

### 로컬 API 호출하기

데스크톱 앱은 OpenAI 호환 API 중 일부를 지원합니다. **로컬 API**에서 **API 켜기**를 선택한 뒤 **키 복사**를 누릅니다. zsh나 Bash에서 `read -rs MICARUN_API_KEY`를 먼저 실행하고 키를 붙여 넣은 뒤 Return 키를 누릅니다. 앱에 표시된 포트가 `11439`와 다르면 아래 주소의 포트를 변경하세요.

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"한국어로 짧게 인사해 주세요."}],"max_tokens":48}'
```

응답의 `choices[0].message.content` 필드에서 답변을 확인할 수 있습니다. API는 기본적으로 꺼져 있으며 이 Mac에서만 연결할 수 있습니다. 켤 때마다 새 키가 발급됩니다.

[텍스트 스트리밍](docs/integration.md#local-http) · [음성과 동영상 처리](docs/integration.md#speech-and-video) · [작업 저장 및 재개](docs/integration.md#saved-jobs) (영문)

## 개발 키트

각 ZIP 파일에는 엔진, Swift SDK, `micactl`, Gemma와 [실행 가능한 Swift 예제](Examples/QuickStart/Sources/QuickStart/Example.swift)가 들어 있습니다. 용도에 맞는 키트 하나를 선택하세요.

| 다운로드 | 포함된 기능 | 필요에 따라 추가 |
| --- | --- | --- |
| [Text](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip) · [SHA-256](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip.sha256) | 스트리밍 대화, 모델 선택, 로컬 양자화, 작업 스케줄링과 저장 | 추가 MLX 텍스트 모델 |
| [Speech](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip) · [SHA-256](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip.sha256) | Text의 모든 기능, macOS 시스템 음성 합성, Whisper 음성 인식 | Whisper 가중치 |
| [Full](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip) · [SHA-256](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip.sha256) | Speech의 모든 기능, 신경망 음성 합성, Apple Vision 동영상 분석, 자막 및 동영상 생성 | Fish, VoxCPM2, Whisper, FastMetal, FastWan 등 |

Swift 5.9 이상을 설치한 뒤 압축을 푼 키트의 최상위 폴더에서 아래 명령을 실행합니다. 빌드 결과는 키트 폴더 밖에 저장됩니다.

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "안녕하세요"
```

[앱에 내장하기](docs/integration.md#embed-in-swift) · [소스에서 빌드하기](docs/integration.md#build-and-test) · [릴리스 파일](https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0)

## 작동 방식

![Swift 앱과 CLI, 로컬 HTTP 클라이언트가 하나의 호스트에 연결해 작업과 메모리를 관리하는 구조](docs/images/runtime-host.ko.svg)

정밀도를 직접 고정하거나 **Auto**로 설치된 버전 중 하나를 선택할 수 있습니다. 지원하는 모델에서는 메모리가 부족할 때 일부 레이어의 정밀도를 낮출 수 있습니다. 로컬 양자화는 원본을 유지하고 별도의 사본을 만듭니다. 메모리 예산은 스케줄러가 작업 실행 여부를 판단하는 기준입니다. macOS의 전체 메모리 사용량은 이보다 클 수 있습니다.

Full 키트에서 `./micactl plan video --persistent`를 실행하면 동영상 분석 작업을 저장하고 실행할 수 있는지 확인할 수 있습니다. 자막도 필요하면 `--audio`를 추가하세요. 작업 제출 시점에 리소스를 다시 확인합니다.

## 벤치마크

모든 측정은 **Apple M3 Pro, 통합 메모리 36 GiB**를 장착한 Mac 한 대에서 진행했습니다. [측정 방법과 전체 데이터](docs/benchmarks.md) (영문)

### 다른 클라이언트가 생성을 중단하면 얼마나 기다려야 할까요?

첫 번째 클라이언트가 생성을 중단하자마자 두 번째 클라이언트가 짧은 질문을 보냈습니다. HTTP 연결 종료와 데스크톱 앱의 중지 동작을 합쳐 24번 시험했습니다. v0.17.0은 24번 모두 모델을 다시 불러왔습니다. v0.18.0 초기 테스트 빌드와 빌드 1802의 재시험에서는 각각 0번이었습니다.

| 빌드 1802 · 영어 | HTTP 연결 종료 후 | 데스크톱에서 중지한 후 |
| --- | ---: | ---: |
| Gemma 3 270M IT | 46.88 ms | 27.73 ms |
| Qwen3 4B Instruct | 174.63 ms | 140.60 ms |

각 값은 두 번째 클라이언트가 첫 텍스트를 받기까지 걸린 시간으로, 조건별 3회 측정의 중앙값입니다. [영어와 중국어 측정 결과](docs/benchmarks.md#interruption-and-recovery) · [빌드 1802 원본 데이터](docs/measurements/runtime-18-1802.json)

### 프롬프트 앞부분을 재사용하면 얼마나 빨라질까요?

![Qwen3 4B에서 앞부분 512개 토큰의 캐시 사용 여부에 따른 첫 응답 시간](docs/images/prefix-latency.ko.svg)

v0.17에서 Qwen3 4B Instruct 4비트 모델이 메모리에 남아 있을 때 영어 입력의 첫 512개 토큰을 재사용하자 대기 시간 중앙값이 **1,697.7 ms에서 938.3 ms**로 줄었습니다. 모델을 내린 뒤에는 SSD 캐시가 있어도 가중치를 다시 불러와야 합니다. Gemma 270M 영어 테스트에서는 대기 시간이 1,468.6 ms에서 1,501.7 ms로 늘었습니다. [전체 캐시 측정 결과](docs/benchmarks.md#prefix-reuse)

| 항목 | 결과 |
| --- | --- |
| [모델 공유 · v0.16](docs/benchmarks.md#sharing-a-worker) | 두 클라이언트가 사용한 워커의 메모리 합계가 1,295 MiB에서 644.6 MiB로 감소 |
| [20분 연속 실행 · v0.17](docs/benchmarks.md#mixed-traffic) | 요청 800건 처리, 백그라운드 작업 200회 재개, 유휴 상태에서 모든 워커 해제 |
| [음성 응답 · v0.17](docs/benchmarks.md#speech-and-foreground-work) | 영어 기준 첫 텍스트 129 ms, 첫 PCM 오디오 데이터 237 ms |
| [모델 비교 · v0.14](docs/benchmarks.md#choosing-a-model) | 영어 생성 속도는 Qwen3 4B가 42.28 tok/s, 8B가 24.53 tok/s. 두 모델 모두 4개 언어로 구성된 짧은 과제 20개 중 16개 통과 |

## 런타임 비교

각 프로젝트의 공식 문서에 나온 사용 방식과 리소스 관리를 비교했습니다. 위 성능 수치는 MicaRun에서만 측정했습니다.

| 런타임 | 주요 용도 | 작업 및 메모리 관리 |
| --- | --- | --- |
| **[MicaRun](docs/integration.md)** | Swift 앱에 텍스트, 음성, 동영상 처리를 내장하거나 로컬 API로 호출 | 초대 기반 모델 공유, 대화형 작업 우선 처리, 유휴 워커 해제 |
| [Ollama](https://docs.ollama.com/cli) | 터미널에서 모델을 실행하거나 스크립트로 [채팅 API](https://docs.ollama.com/api/chat) 호출 | [병렬 요청과 요청별 `keep_alive` 설정](https://docs.ollama.com/faq) |
| [LM Studio](https://lmstudio.ai/docs/app) | GUI에서 GGUF와 MLX 모델을 시험하거나 `llmster`로 [SDK와 HTTP](https://lmstudio.ai/docs/developer) 사용 | [필요할 때 로드하고 유휴 시간에 따라 자동 해제](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) |
| [oMLX](https://github.com/jundot/omlx) | Mac 메뉴 막대에서 긴 프롬프트를 반복 처리하는 서버 관리 | [연속 배치 처리](https://github.com/jundot/omlx#continuous-batching), RAM과 SSD를 이용한 계층형 KV 캐시 |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | C/C++ 라이브러리로 GGUF 모델을 실행하거나 HTTP 서버 구동 | [병렬 디코딩 및 연속 배치 처리](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) |
| [LocalAI](https://localai.io/) | 하나의 API로 텍스트, 이미지, 음성, 동영상 백엔드 제공 | [유휴 상태 감시, 모델 해제 및 메모리 관리](https://localai.io/docs/administration/runtime-settings/index.html) |
| [Lemonade](https://github.com/lemonade-sdk/lemonade) | 다양한 하드웨어에서 텍스트, 이미지, 음성 서비스 실행 | [유형별 모델 수 제한과 사용한 지 가장 오래된 모델부터 해제](https://lemonade-server.ai/docs/guide/configuration/multi-model/) |

## 개인정보 및 배포

- 추론은 Mac에서 수행합니다. 모델 다운로드와 업데이트 확인에는 네트워크를 사용합니다. 로컬 API는 설치되지 않은 모델을 자동으로 다운로드하지 않습니다.
- SSD 프롬프트 캐시는 기본적으로 꺼져 있습니다. 민감한 정보가 포함될 수 있으며 별도로 암호화되지 않습니다. 최대 24개, 총 512 MiB까지 저장하고 24시간 후 만료됩니다. 새 쓰기를 중지해도 이미 저장한 데이터는 삭제하거나 만료될 때까지 남습니다.
- 소스 코드에는 [Apache 2.0](LICENSE)이 적용됩니다. 내장된 Gemma 가중치에는 별도의 [이용 약관](https://gemma.ai/resources/terms/)과 [사용 제한](https://gemma.ai/resources/prohibited-use/)이 있습니다. 재배포 전에 [제삼자 라이선스](licenses/README.md)를 확인하세요.

## 문서

[개발자 가이드 (영문)](docs/integration.md) · [벤치마크 보고서 (영문)](docs/benchmarks.md) · [HTTP API (중문)](docs/api.md) · [업데이트와 이전 (중문)](docs/updates.md) · [릴리스](https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0) · [기여 방법](CONTRIBUTING.md)
