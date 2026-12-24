<p align="center">
  <img src="app/web/mark.svg" width="60" height="60" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>한 번 불러온 AI 모델을 여러 Mac 앱에서 공유하세요.</strong><br>
  MicaRun은 Apple Silicon용 오픈 소스 로컬 AI 런타임입니다. Swift, CLI 또는 로컬 API로 텍스트, 음성, 동영상 모델을 실행할 수 있습니다.
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <strong>한국어</strong>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip"><strong>텍스트 키트 받기</strong></a> ·
  <a href="#빠른-시작">빠른 시작</a> ·
  <a href="docs/integration.md#embed-in-swift">Swift SDK</a> ·
  <a href="#로컬-api">로컬 API</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg">Mac 앱 받기</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0">v0.19.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="licenses/README.md">모델 이용 약관</a>
</p>

글쓰기 앱이 백그라운드에서 초안을 작성하는 동안 다른 앱에 질문이 들어옵니다. **MicaRun은 초안 작성을 잠시 멈추고 같은 모델로 질문에 답한 뒤, 멈춘 곳부터 이어서 쓸 수 있습니다.** 모델은 초대받은 앱에만 공유되며, 사용하지 않으면 메모리에서 자동으로 해제됩니다.

![두 앱이 워커 하나를 번갈아 사용합니다. 질문에 답하는 동안 초안 작성을 멈췄다가 다시 시작하고, 유휴 시간 후 모델을 해제합니다.](docs/images/handoff-19.ko.svg)

서명된 v0.19 텍스트 키트를 M3 Pro에서 테스트했습니다. [두 클라이언트가 Gemma를 공유](docs/benchmarks.md#sharing-one-copy)하자 워커 합산 메모리가 1,296.4 MiB에서 649.9 MiB로 **49.9% 감소**했습니다. 별도의 [20분 혼합 테스트](docs/benchmarks.md#signed-text-kit)에서는 **200회 모두 초안 작성이 재개**됐습니다.

[MLX · GGUF · Apple Foundation Models](#모델과-정밀도) · [개발 키트](#개발-키트) · [벤치마크](#벤치마크) · [런타임 비교](#런타임-비교)

## 빠른 시작

[텍스트 키트 ZIP](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip)과 [SHA-256 파일](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256)을 같은 새 폴더에 저장하고 그 위치에서 터미널을 여세요. 아래 명령을 순서대로 실행하고 검증이 실패하면 중단하세요. **Gemma 3 270M IT 4비트** 모델이 포함돼 있어 오프라인에서 바로 대화할 수 있습니다. macOS의 첫 보안 확인에는 인터넷 연결이 필요할 수 있습니다.

```sh
shasum -a 256 -c MicaRunKit-Text-0.19.0-arm64.zip.sha256
ditto -x -k MicaRunKit-Text-0.19.0-arm64.zip .
cd MicaRunKit-Text
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl plan chat
./micactl ask "한국어로 짧게 인사해 주세요."
```

`plan`은 가중치를 불러오지 않고 현재 메모리 한도를 확인합니다. `ask`는 전용 호스트를 시작하고 답변을 마치면 종료합니다. 데스크톱 앱을 열거나 Python을 별도로 설치할 필요가 없습니다.

### 두 클라이언트에서 모델 하나 공유하기

압축을 푼 `MicaRunKit-Text` 폴더에서 터미널을 두 개 여세요. **터미널 1**에서 호스트를 시작하고 `Ready`가 표시될 때까지 기다립니다. 연결 파일에는 인증 정보가 들어 있으므로 본인만 접근할 수 있는 폴더에 새 경로를 지정하세요.

```sh
./micactl serve --connection "$HOME/.micarun-demo.json"
```

**터미널 2**에서 별도의 CLI 프로세스 두 개로 질문을 보낸 뒤 상태를 확인합니다.

```sh
host="$HOME/.micarun-demo.json"
./micactl --connect "$host" ask "행성 이름 하나를 알려 주세요."
./micactl --connect "$host" ask "위성 이름 하나를 알려 주세요."
./micactl --connect "$host" status
```

새 라이브러리에서 `warm gemma3-270m-dwq`와 워커 1개가 표시되는지 확인하세요. 터미널 1에서 `release`를 입력해 유휴 모델을 해제하고, `stop`으로 호스트를 종료하고 연결 파일을 삭제합니다. 이 예제는 모델 재사용을 확인합니다. [작업 전환 테스트](docs/benchmarks.md#signed-text-kit)에서는 여러 요청을 겹쳐서 보냅니다.

## 개발 키트

| 다운로드 | 포함된 기능 | 필요에 따라 추가 |
| --- | --- | --- |
| [**Text**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip) · 248 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256) | 스트리밍 채팅, 모델 가져오기, 공유 스케줄러, 작업 저장 | MLX 모델 또는 호환되는 GGUF 파일 |
| [**Speech**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip) · 249 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip.sha256) | Text 기능 전체, macOS 시스템 음성, Whisper 음성 인식 | 음성 인식용 Whisper 가중치 |
| [**Full**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip) · 270 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip.sha256) | Speech 기능 전체, 신경망 음성 합성, Apple Vision 동영상 분석, 자막 및 동영상 생성 | 필요한 Fish, VoxCPM2, Whisper, 동영상 모델 가중치 |

모든 키트에는 엔진, Swift SDK, `micactl`, Gemma, [실행 가능한 예제](Examples/QuickStart/Sources/QuickStart/Example.swift)가 들어 있습니다. Swift 5.9 이상이 설치돼 있다면 압축을 푼 키트 폴더에서 다음 명령을 실행하세요.

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "한국어로 짧게 인사해 주세요."
```

[Swift 앱에 내장하기](docs/integration.md#embed-in-swift) · [다른 앱 초대하기](docs/integration.md#share-one-model) · [작업 저장 및 재개](docs/integration.md#saved-jobs) · [소스에서 빌드하기](docs/integration.md#build-and-test)

## 데스크톱 앱

[서명 및 Apple 공증을 마친 DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg.sha256). MicaRun을 응용 프로그램 폴더로 드래그한 뒤 실행하세요. 모델 라이브러리에서 모델을 가져오거나 정밀도를 비교하고 다운로드 전에 메모리가 충분한지 확인할 수 있습니다. 문서 검색과 회의 도구도 제공합니다.

**업데이트**　v0.18은 앱에서 업데이트할 수 있습니다. v0.17 이하는 작업을 저장하고 앱을 종료한 뒤 기존 라이브러리를 유지한 채 새 DMG를 수동으로 설치하세요. v0.11과 v0.12의 [내장 모델을 오프라인에서 옮기려면](docs/updates.md) 먼저 이전 앱이나 DMG를 보관하세요.

## 로컬 API

데스크톱 앱의 로컬 API 화면에서 API를 켜고 키를 복사합니다. zsh 또는 Bash에서 `read -rs MICARUN_API_KEY`만 실행한 다음 키를 붙여 넣고 Return 키를 누르세요. 포트는 앱에 표시된 값을 사용하세요.

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"한국어로 짧게 인사해 주세요."}],"max_tokens":48}'
```

답변은 `choices[0].message.content`에서 확인합니다. 이 Mac에서만 연결할 수 있으며 기본값은 꺼짐입니다. 켤 때마다 새 키가 발급됩니다. [OpenAI 호환 범위](docs/integration.md#local-http) · [음성과 동영상](docs/integration.md#speech-and-video)

## 모델과 정밀도

| 텍스트 엔진 | 사용할 수 있는 모델 | 정밀도 및 복구 |
| --- | --- | --- |
| **MLX** | 내장 Gemma와 호환되는 MLX 폴더 | 저장한 텍스트 작업을 재개할 수 있습니다. 지원 모델은 로컬 양자화와 보정 후 레이어별 정밀도 조절이 가능합니다. |
| **GGUF** · llama.cpp | 지원되는 단일 또는 분할 GGUF 파일 | 파일의 가중치 정밀도를 유지합니다. KV 정밀도 선택과 작업 재개를 지원합니다. GGUF 재양자화는 지원하지 않습니다. |
| **Apple Foundation Models** | Apple Intelligence를 사용할 수 있는 macOS 26 이상의 시스템 모델 | 실시간 대화만 지원합니다. 정밀도는 macOS가 관리합니다. |

**v0.19의 새 기능**　메모리가 부족해져도 8비트 캐시에 같은 컨텍스트를 유지할 수 있다면 Auto는 호환되는 MLX 또는 GGUF 모델의 응답 중에 한 번만 KV 캐시를 16비트에서 8비트로 전환할 수 있습니다. 출력이 잠시 멈추거나 이후 내용이 달라질 수 있습니다. 가중치 정밀도는 따로 설정합니다. 수동으로 고정한 KV 정밀도는 그대로 유지됩니다. [작동 방식](docs/integration.md#choose-a-text-engine)

<details>
<summary>총점이 모두 6/24인데도 한국어에서 KV16을 유지한 이유</summary>

Qwen3 0.6B로 테스트했을 때 KV8은 일본어 문제를 하나 더 맞혔지만, 한국어 문장 고쳐 쓰기 문제는 이전과 달리 틀렸습니다. 테스트 후 Auto는 한국어에서 KV8을 제외했습니다. 사용자는 계속 직접 선택할 수 있습니다. [측정 데이터](docs/measurements/precision-1907.json)

<img src="docs/images/quality-19.ko.png" width="570" alt="4개 언어의 결과를 비교해 KV8에서 한국어 문장 고쳐 쓰기 품질이 떨어진 항목을 표시합니다.">

</details>

## 벤치마크

Apple M3 Pro · 36 GiB · macOS 27.3. 수치는 모두 MicaRun에서 측정했습니다. [측정 방법 및 원본 데이터](docs/benchmarks.md)

| 테스트 | 결과 | 측정 조건 |
| --- | --- | --- |
| [서명된 Text 키트](docs/benchmarks.md#signed-text-kit) · 1907 | **요청 800건**, 초안 200회 모두 재개, 유휴 상태에서 워커 0개 | Gemma 3 270M IT로 20분 동안 회당 요청 4건 처리 |
| [GGUF 작업 전환](docs/benchmarks.md#gguf-handoff) · v0.19 개발 중 | 영어 **500 → 62 ms**, 중국어 **521 → 63 ms** | Qwen3 0.6B 가중치를 다시 불러올 때와 메모리에 유지할 때의 첫 텍스트 대기 시간. 언어별 3회 중앙값. |
| [32K 컨텍스트](docs/benchmarks.md#memory-and-prefill) · v0.19 개발 중 | MLX **4.62 → 3.51 GiB**, GGUF **3.72 → 2.08 GiB** | KV16에서 KV8로 바꿨을 때 관측한 워커 최대 메모리의 3회 중앙값. 두 경우 모두 입력 처리 시간은 늘어났습니다. |
| [응답 도중 메모리 한도 축소](docs/benchmarks.md#live-kv-switch) · 1905 → 1906 | 완료 **0/12 → 12/12** | 8비트 캐시만 들어갈 수 있게 메모리 한도를 조정한 실험입니다. |

[모델 선택](docs/benchmarks.md#choosing-a-model) · [SSD 접두사 재사용](docs/benchmarks.md#prefix-reuse) · [음성 지연 시간](docs/benchmarks.md#speech-and-foreground-work) · [재현 절차](docs/benchmarks.md#reproduce-the-results)

## 런타임 비교

✅ 확인됨　◐ 별도 백엔드 필요　❌ 기준에 해당하지 않음　— 미확인　[비교 기준과 프로젝트별 출처](docs/runtime-comparison.md)

| 기능 | **[MicaRun](docs/integration.md)** | Ollama | LM Studio | oMLX | llama.cpp | LocalAI | Lemonade |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **초안 작성을 멈추고 질문 우선 처리** | ✅ | — | — | — | — | — | — |
| **재시작 후 답변 이어 쓰기** | ✅ | — | — | — | — | ✅ | ❌ |
| **생성 중 레이어별 가중치 조절** | ✅ | — | — | — | — | — | — |
| Swift 내장 | ✅ | — | — | — | ✅ | — | — |
| 채팅 모델 가중치 포함 | ✅ | ❌ | ❌ | ❌ | ❌ | — | — |
| 동영상 생성 | ✅ | — | — | — | — | ✅ | ✅ |
| 음성 인식 및 합성 | ✅ | ✅ | — | ✅ | ✅ | ✅ | ✅ |
| 모델 해제 후 KV 재사용 | ✅ | ✅ | ❌ | ✅ | ✅ | ✅ | ✅ |
| 유휴 모델 자동 해제 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Chat Completions API | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| GGUF 텍스트 | ✅ | ✅ | ✅ | ◐ | ✅ | ✅ | ✅ |

첫 세 항목은 각각 생성 중인 초안, 저장된 작업, 보정을 마친 MLX 레이어에 적용됩니다. 일부 기능에는 추가 모델이나 특정 플랫폼이 필요합니다. 이 표는 기능을 비교하며 다른 런타임의 속도는 측정하지 않았습니다.

## 개인정보와 배포

- 추론은 이 Mac에서 실행됩니다. 모델 다운로드와 업데이트 확인에는 네트워크가 필요합니다. 로컬 API는 요청한 모델이 없을 때 자동으로 다운로드하지 않습니다.
- SSD 접두사 캐시는 기본적으로 꺼져 있습니다. 민감한 데이터가 들어갈 수 있으며 별도로 암호화되지 않습니다. 쓰기를 꺼도 기존 데이터는 삭제하거나 만료될 때까지 남습니다. [관리 방법](docs/benchmarks.md#prefix-reuse)
- 소스 코드에는 [Apache 2.0](LICENSE)이 적용됩니다. 재배포 전에 [Gemma 약관](https://gemma.ai/resources/terms/), [이용 제한](https://gemma.ai/resources/prohibited-use/), [제3자 라이선스](licenses/README.md)를 확인하세요.

## 문서

[통합 가이드](docs/integration.md) · [벤치마크](docs/benchmarks.md) · [릴리스 노트](https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0) · [기여 방법](CONTRIBUTING.md)

중국어 문서 · [Swift 및 CLI](docs/runtime-kit.md) · [HTTP API](docs/api.md) · [빌드 1907](docs/v0.19.0.md) · [버전 기록](README.zh-CN.md#设计与版本)
