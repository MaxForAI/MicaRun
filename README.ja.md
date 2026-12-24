<p align="center">
  <img src="app/web/mark.svg" width="60" height="60" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>一度読み込んだ AI モデルを、複数の Mac アプリで共有。</strong><br>
  MicaRun は Apple シリコン向けのオープンソースのローカル AI ランタイムです。Swift、CLI、ローカル API からテキスト、音声、動画を扱えます。
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <strong>日本語</strong> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip"><strong>テキストキットを入手</strong></a> ·
  <a href="#クイックスタート">クイックスタート</a> ·
  <a href="docs/integration.md#embed-in-swift">Swift SDK</a> ·
  <a href="#ローカル-api">ローカル API</a> ·
  <a href="https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg">Mac アプリを入手</a>
</p>

<p align="center">
  <a href="https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0">v0.19.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="licenses/README.md">モデルの利用条件</a>
</p>

執筆アプリがバックグラウンドで下書きを生成している間に、別のアプリから質問が届きます。**MicaRun は下書きを一時停止し、同じモデルで質問に答えてから下書きを再開できます。** 共有には招待が必要です。使われなくなったモデルは自動で解放されます。

![下書きと質問応答が 1 つのワーカーを交互に使用。質問への回答が終わると下書きを再開し、アイドル時にモデルを解放します。](docs/images/handoff-19.ja.svg)

署名済みの v0.19 テキストキットを M3 Pro で測定しました。[2 つのクライアントで Gemma を共有](docs/benchmarks.md#sharing-one-copy)するとワーカーの合計メモリが **49.9% 減少**しました（1,296.4 → 649.9 MiB）。別の [20 分間のテスト](docs/benchmarks.md#signed-text-kit)では **全 200 回で下書きを再開**できました。

[MLX · GGUF · Apple Foundation Models](#モデルと精度) · [開発キット](#開発キット) · [ベンチマーク](#ベンチマーク) · [他のランタイムとの比較](#他のランタイムとの比較)

## クイックスタート

[テキストキットの ZIP](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip) と [SHA-256 ファイル](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256) を同じ新規フォルダに保存し、そこでターミナルを開きます。上から順に実行し、検証に失敗した場合は中止してください。**Gemma 3 270M IT（4 ビット）** が付属し、オフラインで会話できます。macOS の初回セキュリティ確認にはネット接続が必要な場合があります。

```sh
shasum -a 256 -c MicaRunKit-Text-0.19.0-arm64.zip.sha256
ditto -x -k MicaRunKit-Text-0.19.0-arm64.zip .
cd MicaRunKit-Text
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl plan chat
./micactl ask "日本語で短く挨拶してください。"
```

`plan` は重みを読み込まず、現在のメモリ予算を確認します。`ask` は専用のホストを起動し、1 回の応答で終了します。デスクトップアプリの起動や Python のインストールは不要です。

### 2 つのクライアントでモデルを共有する

展開した `MicaRunKit-Text` でターミナルを 2 つ開きます。**ターミナル 1** でホストを起動し、`Ready` を待ちます。接続ファイルには認証情報が含まれるため、自分だけが使うディレクトリで新しいパスを指定してください。

```sh
./micactl serve --connection "$HOME/.micarun-demo.json"
```

**ターミナル 2** から別々の CLI プロセスで質問し、ホストの状態を確認します。

```sh
host="$HOME/.micarun-demo.json"
./micactl --connect "$host" ask "惑星の名前を一つ教えて。"
./micactl --connect "$host" ask "衛星の名前を一つ教えて。"
./micactl --connect "$host" status
```

新規ライブラリでは `warm gemma3-270m-dwq` とワーカー数 1 を確認できます。ターミナル 1 で `release` と入力して待機中のモデルを解放し、`stop` でホストを終了して接続ファイルを削除します。ここではモデルの再利用を確認します。[割り込みテスト](docs/benchmarks.md#signed-text-kit)では複数のリクエストが重なります。

## 開発キット

| ダウンロード | キットの機能 | 必要に応じて追加 |
| --- | --- | --- |
| [**Text**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip) · 248 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Text-0.19.0-arm64.zip.sha256) | ストリーミングチャット、モデルの読み込み、共有スケジューラ、ジョブの保存 | MLX モデル、対応する GGUF ファイル |
| [**Speech**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip) · 249 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-Speech-0.19.0-arm64.zip.sha256) | Text の全機能、macOS の読み上げ、Whisper による文字起こし | 文字起こし用の Whisper の重み |
| [**Full**](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip) · 270 MB · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRunKit-0.19.0-arm64.zip.sha256) | Speech の全機能、ニューラル音声、Apple Vision による動画解析、字幕、動画生成 | Fish、VoxCPM2、Whisper、動画モデルの重み |

すべてのキットにエンジン、Swift SDK、`micactl`、Gemma、[サンプル](Examples/QuickStart/Sources/QuickStart/Example.swift)が含まれます。Swift 5.9 以降があれば、展開したキット内で次のコマンドを実行できます。

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "日本語で短く挨拶してください。"
```

[Swift への組み込み](docs/integration.md#embed-in-swift) · [別のアプリを招待](docs/integration.md#share-one-model) · [ジョブの保存と再開](docs/integration.md#saved-jobs) · [ソースからビルド](docs/integration.md#build-and-test)

## デスクトップアプリ

[署名・Apple 公証済みの DMG](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg) · [SHA-256](https://github.com/MicaHub/MicaRun/releases/download/v0.19.0/MicaRun-0.19.0-full-arm64.dmg.sha256)。MicaRun を「アプリケーション」にドラッグして開きます。モデルライブラリではモデルの読み込み、精度の比較、ダウンロード前のメモリ見積もりができます。文書検索と会議支援ツールもあります。

**アップデート**　v0.18 はアプリ内で更新できます。v0.17 以前では作業を保存して終了し、ライブラリを残したまま新しい DMG から手動でインストールしてください。v0.11 または v0.12 の[付属モデルをオフラインで移行](docs/updates.md)するには、先に旧アプリか DMG を保存しておきます。

## ローカル API

デスクトップアプリの「ローカル API」で API を有効にし、キーをコピーします。zsh または Bash で `read -rs MICARUN_API_KEY` だけを実行し、キーを貼り付けて Return を押します。アプリに表示されたポートを指定してください。

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"日本語で短く挨拶してください。"}],"max_tokens":48}'
```

回答は `choices[0].message.content` に入ります。この Mac だけで使える API は初期状態でオフです。有効にするたびに新しいキーが発行されます。[OpenAI 互換の範囲](docs/integration.md#local-http) · [音声と動画](docs/integration.md#speech-and-video)

## モデルと精度

| テキストエンジン | 利用できるモデル | 精度と再開 |
| --- | --- | --- |
| **MLX** | 付属の Gemma と互換性のある MLX ディレクトリ | 保存したテキストジョブを再開できます。対応モデルはローカル量子化や校正後の層別調整が可能です。 |
| **GGUF** · llama.cpp | 対応する単一または分割 GGUF ファイル | ファイル内の重み精度を維持し、KV の精度選択と保存済みジョブの再開に対応します。GGUF の再量子化には非対応です。 |
| **Apple Foundation Models** | Apple Intelligence が利用可能な macOS 26 以降のシステムモデル | リアルタイムの会話のみ。精度は macOS が管理します。 |

**v0.19 の新機能**　メモリに余裕がなくても同じコンテキストが 8 ビットで収まる場合、Auto は対応する MLX または GGUF の応答中に KV キャッシュを 16 ビットから 8 ビットに一度だけ切り替えられます。短い停止が生じ、その後の出力が変わることがあります。重みの精度は別設定です。手動で固定した KV 精度は変わりません。[仕組み](docs/integration.md#choose-a-text-engine)

<details>
<summary>合計がどちらも 6/24 でも、韓国語で KV16 を維持した理由</summary>

Qwen3 0.6B のローカルテストで、KV8 は日本語の正解が 1 問増え、韓国語の書き換え問題が 1 問不正解になりました。結果を受けて Auto は韓国語で KV8 を避けました。手動では引き続き選べます。[測定データ](docs/measurements/precision-1907.json)

<img src="docs/images/quality-19.ja.png" width="570" alt="4 言語別の精度比較で、韓国語の書き換えの低下を検出した画面。">

</details>

## ベンチマーク

Apple M3 Pro · 36 GiB · macOS 27.3。数値はすべて MicaRun の実測値です。[測定方法とデータ](docs/benchmarks.md)

| テスト | 結果 | 測定条件 |
| --- | --- | --- |
| [署名済み Text](docs/benchmarks.md#signed-text-kit) · 1907 | **800 リクエスト**、下書きを全 200 回再開。アイドル後のワーカー数は 0 | Gemma 3 270M IT で 20 分間、1 周につき 4 リクエスト |
| [GGUF の割り込み](docs/benchmarks.md#gguf-handoff) · v0.19 開発中 | 英語 **500 → 62 ms**、中国語 **521 → 63 ms** | Qwen3 0.6B の重みを再読み込みした場合と保持した場合の初回テキストまでの時間。各言語 3 回の中央値。 |
| [32K ウィンドウ](docs/benchmarks.md#memory-and-prefill) · v0.19 開発中 | MLX **4.62 → 3.51 GiB**、GGUF **3.72 → 2.08 GiB** | KV16 から KV8 に変更。ワーカーの観測ピークの 3 回の中央値。どちらも入力処理にかかる時間は増えました。 |
| [応答中の予算削減](docs/benchmarks.md#live-kv-switch) · 1905 → 1906 | 完了数 **0/12 → 12/12** | 8 ビットのキャッシュだけが収まるように予算を下げた条件で測定。 |

[モデル選び](docs/benchmarks.md#choosing-a-model) · [SSD でのプレフィックス再利用](docs/benchmarks.md#prefix-reuse) · [音声の遅延](docs/benchmarks.md#speech-and-foreground-work) · [再現手順](docs/benchmarks.md#reproduce-the-results)

## 他のランタイムとの比較

✅ 確認済み　◐ 別のバックエンドが必要　❌ 条件外　— 未確認　[基準と各プロジェクトの資料](docs/runtime-comparison.md)

| 機能 | **[MicaRun](docs/integration.md)** | Ollama | LM Studio | oMLX | llama.cpp | LocalAI | Lemonade |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **下書きを中断して質問に応答** | ✅ | — | — | — | — | — | — |
| **再起動後に回答の続きを生成** | ✅ | — | — | — | — | ✅ | ❌ |
| **生成中に層別の重み精度を調整** | ✅ | — | — | — | — | — | — |
| Swift で組み込み | ✅ | — | — | — | ✅ | — | — |
| 会話用の重みを同梱 | ✅ | ❌ | ❌ | ❌ | ❌ | — | — |
| 動画生成 | ✅ | — | — | — | — | ✅ | ✅ |
| 音声認識と合成 | ✅ | ✅ | — | ✅ | ✅ | ✅ | ✅ |
| 解放後に KV を再利用 | ✅ | ✅ | ❌ | ✅ | ✅ | ✅ | ✅ |
| アイドル時の自動解放 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Chat Completions API | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| GGUF テキスト | ✅ | ✅ | ✅ | ◐ | ✅ | ✅ | ✅ |

最初の 3 項目はそれぞれ生成中の下書き、保存済みのジョブ、校正済みの MLX 層が対象です。機能によっては追加の重みや特定の環境が必要です。ここでは機能を比較し、他製品の速度は測定していません。

## プライバシーと配布

- 推論はこの Mac 上で行います。モデルのダウンロードと更新の確認はネットワークを使います。API 経由で未導入のモデルが自動取得されることはありません。
- SSD プレフィックスキャッシュは初期状態でオフです。機密情報が含まれる場合があり、個別には暗号化されません。書き込み停止後も削除または期限切れまでファイルが残ります。[管理方法](docs/benchmarks.md#prefix-reuse)
- ソースは [Apache 2.0](LICENSE) です。再配布の前に [Gemma の規約](https://gemma.ai/resources/terms/)、[利用制限](https://gemma.ai/resources/prohibited-use/)、[第三者のライセンス](licenses/README.md)を確認してください。

## ドキュメント

[統合ガイド](docs/integration.md) · [測定結果](docs/benchmarks.md) · [リリースノート](https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0) · [開発への参加](CONTRIBUTING.md)

中国語の資料 · [Swift と CLI](docs/runtime-kit.md) · [HTTP API](docs/api.md) · [ビルド 1907](docs/v0.19.0.md) · [変更履歴](README.zh-CN.md#设计与版本)
