# 憨批点歌机 / Live Jukebox

[![CI](https://github.com/Axcxz1/hanpi-live-jukebox/actions/workflows/ci.yml/badge.svg)](https://github.com/Axcxz1/hanpi-live-jukebox/actions/workflows/ci.yml)
[![License MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11 / 3.12](https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776ab.svg)](requirements.txt)

**让 B 站观众发弹幕点歌。** 当前曲目结束后，点歌机在网易云音乐里插播观众点的歌，队列播完再回到背景歌单。主播可以设置礼物插队、管理待播歌曲，在 OBS 里展示当前进度和接下来的歌。

**[下载 Windows 64 位便携版](https://github.com/Axcxz1/hanpi-live-jukebox/releases/latest)** · [使用说明](使用说明.txt) · [版本记录](CHANGELOG.md) · [反馈问题](https://github.com/Axcxz1/hanpi-live-jukebox/issues)

作者 [**B站UP 一个憨批_**](https://space.bilibili.com/3690970075891954) ｜ 配套项目 [憨批排队机](https://github.com/Axcxz1/hanpi-live-queue)

## 快速开始

从 [Releases](https://github.com/Axcxz1/hanpi-live-jukebox/releases/latest) 下载以 **`-win64.zip`** 结尾的文件，完整解压到单独的可写文件夹。便携包自带 Python。GitHub 提供的 `Source code` 压缩包只含源码。

**2026 年 12 月 16 日更新，版本号仍为 `v0.1.5`。** 请重新下载便携包。旧版在网易云已经启动后仍可能提示「检查连接或令牌」，本次修复了重复保存路径导致的误报。

已有用户请先关闭点歌机和彩排，备份原目录。将「憨批点歌机」文件夹内的文件覆盖到原程序目录，保留原来的配置和数据库。使用桌面快捷方式的用户请将其指向 `启动憨批点歌机.vbs`。若原目录无法写入，请按[使用说明](使用说明.txt)迁移到可写目录。

| 想做什么 | 双击哪个文件 | 接下来怎么做 |
| --- | --- | --- |
| 先试一轮点歌 | `启动离线彩排.vbs` | 点「模拟点歌」→「发送模拟事件」，回到工作台点「播放最后 5 秒」。模拟播放无声，不连接 B 站或网易云。 |
| 正式接收弹幕 | `启动憨批点歌机.vbs` | 配置网易云音乐与直播间，在「接歌规则」中设置门槛和冷却时间。 |

1. **准备音乐。** 从系统托盘退出网易云音乐，打开点歌机「连接设置」→「网易云音乐」→「调试启动」。登录后播放普通在线歌单，推荐列表循环。当前适配 Windows 客户端 `3.1.41.205564`，其他版本的控制接口可能不同。
2. **连接 B 站。** 填写开放平台应用信息和身份码，或填写房间号并扫码确认，然后点「保存并连接」。已有排队机的用户可按下方说明导入。
3. **接收点歌。** 观众发送 `点歌 歌名 歌手`、`点歌 数字ID` 或 `取消点歌`。默认每人最多两首，冷却 60 秒，单次付费 10 元可以插队。开启房管控制后支持 `切歌`、`删歌 2`、`暂停点歌` 和 `恢复点歌`。
4. **添加 OBS 挂件。** 预览并应用样式，复制只读地址到 OBS 浏览器源，建议尺寸 `540 × 680`。如果习惯先开 OBS，可使用自愈引导地址。管理页链接请自己保管。

### 网易云打开后仍无法连接

- 显示「尚未就绪」时，等待网易云加载完成，点歌机会自动重试。显示「前端未识别」时，请核对网易云 Windows 客户端版本。目前验证过的版本是 `3.1.41.205564`。
- 显示「新路径未保存」时，启动请求已发出。检查点歌机文件夹是否可写、`config.json` 是否只读或正被占用。建议将程序放在聊天软件接收目录之外。
- 需要反馈时，保持客户端打开，双击 `排查网易云连接.vbs`。检查同目录下新生成的 `点歌机连接诊断-日期-时间.txt`，只发送这份报告即可。报告包含客户端版本、前端标识、播放状态检查结果和筛选过的错误摘要。
- 工具只检查本机默认调试端口，手动改过端口时此项结果可能不适用。工具不会打开调试端口、读取配置或账号凭据、控制播放或上传数据。

### 已经在用憨批排队机

请把两个程序放在不同的文件夹。它们可以分别启动和关闭，各自保存队列、端口和管理令牌。

- **排队机 v1.1.5** 用户可在点歌机的「连接设置」点「导入旧版排队机配置」，输入排队机 `config.json` 的完整路径。若相邻目录名为 `live-queue`，可留空使用默认路径。
- **使用共享认证档案** 的用户可点「从共享档案同步」。两款工具各自连接直播间，平台是否允许同时连接取决于接入方式和账号状态。

> 分享时请发送 [发布页](https://github.com/Axcxz1/hanpi-live-jukebox/releases/latest) 或原始 ZIP。配置和共享档案含有明文登录信息。请勿公开运行过的目录、数据库、管理页链接、二维码或调试端口。

## 效果预览

以下画面来自 Windows 便携版，歌曲、昵称和礼物均使用模拟数据。

![播放工作台显示当前歌曲、可拖动的进度条、礼物优先的插播队列和最近播放记录](docs/images/workbench.png)

| OBS · 毛玻璃 | OBS · 星光 |
| :---: | :---: |
| ![毛玻璃主题](docs/images/obs-glass.png) | ![星光主题](docs/images/obs-star.png) |
| **OBS · 黑金** | **OBS · 赛博** |
| ![黑金主题](docs/images/obs-gold.png) | ![赛博主题](docs/images/obs-cyber.png) |

## 关闭点歌机

点击控制台右上角的「关闭点歌机」。看到「点歌机已关闭」后，直接关掉网页即可。彩排页的「关闭彩排」只停止彩排实例。排队机和网易云可继续运行。若正在插播，建议先等歌曲播完，让程序清理临时曲目。

停机前直接关页、刷新或跳转时，控制台会请求浏览器弹出离开确认。浏览器决定弹窗文案，未与页面交互时可能不显示。直接离开页面会保留后台服务。重新双击启动脚本可打开现有控制台，也可以双击「停止憨批点歌机.vbs」退出。OBS 挂件保持只读，无关页提示。

## 调整播放进度

在「播放工作台」点击或拖动正在播放的歌曲进度条。拖动时预览目标时间，松开后跳转，聚焦进度条后用左右方向键可微调 1 秒。网易云、模拟播放和离线彩排均支持。拖动期间如果切歌、切换播放器或断开连接，本次操作会取消。OBS 挂件只显示实际播放进度。

管理端调用 `POST /api/admin/seek` 时传入管理快照中的 `seek_id` 和整数 `position_ms`。位置从 0 开始且需小于歌曲时长。过期的播放标识返回 HTTP 409。

## 离线彩排

双击「启动离线彩排.vbs」或执行 `python app.py --rehearsal`。点「模拟点歌」，保留默认弹幕并点「发送模拟事件」。回到「播放工作台」，点「播放最后 5 秒」观察自动插播。再次快进可检查清理和背景歌单续播。模拟播放器无声，OBS 挂件带有彩排标记。点「关闭彩排」、双击「停止离线彩排.vbs」或执行 `python app.py --rehearsal --stop` 退出。

彩排在配置所在目录的 `rehearsal/` 子目录中独立保存端口、令牌、日志和模拟数据库。它可与正式实例同时运行，固定使用离线事件和模拟播放，禁用认证档案读写、扫码、迁移和网易云控制。彩排中的队列、规则与 OBS 样式只在彩排中生效。

## 从源码运行

项目使用 Python、FastAPI、SQLite 和本地 Vue。安装 Python 3.11 或 3.12 后，在项目目录打开 PowerShell。以下示例先启动独立的离线彩排。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe app.py --rehearsal
```

如果使用 Python 3.11，把第一行的 `-3.12` 改为 `-3.11`。正式运行时去掉 `--rehearsal`。真实音乐由已登录的网易云桌面客户端播放。

正式环境使用单进程，默认监听 `127.0.0.1:8010`。每次启动优先使用已保存的端口，遇占用依次尝试 8010 至 8109，仍无可用端口时交由系统分配。实际端口会写回 `config.json` 和 `live-jukebox.log`。端口变化后请重新复制 OBS 地址。`LIVE_JUKEBOX_CONFIG` 可以指定独立配置。模拟播放器有独立队列和规则库。

正式入口仍允许手动切换播放器。网易云模式下发送模拟事件需要逐次确认。调用 `POST /api/admin/simulate` 时，`target_player` 默认为 `mock`，确需控制真实播放器时显式指定 `netease`。目标与当前播放器不一致时返回 HTTP 409，不入队也不执行切歌。

## 播放约定

CDP 桥只接受本机指定端口和 orpheus 应用页。探针针对 3.1.41.205564、前端 83304b1。客户端升级后如遇拒绝操作，应重新运行只读探针核对接口。bridge.js 仅调用实际观测过的客户端方法，不取出音频、Cookie 或播放地址。VIP、灰歌和未购买专辑依据会话详情及完整播放结果校验。若返回试听标志或实际时长明显不足则拒绝。

SQLite 是请求顺序的依据。播放器中同时至多有正在播放的临时歌曲和一首预置歌曲。移除前核对标记、当前曲目、原列表与唯一 ID。原有同曲由游标接管，到切换点直接播放，结束后回到记录的下一首。直接删除无效时对相同快照仅过滤标记条目。列表发生外部改动会放弃旧游标，优先避免误删。普通列表循环最可靠。受客户端自动切换和轮询影响，同曲、临界请求等回退场景不能保证音频零间隙。关闭服务时无法继续自动清理。

## B 站共享认证 v1

共享路径为 %LOCALAPPDATA%\HanpiLive\bilibili_auth.json，可设置 HANPI_SHARED_AUTH_PATH。仅共享开放平台四个认证字段和网页房间号、sessdata、buvid3、uid。档案由跨进程锁、同目录临时文件替换、Windows 当前 SID 独占 ACL 保护。凭据仍为本机明文。两边有各自的管理令牌、只读令牌、端口、数据库和长连接，退出只关闭自己创建的会话。明确选择离线模式时保留离线状态，可随时手动同步。旧版从相邻 live-queue/config.json 读取。请勿在联网环境使用不受信任的共享路径。

正式模式仅在默认配置和默认共享路径下自动尝试迁移相邻排队机配置。开发联测时请同时指定临时的 `LIVE_JUKEBOX_CONFIG` 和 `HANPI_SHARED_AUTH_PATH`，并将播放器设为 `mock`。只练习点歌可直接用离线彩排。

## 验证与打包

在已安装开发依赖的虚拟环境中运行以下命令。[GitHub Actions](.github/workflows/ci.yml) 在 Windows 上分别使用 Python 3.11 和 3.12 运行测试，JavaScript 测试使用 Node.js 24。

```powershell
python -m pytest -q
node --test tests/test_common_js.cjs tests/test_admin_js.cjs tests/test_bridge_js.cjs tests/test_connection_js.cjs
```

打包脚本会校验官方 Python 3.12.10 嵌入包、下载二进制依赖，生成 ZIP 和 SHA256 校验文件。也可将 `HANPI_PORTABLE_DEPS` 指向已校验的排队机 v1.1.5 便携包，仅复用其中的依赖目录。

```powershell
python scripts/build_portable.py
python scripts/verify_portable.py dist/hanpi-live-jukebox-v0.1.5-win64.zip
python scripts/verify_port_conflict.py dist/hanpi-live-jukebox-v0.1.5-win64.zip
```

- **双程序联测**需要支持共享认证的排队机便携包。将两个 ZIP 的实际路径依次传给 `python scripts/verify_pair.py`，先排队机，后点歌机。脚本用模拟数据验证双向认证、同一批弹幕和礼物的处理、重复礼物去重及单端关停。真实登录和平台并发策略仍需实网验证。
- **真实播放测试**使用 `python scripts/verify_live.py --real`，会临时切换播放并尝试恢复。需要 Chrome 或 Edge、已登录且开启本机调试端口 9222 的网易云客户端，以及两首可播放且不在原列表的测试短曲。请避开直播时段。

## 许可证

项目采用 [MIT 许可证](LICENSE)。保留排队机适配器、便携构建与 [Vue](https://github.com/vuejs/core/blob/v3.5.13/LICENSE) 的原许可证。播放驱动为本项目自研。
