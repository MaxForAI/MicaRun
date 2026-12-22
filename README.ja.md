<p align="center">
  <img src="app/web/mark.svg" width="64" height="64" alt="">
</p>

<h1 align="center">MicaRun</h1>

<p align="center">
  <strong>Apple シリコン向けのローカル AI ランタイム（オープンソース）</strong><br>
  テキスト、音声、動画の処理を Mac アプリに組み込み、Swift、CLI、ローカル HTTP API から呼び出せます。
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <strong>日本語</strong> · <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg"><strong>Mac 版を入手</strong></a> ·
  <a href="#クイックスタート">使い方</a> ·
  <a href="#開発キット">開発キット</a> ·
  <a href="#ベンチマーク">ベンチマーク</a> ·
  <a href="#他のランタイムとの比較">比較</a>
</p>

<p align="center">
  <a href="https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0">v0.18.0</a> · macOS 14+ · Apple silicon ·
  <a href="LICENSE">Apache 2.0</a> ·
  <a href="https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg.sha256">SHA-256</a>
</p>

**2 つのアプリで、メモリに読み込んだ 1 つのモデルを共有できます。** たとえば、文章作成アプリが下書きを生成している途中で音声アシスタントに話しかけると、MicaRun は下書きを一時停止して質問に答え、その後で続きを生成します。一定時間使われなかったモデルはメモリから解放されます。

**MicaRunKit** はデスクトップアプリを起動せずに使えます。初期状態ではアプリごとに独立して動作し、ホストが招待したクライアントだけがモデル、待ち行列、メモリ予算を共有します。**デスクトップ版**にはモデル管理、文書検索、会議メモの機能もあります。

**[v0.18.0 の新機能](https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0)** · 用途別の開発キットをダウンロードできるようになりました。実行前に必要なリソースを確認でき、保存したテキスト、音声、動画のジョブはアプリの再起動後にも再開できます。

## クイックスタート

[デスクトップ版](#デスクトップ版を使う) · [コマンドライン](#gui-を使わずに実行する) · [ローカル API](#ローカル-api-を呼び出す) · [Swift への組み込み](docs/integration.md#embed-in-swift)

### デスクトップ版を使う

1. [署名・公証済みの DMG](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRun-0.18.0-full-arm64.dmg) を開き、MicaRun を「アプリケーション」にドラッグして起動します。すでにインストール済みの場合は「設定」→「ソフトウェアアップデート」から更新できます。
2. 「こんにちは」と入力してみてください。同梱モデルは **Gemma 3 270M IT（4 ビット）** のみです。最初の会話には、アカウントの作成、Python のインストール、モデルの追加ダウンロードは不要です。
3. 「モデルライブラリ」で別のモデルを追加できます。文章作成には、メモリに余裕があれば Qwen3 4B Instruct をお試しください。

### GUI を使わずに実行する

[MicaRunKit-Text](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip) と [SHA-256 チェックサム](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip.sha256) をダウンロードします。ZIP を展開し、`micactl` が入ったフォルダにターミナルで移動して、次のコマンドを実行します。初回起動時は、macOS が公証情報を確認するためにインターネット接続を求める場合があります。

```sh
shasum -a 256 --quiet -c MANIFEST.sha256
./micactl status
./micactl plan chat --persistent
./micactl ask "日本語で短く挨拶してください。"
```

新規のデータフォルダでは `status` に `0 workers` と表示されます。`plan` は重みを読み込まずにモデルとメモリの状態を確認します。`ask` を実行すると、初めて Gemma が読み込まれます。複数のリクエストで同じプロセスを使うには、[`serve` と `--connect`](docs/integration.md#share-one-model) を組み合わせるか、`./micactl ask --jsonl` に独立した質問を 1 行ずつ渡します。

### ローカル API を呼び出す

デスクトップ版は OpenAI 互換 API の一部をサポートしています。「ローカルAPI」で「APIをオンにする」を選び、「キーをコピー」をクリックします。zsh または Bash で `read -rs MICARUN_API_KEY` を単独で実行し、キーを貼り付けて Return キーを押します。ポートが `11439` と異なる場合は、アプリに表示された番号に置き換えてください。

```sh
curl -fsS http://127.0.0.1:11439/v1/chat/completions \
  -H "Authorization: Bearer $MICARUN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"gemma3-270m-dwq","messages":[{"role":"user","content":"日本語で短く挨拶してください。"}],"max_tokens":48}'
```

回答は `choices[0].message.content` に入ります。API は初期状態ではオフで、この Mac からの接続だけを受け付けます。有効にするたびに新しいキーが発行されます。

[ストリーミング](docs/integration.md#local-http) · [音声と動画](docs/integration.md#speech-and-video) · [ジョブの保存と再開](docs/integration.md#saved-jobs)（英語）

## 開発キット

各 ZIP にはエンジン、Swift SDK、`micactl`、Gemma、[Swift のサンプル](Examples/QuickStart/Sources/QuickStart/Example.swift) が含まれます。用途に合うキットを 1 つ選んでください。

| ダウンロード | 使える機能 | 必要に応じて追加 |
| --- | --- | --- |
| [Text](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip) · [SHA-256](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Text-0.18.0-arm64.zip.sha256) | ストリーミング対話、モデル選択、ローカル量子化、スケジューリング、ジョブ保存 | 他の MLX テキストモデル |
| [Speech](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip) · [SHA-256](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-Speech-0.18.0-arm64.zip.sha256) | Text の全機能、macOS の読み上げ、Whisper による文字起こし | Whisper の重み |
| [Full](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip) · [SHA-256](https://github.com/MaxForAI/MicaRun/releases/download/v0.18.0/MicaRunKit-0.18.0-arm64.zip.sha256) | Speech の全機能、ニューラル音声合成、Apple Vision による動画解析、字幕、動画生成 | Fish、VoxCPM2、Whisper、FastMetal、FastWan などの重み |

Swift 5.9 以降を使い、展開したキットのルートで次のコマンドを実行します。ビルド結果はキットの外に保存されます。

```sh
swift run --package-path Examples/QuickStart --scratch-path ../MicaRunExampleBuild \
  -c release QuickStart "$PWD/engine" "こんにちは"
```

[アプリへの組み込み](docs/integration.md#embed-in-swift) · [ソースからビルド](docs/integration.md#build-and-test) · [リリース一覧](https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0)

## 仕組み

![Swift アプリ、CLI、HTTP クライアントから同じホストに接続し、メモリとタスクを管理する構成](docs/images/runtime-host.ja.svg)

精度は固定するか、**Auto** でインストール済みの候補から選べます。対応モデルではメモリが逼迫すると一部の層の精度を下げられます。ローカル量子化では元の重みを残し、別のコピーを作成します。メモリ予算はスケジューラが実行可否を判断するための目安で、macOS 全体の使用量はこれを超えることがあります。

Full キットでは `./micactl plan video --persistent` で動画解析ジョブの実行可否を確認できます。字幕も必要なら `--audio` を付けます。リソースの状態はジョブを送信する時点で再確認されます。

## ベンチマーク

測定には **Apple M3 Pro、ユニファイドメモリ 36 GiB** の Mac を 1 台使用しました。[測定方法と全データ](docs/benchmarks.md)（英語）

### 生成を中断した直後の待ち時間

最初のクライアントが生成を止めた直後に、別のクライアントから短い質問を送信しました。HTTP 切断とデスクトップ版での停止を合わせた 24 回のうち、v0.17.0 では全 24 回でモデルの再読み込みが発生しました。v0.18.0 の初期テスト版とビルド 1802 の再試験では、どちらも 0 回でした。

| ビルド 1802・英語 | HTTP 切断後 | デスクトップ版での停止後 |
| --- | ---: | ---: |
| Gemma 3 270M IT | 46.88 ms | 27.73 ms |
| Qwen3 4B Instruct | 174.63 ms | 140.60 ms |

各値は 2 番目のクライアントが最初のテキストを受け取るまでの時間です。条件別に 3 回測定し、中央値を示しています。[英語と中国語の測定結果](docs/benchmarks.md#interruption-and-recovery) · [ビルド 1802 の生データ](docs/measurements/runtime-18-1802.json)

### 同じプロンプトの冒頭を再利用した場合

![Qwen3 4B の先頭 512 トークンを再利用した場合としなかった場合の初回応答時間](docs/images/prefix-latency.ja.svg)

v0.17 の Qwen3 4B Instruct（4 ビット）では、モデル常駐時に英語の入力の先頭 512 トークンを再利用すると、待ち時間の中央値が **1,697.7 ms から 938.3 ms** に短縮されました。SSD キャッシュがヒットしても、モデルをアンロードした後は重みを読み直します。Gemma 270M の英語テストでは 1,468.6 ms から 1,501.7 ms に増えました。[全条件の比較](docs/benchmarks.md#prefix-reuse)

| 項目 | 結果 |
| --- | --- |
| [モデル共有・v0.16](docs/benchmarks.md#sharing-a-worker) | 2 クライアントのワーカーの合計メモリが 1,295 MiB から 644.6 MiB に減少 |
| [20 分間の連続試験・v0.17](docs/benchmarks.md#mixed-traffic) | 800 件のリクエストと 200 回のバックグラウンド処理の再開を確認。アイドル後のワーカーは 0 |
| [音声応答・v0.17](docs/benchmarks.md#speech-and-foreground-work) | 英語で最初のテキストが 129 ms、最初の PCM データが 237 ms |
| [モデル比較・v0.14](docs/benchmarks.md#choosing-a-model) | 英語の生成速度は Qwen3 4B が 42.28 tok/s、8B が 24.53 tok/s。4 言語の短い課題ではどちらも 20 問中 16 問に合格 |

## 他のランタイムとの比較

各プロジェクトの公式ドキュメントをもとに、主な使い方とリソース管理を比較しています。上の性能測定は MicaRun のみを対象としています。

| ランタイム | 主な使い方 | スケジューリングとメモリ管理 |
| --- | --- | --- |
| **[MicaRun](docs/integration.md)** | テキスト、音声、動画処理を Swift アプリに組み込むか、ローカル API から呼び出す | 招待によるモデル共有、対話処理の優先、アイドル時の解放 |
| [Ollama](https://docs.ollama.com/cli) | ターミナルやスクリプトから [チャット API](https://docs.ollama.com/api/chat) を使う | [並列リクエストとリクエスト単位の `keep_alive`](https://docs.ollama.com/faq) |
| [LM Studio](https://lmstudio.ai/docs/app) | GUI で GGUF や MLX を試す。`llmster` で [SDK や HTTP](https://lmstudio.ai/docs/developer) から利用する | [オンデマンド読み込み、アイドル時間の設定、自動解放](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) |
| [oMLX](https://github.com/jundot/omlx) | Mac のメニューバーから長いプロンプトを繰り返し処理するサーバーを管理 | [連続バッチ処理](https://github.com/jundot/omlx#continuous-batching)、RAM と SSD の階層型 KV キャッシュ |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | C/C++ ライブラリで GGUF を実行するか、HTTP サーバーを起動する | [並列デコードと連続バッチ処理](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) |
| [LocalAI](https://localai.io/) | テキスト、画像、音声、動画のバックエンドを 1 つの API で提供 | [アイドル監視、モデルの解放、メモリ管理](https://localai.io/docs/administration/runtime-settings/index.html) |
| [Lemonade](https://github.com/lemonade-sdk/lemonade) | 複数のハードウェア環境でテキスト、画像、音声サービスを提供 | [種類別に常駐モデル数を制限し、最後の使用から最も時間がたったモデルを解放](https://lemonade-server.ai/docs/guide/configuration/multi-model/) |

## プライバシーと配布

- 推論は Mac 上で行われます。モデルのダウンロードと更新の確認にはネットワークを使用します。ローカル API が未インストールのモデルを自動でダウンロードすることはありません。
- SSD のプレフィックスキャッシュは初期状態ではオフです。機密情報を含む可能性があり、個別には暗号化されません。上限は 24 件、合計 512 MiB、有効期間は 24 時間です。書き込みを停止しても既存データは削除または期限切れまで残ります。
- ソースコードには [Apache 2.0](LICENSE) が適用されます。同梱の Gemma の重みには別途 [利用規約](https://gemma.ai/resources/terms/) と [利用制限](https://gemma.ai/resources/prohibited-use/) があります。再配布前に [サードパーティーのライセンス](licenses/README.md) をご確認ください。

## ドキュメント

[開発者ガイド（英語）](docs/integration.md) · [測定結果（英語）](docs/benchmarks.md) · [HTTP API（中国語）](docs/api.md) · [更新と移行（中国語）](docs/updates.md) · [リリース](https://github.com/MaxForAI/MicaRun/releases/tag/v0.18.0) · [コントリビュート](CONTRIBUTING.md)
