# MicaRun 软件更新

## 用户操作

正式版 v0.18 已使用 MicaHub 更新地址。更新到 [v0.19.0](https://github.com/MicaHub/MicaRun/releases/tag/v0.19.0) 时，可在设置中检查更新并按提示安装。先保存临时会话和未导出的内容。开发包通过 ZIP 单独分发，不随桌面应用更新。

**从旧版升级到 MicaHub 版**　v0.10 及更早版本没有更新器。v0.11 至 v0.17 的正式版会拒绝旧仓库 API 的重定向。请在[最新正式版](https://github.com/MicaHub/MicaRun/releases/latest)中确认版本号高于本机版本，再下载完整版 DMG。保存草稿和临时文件，退出 MicaRun，将新版拖入「应用程序」并替换旧版。无需删除资料库。v0.11 和 v0.12 的用户请先按[升级与恢复](#升级与恢复)保留原来的随包模型。

以下操作适用于使用 MicaHub 更新地址的完整版。

- 「设置 → 软件更新」显示本机版本、上次检查时间和可用的新版。默认开启自动检查，应用运行时每 24 小时检查一次。关闭开关后仍可通过「检查更新」或应用菜单手动检查。应用退出后没有常驻检查进程。
- 发布完整的正式版后，设置旁会显示「有更新」。可以先看版本说明，再点击「更新并重启」。只在确认后下载。请给完整 DMG 和解压后的应用留足空间。磁盘镜像内的应用应先拖入「应用程序」。
- 如果下载期间开始了推理、录音、播放或模型下载，安装会在重启前等待。任务完成并保存工作后，再按「安装并重启」。下载中可取消，安装就绪时也可取消。已同意且准备就绪的更新可能在用户自行退出时完成安装。
- 更新只替换应用包。v0.13.0 起随包模型改为 Gemma 3 270M IT。若希望继续离线使用旧包中的 Qwen3 0.6B 和 Whisper Base，请在升级前保留旧镜像或应用副本，按下文[导入旧版模型](#升级与恢复)。已经单独备份了模型目录的用户也可以沿用[目录迁移方法](v0.13-release.md)。用户下载或导入的模型、量化副本、精度选择、首页测速、默认模型、已保存的音色与授权、暂停的下载分块和本机耗时统计等数据按版本保存在 `~/Library/Application Support/MicaRun/`，升级不会清空该目录。系统偏好沿用 `app.micarun.desktop`。对话、未导出的音视频和临时 API 会话随退出结束。
- 多模型离线构建在应用包中带有额外权重。它默认关闭自动检查，使用相同类型的安装包手动覆盖更新。
- 检查失败不影响本地推理。网络失败或发布附件不齐时，在应用运行期间约一小时后重试。签名或文件验证失败时请重新检查更新，等待修复后再试。

## 升级与恢复

正式应用和预览应用使用不同的资料库。更新正式应用时，保留 `~/Library/Application Support/MicaRun/` 及原偏好域，预览版的内容继续留在原处。

1. v0.11 和 v0.12 将 Qwen3 0.6B 和 Whisper Base 放在应用包内。升级前请保留旧的完整安装镜像或应用副本，尤其是在断网环境中。旧版更新器替换应用包后无法从已经删除的包中提取权重。
2. 若旧权重还没进入模型库，双击旧 DMG，在新版的「模型库 → 从旧版应用导入…」选择镜像中的 MicaRun.app。程序只读取模型，核对旧包标识、版本、目标模型修订和哈希。核对完成后两款模型约占 499 MB。已有的同版本权重直接复用，同名不同内容时保留现有文件并提示。可退出后重试，镜像挂载期间无须运行旧程序。
3. 检查「本地对话」和「语音转写」中的默认模型。旧版下载或导入的其他权重、低位副本、偏好、音色与访问开关继续生效。按设备和版本计算的测速数据可能重测。
4. v0.13 的未完成任务可从「运行状态」查看。必须保留依赖的原始文件、权重、精度和修订。应用会等待手动恢复，无法验证的进度不会自动执行。退出前请另存尚未归档的草稿和结果。
5. v0.14 的「会议与文档」可选择本机保存，录音副本单独选择。普通 HTTP 请求仍随会话结束。显式提交到 `/v1/jobs` 的作业可以在「本地 API」管理。应用重开后本地 API 默认关闭，程序调用需使用本次启动的新密钥。
6. 升级至 v0.17 不会自动开启 SSD 对话缓存，也不会将已有会话转换成缓存。启用后，文件只供匹配的应用、模型版本、精度和输入前缀使用。更换版本时可能需要重新计算。关闭后可在「设置 → 本机缓存 → 清空缓存」移除已有文件。该操作不会删除模型、音色、作业和设置。

### 断网复验

在测试 Mac 的源码目录中，将 `engine` 指向新版应用的运行环境，将 `old` 指向已挂载的旧应用。可直接使用安装包里的 Python。测试生成语音样本，使用独立的临时资料库，禁止子进程发起 IP 连接，并检查新旧文件、首字、语音识别与进程退出。需要本机已有 Samantha 系统声音。

```sh
engine="/Applications/MicaRun.app/Contents/Resources/engine"
old="/Volumes/旧版镜像/MicaRun.app"
"$engine/python/bin/python3.13" -I -B tools/upgrade_smoke.py \
  --engine "$engine" --source "$old" --offline --out upgrade-check.json
```

报告中 `mode=hardware` 对应当前 Mac。添加 `--limits` 可额外运行低于本机容量的 8 和 16 GiB 调度预算，报告标为 `mode=policy`。这只约束调度器看到的内存，无法复现其他机器的带宽、交换或系统行为。系统版本、芯片和实际物理内存始终取自当前 Mac。报告不含主机名、用户路径或音频内容。

## 网络与验证

`app/UpdateCatalog.swift` 从 [GitHub Releases 的最新正式版接口](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)查询 [MicaHub/MicaRun](https://github.com/MicaHub/MicaRun/releases/latest)。检查使用临时会话，无登录凭据、Cookie 或遥测。GitHub 会收到网络连接所需的信息，如 IP 地址。请求不携带对话、模型清单、硬件测量或本地路径。上次的成功查询时间、版本和包大小保存在本机偏好中。

`app/AppUpdates.swift` 仅在用户确认后让 [Sparkle](https://sparkle-project.org/documentation/) 访问指定标签下的 `appcast.xml` 和 DMG。发布标签须为 `vX.Y.Z`，三个分量均按数值比较。忽略草稿和预发布，不安装同版或旧版。只接受固定仓库中对应版本的完整附件。更新清单和 DMG 分别用同一个 Sparkle 密钥签名，清单还要匹配应用标识、目标版本、递增构建号、URL 和文件大小。签名失败不会随时间失效。包签名和 Apple 公证是额外的发布检查。

重启前，原生层检查播放、录音和系统面板。控制器在同一把调度锁下检查运行、排队和下载状态，再暂时停止接收新任务。校验超时或任务繁忙时，应用保留当前窗口，允许稍后再试。

## 维护者发布流程

1. 同步修改 `app/Info.plist` 的 `CFBundleShortVersionString` 和 `runtime/micarun/__init__.py` 的 `VERSION`。同时增加整数 `CFBundleVersion`，例如 0.12.0 为 1200。保留 Bundle ID、数据目录和 Sparkle 公钥。检查 GitHub 标签与应用版本一致。
2. 在 Apple Silicon Mac 上准备好构建依赖和内置模型，使用有 Developer ID Application 的登录钥匙串。Apple 公证使用 `notarytool` 的 `MicaRun-Notary` 配置。更新签名使用钥匙串账号 `app.micarun.desktop.updates`。私钥、证书导出文件、凭据和公证日志都不入库。保管好更新私钥的独立安全备份。换机时应先恢复已有密钥。详细说明见 [Apple 公证](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)和 [Sparkle 发布文档](https://sparkle-project.org/documentation/publishing/)。
3. 在干净的本地提交上运行以下命令。签名命令会重新编译完整版，依次签名内置引擎、更新助手、框架、应用和 DMG，并从只读镜像复测。只有 `submit` 会将安装包提交给 Apple。没有命令会自动向 GitHub 发布。

```sh
make deps
make release-check
make update-ui-test
make release-sign
# 将 job-XXXXXXXX 换成上一步输出的本地任务名
python3 -B -u tools/release.py submit --job job-XXXXXXXX
# 已取得提交编号后如有中断，可单独运行以下命令续办，避免再次上传
# python3 -B -u tools/release.py resume --job job-XXXXXXXX
python3 -B tools/release.py verify
```

4. 确认 Apple 接受了同一份文件、票据已装订、Gatekeeper 接受镜像和应用。工具随后对最终 DMG 签名，生成清单并单独签名，最后复验两个签名。保留 `.build/releases/` 的本地回执。已有同版本产物不会被静默覆盖。
5. 得到公开发布授权后，在 GitHub 创建对应标签的草稿。将 `dist/notarized/X.Y.Z/` 中的三个文件原样上传。确认附件齐全后发布为 Latest 正式版。不要改名、重新压缩或编辑清单。出现问题时用更高的版本号和构建号发布修复。

如果 `notarytool` 提示找不到 `MicaRun-Notary`，请在本机终端运行 `xcrun notarytool store-credentials MicaRun-Notary`，按 Apple 提示输入开发者账号、Team ID 和 [App 专用密码](https://support.apple.com/zh-cn/102654)。请勿在终端命令参数、Git 或聊天中填写密码。配置完成后运行 `make release-check`。若已取得 Apple 提交编号，使用 `resume` 继续。

| 附件 | 用途 |
| --- | --- |
| `MicaRun-X.Y.Z-full-arm64.dmg` | 已签名、公证和装订的完整安装包 |
| `MicaRun-X.Y.Z-full-arm64.dmg.sha256` | 手动下载后校验文件 |
| `appcast.xml` | 包含该版安装包签名的已签名清单 |

## 复验

`make update-test` 会在临时目录、随机回环端口和独立应用标识下运行真实的 Sparkle 下载与安装，使用一次性测试密钥。测试覆盖版本比较、缺失和重复附件、错误 Bundle ID、大小不符、清单和 DMG 篡改、取消、忙时等待和重启后的偏好。无需访问发布密钥或创建 GitHub 测试版。

`make update-ui-test` 使用隔离的资料库和模拟的新版信息。可加 `MICARUN_TEST_GITHUB=1` 实际查询公开版。若本机有两版应用与可选的 8 位权重，可运行以下复验。全过程使用临时资料库，无需改动用户数据。

```sh
python3 -B tools/upgrade_data.py --old /path/to/old/MicaRun.app \
  --new /path/to/new/MicaRun.app --model /path/to/qwen3-06-8bit
```
