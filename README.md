# 直播点歌机 / Live Jukebox

作者 [B站UP 一个憨批_](https://space.bilibili.com/3690970075891954)

Windows 单机应用，使用 Python、FastAPI、SQLite 和本地 Vue。真实音乐由已登录的网易云桌面客户端播放。操作步骤见《使用说明.txt》。

## 关闭点歌机

点击控制台右上角的「关闭点歌机」。看到「点歌机已关闭」后，直接关掉网页即可。彩排页的「关闭彩排」只停止彩排实例。排队机和网易云可继续运行。若正在插播，建议先等歌曲播完，让程序清理临时曲目。

停机前直接关页、刷新或跳转时，控制台会请求浏览器弹出离开确认。浏览器决定弹窗文案，未与页面交互时可能不显示。直接离开页面会保留后台服务。重新双击启动脚本可打开现有控制台，仍可用原停止脚本退出。OBS 挂件保持只读，无关页提示。

## 调整播放进度

在「播放工作台」点击或拖动正在播放的歌曲进度条。拖动时预览目标时间，松开后跳转，聚焦进度条后用左右方向键可微调 1 秒。网易云、模拟播放和离线彩排均支持。拖动期间如果切歌、切换播放器或断开连接，本次操作会取消。OBS 挂件只显示实际播放进度。

管理端调用 `POST /api/admin/seek` 时传入管理快照中的 `seek_id` 和整数 `position_ms`。位置从 0 开始且需小于歌曲时长。过期的播放标识返回 HTTP 409。

## 离线彩排

双击「启动离线彩排.vbs」或执行 `python app.py --rehearsal`。点「模拟点歌」，保留默认弹幕并点「发送模拟事件」。回到「播放工作台」，点「播放最后 5 秒」观察自动插播。再次快进可检查清理和背景歌单续播。模拟播放器无声，OBS 挂件带有彩排标记。点「关闭彩排」、双击「停止离线彩排.vbs」或执行 `python app.py --rehearsal --stop` 退出。

彩排在配置所在目录的 `rehearsal/` 子目录中独立保存端口、令牌、日志和模拟数据库。它可与正式实例同时运行，固定使用离线事件和模拟播放，禁用认证档案读写、扫码、迁移和网易云控制。彩排中的队列、规则与 OBS 样式只在彩排中生效。

## 运行

使用 Python 3.11 或 3.12 建立虚拟环境并安装 requirements-dev.txt，执行 python app.py。生产使用单进程。默认 127.0.0.1:8010，每次启动优先使用已保存的端口，遇占用依次尝试 8010 至 8109，仍无可用端口时交由系统分配。实际端口会写回 config.json 和 live-jukebox.log。端口变化后请重新复制 OBS 地址。LIVE_JUKEBOX_CONFIG 可以指定独立配置。模拟播放器有独立队列和规则库。

正式入口仍允许手动切换播放器。网易云模式下发送模拟事件需要逐次确认。调用 `POST /api/admin/simulate` 时，`target_player` 默认为 `mock`，确需控制真实播放器时显式指定 `netease`。目标与当前播放器不一致时返回 HTTP 409，不入队也不执行切歌。

## 播放约定

CDP 桥只接受本机指定端口和 orpheus 应用页。探针针对 3.1.41.205564、前端 83304b1。客户端升级后如遇拒绝操作，应重新运行只读探针核对接口。bridge.js 仅调用实际观测过的客户端方法，不取出音频、Cookie 或播放地址。VIP、灰歌和未购买专辑依据会话详情及完整播放结果校验。若返回试听标志或实际时长明显不足则拒绝。

SQLite 是请求顺序的依据。播放器中同时至多有正在播放的临时歌曲和一首预置歌曲。移除前核对标记、当前曲目、原列表与唯一 ID。原有同曲由游标接管，到切换点直接播放，结束后回到记录的下一首。直接删除无效时对相同快照仅过滤标记条目。列表发生外部改动会放弃旧游标，优先避免误删。普通列表循环最可靠。受客户端自动切换和轮询影响，同曲、临界请求等回退场景不能保证音频零间隙。关闭服务时无法继续自动清理。

## B 站共享认证 v1

共享路径为 %LOCALAPPDATA%\HanpiLive\bilibili_auth.json，可设置 HANPI_SHARED_AUTH_PATH。仅共享开放平台四个认证字段和网页房间号、sessdata、buvid3、uid。档案由跨进程锁、同目录临时文件替换、Windows 当前 SID 独占 ACL 保护。凭据仍为本机明文。两边有各自的管理令牌、只读令牌、端口、数据库和长连接，退出只关闭自己创建的会话。明确选择离线模式时保留离线状态，可随时手动同步。旧版从相邻 live-queue/config.json 读取。请勿在联网环境使用不受信任的共享路径。

正式模式仅在默认配置和默认共享路径下自动尝试迁移相邻排队机配置。开发联测时请同时指定临时的 `LIVE_JUKEBOX_CONFIG` 和 `HANPI_SHARED_AUTH_PATH`，并将播放器设为 `mock`。只练习点歌可直接用离线彩排。

## 验证与打包

- python -m pytest -q
- node --test tests/test_common_js.cjs tests/test_admin_js.cjs tests/test_bridge_js.cjs
- python scripts/verify_live.py --real 在已登录且开启 9222 的客户端实跑。需本机 Chrome 或 Edge，临时切换播放并尝试恢复。测试用两首短曲必须可播且不在原列表。
- python scripts/build_portable.py 生成 ZIP 和 SHA256。默认校验官方 Python 3.12.10 嵌入包，下载二进制依赖。也支持以 HANPI_PORTABLE_DEPS 指定已校验的排队机 v1.1.5 便携包，仅复用依赖目录。
- python scripts/verify_portable.py dist/hanpi-live-jukebox-v0.1.5-win64.zip
- python scripts/verify_port_conflict.py dist/hanpi-live-jukebox-v0.1.5-win64.zip 验证端口占用、重复启动与彩排独立启停。
- python scripts/verify_pair.py ../live-queue/dist/hanpi-live-queue-v1.2.0-win64.zip dist/hanpi-live-jukebox-v0.1.5-win64.zip 用模拟平台数据验证双向认证、同一批弹幕和礼物的处理、重复礼物去重与单端关停。真实登录和平台并发策略仍需实网验证。

保留排队机适配器、便携构建与 Vue 的原许可证。播放驱动为本项目自研。
