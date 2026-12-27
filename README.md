# 抖音直播监控与录制工具（Windows 桌面版）

[![Release](https://img.shields.io/badge/release-v1.1.0-blue)](https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.1.0)
[![Platform](https://img.shields.io/badge/platform-Windows%20x64-lightgrey)]()
[![Python](https://img.shields.io/badge/python-3.12-blue)]()

Windows 10 / 11 桌面端抖音直播监控与录制工具：图形界面管理直播间、多房间并发监控、
FFmpeg 录制与自动续录；内置 FFmpeg，解压即用。

## 下载与安装

> **当前正式版本：v1.1.0（Windows x64 便携版，2026-12-18 发布）**。
> 下载入口：<https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.1.0>

- 正式包：`DouyinLiveRecorder-v1.1.0-win64.zip`（onedir 便携版）。
  文件大小与 SHA-256 见该 Release 附件 `SHA256SUMS.txt`
  （仓库内 `docs/releases/v1.1.0/SHA256SUMS.txt` 同值）。
- 同一 Release 附带内置 FFmpeg 所静态链接的 LGPL 组件对应源码归档（19 份）、
  源码清单与校验和；许可全文与获取方式见包内 `THIRD_PARTY_NOTICES.txt`、
  `LICENSES\`、`SOURCE-MANIFEST.csv` 与 `FFMPEG-SOURCE-OFFER.txt`。
- **v0.4.0 的二进制已暂停公开下载**（其 GPLv3 静态构建的完整对应源码未能取得并验证），
  该 Release 保留为 Draft、附件未删除；详见
  [V0.4.0-ASSET-WITHDRAWAL-RECORD.md](docs/audit/V0.4.0-ASSET-WITHDRAWAL-RECORD.md)。
- 从源码运行 / 自行构建：见下文「打包」。
- 安装：解压到任意可写目录，双击 `DouyinLiveRecorder.exe`。onedir 便携版，
  无需安装 Python 或 FFmpeg，不写注册表；**不提供独立安装器**，
  “卸载”即删除程序目录——请先备份 `data\`，详见「已知问题」与「数据与文件」。
- 首次使用：侧边栏「直播间」→「添加直播间」→ 粘贴直播间链接或数字 ID → 开始监控 / 录制。
- 系统要求：Windows 10 / 11 x64。

## 界面截图

浅色主题主界面（v1.1.0）：

![浅色主题主界面](docs/screenshots/release-1.1.0/01-main-light.png)

深色主题主界面（v1.1.0）：

![深色主题主界面](docs/screenshots/release-1.1.0/02-main-dark.png)

主播管理页（v1.1.0）：

![主播管理页](docs/screenshots/release-1.1.0/03-rooms-light.png)

## 已知问题

- **便携版数据风险**：程序默认把数据库、日志与录制文件放在程序目录下的 `data\`；
  直接删除程序目录会一并删除这些数据。升级、迁移或删除程序前请先备份 `data\`
  （或使用界面中的「备份数据」）；程序本身不会自动删除任何录制文件。
- **未签名 EXE**：当前未进行 Windows 代码签名，首次运行可能触发 SmartScreen“未知发布者”提示。
- **24 小时长稳未完成**：发布前仅完成 42 分 37 秒持续观察（INTERRUPTED，
  未达到 24 小时）；真实抖音直播录制已完成两次并通过——v1.0.0 时期 62.85 分钟、
  v1.1.0 正式包 2026-12-22 补验 62 分钟（15:58:43–17:00:44，含真实下播自动结束
  与自动封装）。不能据此宣称 24 小时长稳通过。
- 解析主链路依赖抖音公开接口与签名规则，接口变化时需要同步上游引擎；旧页面解析回退链路仍可独立工作。
- 低配机器（i3 / 4GB）、Windows 10、多显示器尚未真机验收；150% 高 DPI 已在
  实机验证（v1.1.0 真实录制全程界面与截图正常），多显示器因本机仅单屏无法验证。
- 退出时窗口可能短暂无响应：正在按 q → terminate → kill 顺序停止 FFmpeg，属正常收尾。
- 完整问题清单与状态见 [docs/FOLLOW_UP_ISSUES.md](docs/FOLLOW_UP_ISSUES.md)。

## 文档

- [v1.1.0 发布说明](docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md) ·
  [v1.0.0 发布说明](docs/releases/v1.0.0/V1.0.0-RELEASE-NOTES.md) ·
  [第三方许可审查](docs/releases/v1.0.0/V1.0.0-LICENSE-AUDIT.md) ·
  [0.4.1 发布说明](docs/RELEASE_0.4.1.md) · [项目状态](docs/PROJECT_STATUS.md)
- [第三方组件与许可说明](THIRD_PARTY_NOTICES.txt)
- 版本沿革：0.3.1 链接解析修复见 [docs/FIX_0.3.1_URL_PARSING.md](docs/FIX_0.3.1_URL_PARSING.md)，
  0.3.0 见 [DELIVERY_0.3.0.md](docs/DELIVERY_0.3.0.md)，0.2.0 见
  [DELIVERY_0.2.0.md](docs/DELIVERY_0.2.0.md)，更早版本见 `docs/RELEASE_REPORT_0.1.*.md`。

## 当前实现状态

已实现并通过自动化测试（离线）：

- 直播间配置：添加、编辑、删除、持久化与参数校验；v1.1.0 起**统一识别 13 种抖音入口**
  （App 分享短链、完整分享文案、分享卡片、`live.douyin.com/<数字>`、`www.douyin.com/follow/live/<数字>`、
  `www.douyin.com/root/live/<数字>`、主播主页 URL/短链、推荐页、搜索页、抖音号、UID、sec_uid、纯数字房间号），
  短链最多 5 跳逐跳域名校验；识别 → 确认 → 自动监控/自动录制一步完成；
  删除房间保留录制历史与文件。
- 监控任务：多房间并发监控、任务隔离、停止与异常退出处理、Session 历史记录；瞬时排队已满只提示一次并自动重试，不再刷屏报错。
- 单实例运行：Windows 命名互斥量，进程终止前不提前释放。
- HTTP 层：传输错误分类（超时 / DNS / TLS / 连接 / 协议 / 非法 URL）与可注入客户端。
- 解析层：生产默认 `EngineDouyinParser`（0.2.0 起），主链路移植上游 ihmily/DouyinLiveRecorder 的
  `webcast/room/web/enter` + `a_bogus` 签名，返回小体积 JSON（实测 0.4–0.8s/房间），并保留旧页面
  React Flight 解析器作为第二数据源回退；风控页单独归类为 `RISK_CONTROL`；`DLR_PARSER=mock` 仅用于开发/测试。
- 录制闭环：FFmpeg 子进程启停、输出增长检测、异常退出处理、录制历史持久化、异常退出恢复。
- 进程生命周期（0.3.0）：Windows Job Object 保证应用被强制结束时子进程随句柄关闭终止；
  进程登记表记录 `(PID, 进程创建时间, 可执行文件路径)`，启动时仅在身份完全匹配时清理遗留 FFmpeg，
  PID 重用、路径不符或信息缺失时一律跳过并保留记录。
- 网络中断恢复（0.3.0）：FFmpeg 异常退出、退出码 0 但无法确认直播状态、输出长时间不增长时，
  重新解析并续录到新文件；重试次数与退避有上限（默认 5 次，2/5/10/20/30 秒），不会无限重连。
- 清晰度与登录（0.3.0）：设置界面可选 OD/UHD/HD/SD/LD，解析不可用时自动回退下一档；
  抖音 Cookie 使用 Windows DPAPI 加密保存于本机，不写入数据库、日志与发布包。
- 自动录制：确认开播后自动开始，停止监控 / 删除房间后自动停止；开关持久化。
- GUI（v1.1.0 UI/UX 2.0）：侧边栏多页面布局（总览、主播管理、录制任务、录制历史、录制库、自动化、
  统计、运行日志、设置），语义 Token 统一深/浅主题，直播/录制状态胶囊、空状态、系统托盘通知、
  窗口内 Toast 与通知合并；录制任务页实时显示写入量、写入速度、健康状态与重试计数。
- 软件设置：FFmpeg 路径（含可用性检测）、录制目录、监控间隔、磁盘最低剩余空间、录制清晰度、抖音 Cookie；持久化到 `settings` 表（Cookie 单独加密存储）。
- 数据保护：磁盘空间不足时阻止开始录制或停止正在进行的录制（不自动删除文件）；数据库一键备份，恢复请求在下次启动时安全执行并保留当前库的安全副本。
- 交付健壮性：打包运行的数据目录固定在 EXE 所在目录；目录不可写或数据库损坏时，启动会给出可读提示并以退出码 4 结束；备份/恢复在存在 WAL 时也使用 SQLite Backup API 取得一致性副本。

已确认的设计取舍：

- 房间不存在：实测公开页对无效 ID 返回 200 但没有目标房间数据，统一归类 `API_MALFORMED`，不会误判为直播。
  对照探测显示存在但未开播的房间仍有房间对象（`status=4`），但页面结构变化或风控页也可能无房间数据，
  因此按“解析异常”处理，不单独映射 `ROOM_NOT_EXIST`。
- 录制文件：不自动删除任何文件，由用户自行管理；删除房间也不删除历史与文件。
- 数据目录：源码运行使用当前工作目录；打包程序使用 EXE 所在目录。`DLR_DATA_DIR` 指定的是**基准目录**，
  程序会在其下创建 `data\`（数据库、日志、录制目录），主要用于自动化验收隔离数据，普通用户无需设置。

尚未完成或未验证：

- 解析主链路依赖抖音接口；接口或签名规则变化时需要同步上游引擎版本（回退链路仍可独立工作）。
- 长时间运行：**0.1.x 时期**完成过 24 小时采样（20 房间全程稳定、内存 34–60MB 无增长、线程数稳定）；
  该结论不适用于 v0.4.2，当前版本尚未重跑 24 小时 soak。
  当时发现并修复了“录制目录被外部删除时磁盘检查每秒刷日志”的缺陷。
- 低配机器（i3 / 4GB）真机验收：**未执行**（无目标设备）。已在 2 个逻辑核的亲和性限制下完成模拟基准
  （初始化 0.075 s、20 房间启动 2.03 s、峰值工作集 63.4 MB、关闭 0.013 s、20/20 LIVE），
  该结果只反映 CPU 受限下的相对表现，**不等同于真机验收**。

## 软件设置

主窗口工具栏「设置」可修改：

- FFmpeg 可执行文件：支持绝对路径或命令名，「检测」会执行 `ffmpeg -version` 验证。
- 录制目录：修改后对新开始的录制生效，不移动已有文件。
- 监控间隔：对之后启动的监控任务生效。
- 磁盘最低剩余空间：低于该值时阻止开始录制；录制过程中低于该值时停止录制并标记失败。
- 录制清晰度：OD（原画）/ UHD（超清，默认）/ HD（高清）/ SD（标清）/ LD（流畅）。
  目标清晰度不可用时按档位自动回退到可用的最高清晰度；修改后对下一次解析生效，不影响正在进行的录制。
- 抖音 Cookie：用于提高接口稳定性（可选）。输入后「保存」即用 Windows DPAPI 加密写入本机凭据文件，
  不写入数据库与日志，界面不回显已保存内容；「清除」删除本机凭据并回到匿名访问。未配置时按匿名访问。

## 备份与恢复

- 「备份数据」使用 SQLite Online Backup API 生成一致性备份并校验完整性。
- 「恢复备份」只登记恢复请求；退出并重新启动后才会替换数据库。
- 恢复前会自动把当前数据库复制到 `data/backups/pre-restore-*.db`，失败时保留当前数据库。
- 备份与恢复均不删除录制文件。

## 运行（源码方式）

```powershell
# 安装依赖（已提供 .venv 时可直接使用）
.venv\Scripts\python.exe -m pip install -e .[test]
.venv\Scripts\python.exe -m dlrecorder
```

录制功能依赖 FFmpeg：

- 项目已内置 FFmpeg 9.0.2：`tools\ffmpeg\bin\ffmpeg.exe`，程序启动时自动使用；
- 打包程序内同样内置（`_internal\ffmpeg\bin\ffmpeg.exe`），无需单独安装；
- 也可在「设置」中指定其他 FFmpeg 路径，并用「检测」验证；
- 若路径无效，开始录制时会报告“FFmpeg 启动失败”，不会影响监控功能。

## 数据与文件

- 数据库：`data/app.db`（SQLite，Schema V5；从旧版本启动时自动迁移，迁移前自动备份）。
  源码运行位于当前工作目录；打包程序位于 `DouyinLiveRecorder.exe` 同级的 `data\`。
- 录制文件：`data/recordings/`。
- 日志：`data/logs/`。
- 进程登记表：`data/runtime/ffmpeg_processes.json`（仅记录本应用启动的录制进程身份，用于异常退出后的遗留进程识别）。
- Cookie 凭据：`data/runtime/douyin_cookie.bin`（Windows DPAPI 加密，仅当前 Windows 用户可解密；不随发布包分发）。
- 删除房间不会删除历史录制记录或录制文件。
- 程序异常退出后再次启动，会把遗留的 `recording` 记录标记为 `interrupted`，并按磁盘实际大小回填文件大小；
  遗留的 FFmpeg 子进程经身份核验后终止，无法确认归属的进程不会被结束。

## 测试

```powershell
.venv\Scripts\python.exe -m pytest -q
```

当前回归（714 项）：**714 passed / 0 failed / 0 skipped**（Windows 11，Python 3.12.16；
2026-12-27 接管修复后连续两次完整全量运行：172.50s、176.71s；日志见 `_audit/lead_audit_20261227/`）。
此前 713 项运行出现过的 `test_multiple_rooms_record_independently` 时序型失败已通过修正测试同步方式消除（未削弱业务断言）。
测试默认 `DLR_PARSER=mock`，不发起真实抖音请求；
其中真实 FFmpeg 测试使用项目内置 FFmpeg 与本地生成媒体/本地限速 HTTP 流。
验收与真实直播证据见 [v1.1.0 发布说明](docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md) 与
[v1.0.0 发布说明](docs/releases/v1.0.0/V1.0.0-RELEASE-NOTES.md)。

0.3.0 新增回归：进程登记表与归属核验（14 项）、Job Object 关闭即终止子进程、
活动分段登记与陈旧登记清理、清晰度默认/往返/非法回退、Cookie DPAPI 加密与清除、
设置保存后数据库不含凭据、解析器接收清晰度与 Cookie、网络中断后续录、
状态未知重试预算、输出停滞后续录。真实环境测试记录见 [TEST_REPORT_0.3.0.md](docs/TEST_REPORT_0.3.0.md)。

交付前审查新增 8 项回归：打包数据目录定位（EXE 同级 / `DLR_DATA_DIR` / 源码 cwd）、
启动失败提示与退出码、监控按钮以后台实际状态为准、无法确认 FFmpeg 退出时不得记为完成、
WAL 存在时安全副本仍包含已提交数据。0.1.1 新增 4 项链接输入回归：
完整链接/分享文案提取、短链接提示、按链接添加房间、按链接修改房间。

开发验证工具：

- `tools\verify_real.py [web_rid 或完整直播 URL]`：真实公开页面探测（需授权，不使用凭据）。
- `tools\verify_real.py --api <web_rid>`：验证生产解析器的状态与流地址提取。
- `tools\verify_real.py --record <web_rid> [秒数]`：在临时隔离目录短时录制，验证文件增长、媒体解码、历史状态、Session 关联与关闭。
- `tools\benchmark.py`：20 个 Mock 房间并发、初始化/内存/关闭基准，输出包含 CPU 与内存信息，便于低配机器自证。
- `tools\benchmark.py --soak-hours 24 --rooms 20 --interval 1`：长时稳定性采样，每分钟写入 JSONL（默认 `%TEMP%\dlr-soak\`）。
- `tools\acceptance_low_spec.ps1`：低配机器验收脚本，输出含机器信息的 JSON 报告（详见 `docs\PROJECT_STATUS.md` 第 8 节）：
  - `-Mode info` 只采集机器信息；`-Mode benchmark` 跑 20 房间基准；`-Mode gui` 启动打包程序采样内存并请求关闭窗口；`-Mode all` 依次执行。
- `DLR_PARSER=mock` + `DLR_MOCK_STREAM_URL=<本地媒体或测试流>`：打包程序离线端到端录制验证。

## 故障排查

- 启动后弹出“程序启动失败”：检查程序所在目录是否可写、`data\app.db` 是否被其他程序占用或损坏；
  可先用「恢复备份」使用有效备份，或把 `data\app.db` 改名保留后重新启动。
- 看不到之前的房间或历史：确认启动的是同一份程序。打包版数据固定在 EXE 同级 `data\`，
  与从哪个工作目录启动无关；用快捷方式启动时请勿复制走 EXE 所在文件夹以外的数据。
- 提示“FFmpeg 启动失败”：在「设置」中重新选择 FFmpeg 路径并点击「检测」；
  打包版内置 FFmpeg，若被杀毒软件隔离需恢复或重新解压程序目录。
- 提示磁盘空间不足：清理磁盘或调低「磁盘最低剩余空间」阈值；程序不会自动删除任何录制文件。
- 录制历史出现 `interrupted`：上次程序异常退出，重启后按实际文件大小回填，属预期行为。
- 提示“已在运行”：单实例保护生效，请关掉已运行的主窗口后再启动。
- 房间一直“未知”或无状态更新：检查网络与 `data\logs\app.log`；公开页结构变化时解析器可能需要同步维护。
- 解析显示“风控验证”：抖音返回安全验证或空响应。可先在浏览器打开抖音完成验证；
  若已配置 Cookie，请检查 Cookie 是否失效（设置中「清除」后重试匿名访问，或重新导入）。
- 录制被拆成多个文件：网络中断超过 FFmpeg 超时（15 秒）或 FFmpeg 异常退出后，程序会重新解析并续录到新文件，
  历史中同一场直播可能对应多条记录；每个文件均可独立播放。
- 退出时窗口短暂无响应：正在按 q → terminate → kill 的顺序停止 FFmpeg，属正常收尾。

## 打包

PyInstaller 6.22.3 已安装到项目虚拟环境，构建命令：

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
.\build\build.ps1
```

产物：`dist\DouyinLiveRecorder\DouyinLiveRecorder.exe`（onedir，无控制台窗口）。

v1.1.0 正式发布包：`DouyinLiveRecorder-v1.1.0-win64.zip`，构建自
`ui/ux-v1.1.0-redesign` 的发布提交 `64aac64`；提交 SHA、字节数与 SHA-256 见
[docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md](docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md)
与 Release 附件 `SHA256SUMS.txt`。
包内包含程序本体、内置 FFmpeg（LGPL 共享构建）、`README.md`、`LICENSE`、
`THIRD_PARTY_NOTICES.txt`、`SOURCE-MANIFEST.csv`、`FFMPEG-SOURCE-OFFER.txt` 与
`LICENSES\` 下的第三方许可全文（含 LGPL-2.0/2.1/3.0 与各组件许可原文）；
不包含开发环境、测试产物、数据库或任何用户数据。

已验证（v1.1.0 发布 2026-12-18，本开发机 Windows 11）：

- 发布前 9 项检查 + 正式 ZIP 独立验证 10 项全部通过（隔离数据目录启动、schema v5 初始化、
  本地 FFmpeg 调用、后处理崩溃恢复、媒体库/历史一致性、多主播独立录制、窗口关闭退出码 0、
  配置持久化、版本元数据一致），见 `02-Releases/Stable/v1.1.0/REPORT.md`；
- 发布包 SHA-256 三方一致（本地 = `SHA256SUMS.txt` = GitHub API digest）；
- 回归 713 passed / 0 failed / 0 skipped。

已验证（v1.0.0 发布 2026-11-29）：

- 打包程序全新解压启动、数据目录与数据库初始化、正常退出码 0；
- 打包端到端（本地合成流）：添加房间 → 监控 → 自动录制 → 强杀 FFmpeg 续录 2 段 →
  重启保留 → 退出码 0；损坏库隔离后从有效备份恢复；
- 真实抖音直播录制（授权单房间，匿名）：62.85 分钟，文件 3,088,316,796 字节，
  容器与音视频流、数据库、媒体库一致性检查通过（详见发布说明）。

历史版本（v0.4.x）的构建与验证记录保留在对应标签与 Release 说明中。

## 版本变更记录

### 1.1.0（2026-12-18，正式发布）

- 新增：13 种抖音入口统一识别与安全短链展开（≤5 跳、逐跳域名校验）；真实 App 分享短链 reflow 落地支持。
- 新增：UI/UX 2.0 重设计（语义 Token 深浅主题、侧边栏多页面、状态胶囊、通知中心、任务实时指标）。
- 新增：添加主播即入长期监控，重启后自动恢复。
- 修复：录制历史先落库再释放房间并自动重试；TLS 证书校验；房间解析移出 GUI 线程；设置单事务保存。
- 验证：713 passed / 0 failed / 0 skipped；发布结论 CONDITIONAL_PASS（4 项 NOT TESTED 如实保留）。
- 完整变更与验证状态见 [CHANGELOG.md](CHANGELOG.md) 与
  [v1.1.0 发布说明](docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md)。

### 1.0.0（2026-11-29，正式发布）

- 媒体资产：Schema v4 增加时长/分辨率/编码/缩略图/元数据状态/收藏/备注字段；
  后台媒体探测、缩略图生成与失败重试；录制库详情面板。
- 资产组织：标签、收藏、备注、主播档案，以及按标签/收藏/时长过滤与六种排序。
- 自动化规则：定时监控/录制、磁盘空间预警、按房间自动归档、录制完成后自动标签/收藏，
  含执行历史与异常恢复。
- 统计与诊断：每日/每月/主播/失败原因/容量统计、进程资源采样、报告导出、更新清单检查。
- 归档与录制库：自动归档状态机、SHA-256 校验、原子改名、只读一致性检查与回收站安全删除。
- 修复（FU-002）：数据库损坏时隔离现场并从有效备份恢复。
- 数据库 Schema v3→v4 自动迁移（迁移前自动备份，失败回滚）。
- 完整变更与验证状态见 [CHANGELOG.md](CHANGELOG.md) 与
  [v1.0.0 发布说明](docs/releases/v1.0.0/V1.0.0-RELEASE-NOTES.md)。

### 0.4.0（2026-11-21，GUI 现代化正式版）

- 新增：全新 GUI（侧边栏导航、直播间管理、录制历史、日志、设置）。
- 新增：深色 / 浅色 / 跟随系统主题，并持久化。
- 新增：系统托盘（默认最小化驻留、菜单与双击恢复、安全退出）；托盘不可用时安全降级。
- 新增：正式应用图标。窗口、任务栏、Alt+Tab、系统托盘与 EXE 内嵌图标统一为同一套图形，
  内嵌多尺寸 `.ico`（16–256 px）。
- 新增：Windows 版本资源（FileVersion / ProductVersion = 0.4.0.0）。
- 兼容：数据目录 `data\`、SQLite Schema、配置键与单实例互斥量均未变化，可直接沿用 0.3.x 数据。

### 0.3.1（2026-11-18，直播间链接解析修复）

- 修复：`https://www.douyin.com/follow/live/<数字>` 形式的直播间链接无法识别的问题。
  现在按链接结构提取房间号：`live.douyin.com/<数字>` 取路径首段，
  `www.douyin.com` 下取 `live` 段之后的整段数字（`/live/`、`/root/live/`、`/follow/live/` 等），
  查询参数中只认 `live_web_rid`；`anchor_id`、`user_id` 等参数不会被误当作房间号。
- 改进：不支持的域名、路径中没有房间号时给出区分明确的提示。
- 验证：新增 17 项链接解析回归，全量 276 passed；用户上报链接经生产解析器实测返回直播中（status=2）并可取到流地址；
  0.3.1 打包版实测可添加该链接并显示 `LIVE / SUCCESS`。

### 0.3.0（2026-11-18，进程生命周期 / 清晰度与登录 / 稳定性）

- 新增：FFmpeg 进程生命周期管理。Windows Job Object 保证应用被强制结束或崩溃时子进程随内核关闭；
  进程登记表记录 `(PID, 创建时间, 可执行文件路径)`，启动时仅在身份完全匹配时清理遗留 FFmpeg，
  PID 重用、路径不符或信息缺失一律跳过，不误杀其他软件的 FFmpeg。
- 新增：录制清晰度设置（OD/UHD/HD/SD/LD，默认 UHD），不可用时按上游映射回退，持久化到 `settings` 表。
- 新增：抖音 Cookie 登录配置。Windows DPAPI 加密保存在本机，不写入数据库与日志、界面不回显、
  不进入发布包；未配置时按匿名访问，失效时归类风控并提示。
- 修复：网络中断导致 FFmpeg 以退出码 0 提前结束时被误判为“直播结束”，现在会重新解析并续录。
- 改进：输出长时间不增长且进程已退出时自动续录，不再就此结束整场录制；重试仍有 5 次上限。
- 验证：259 passed；4 房间并发 30 分钟、单任务被强杀不影响其他、8 秒/长时网络中断、
  不可达地址有界重试均通过；2 核亲和性基准通过（非 i3/4GB 真机验收）。

### 0.1.1（2026-11-18，缺陷修复版本）

- 修复：添加/编辑直播间时可直接粘贴抖音直播间链接，程序自动提取 `web_rid`
  （支持 `live.douyin.com/<数字>`、`www.douyin.com/root/live/<数字>` 及含链接的整段分享文案）。
- 改进：手机端短链接（`v.douyin.com/...`）给出明确提示，说明需在浏览器打开后复制长链接。
- 改进：输入非法时直接提示具体原因，不再统一提示“可能 ID 已存在”。
- 改进：添加/编辑对话框标签改为“直播间 ID 或链接”。
- 验证：完整回归 209 passed（新增 4 项链接输入回归）。

### 0.1.0（2026-11-18，正式发布版本）

- 修复：打包程序从不同工作目录启动时会在别处新建空数据库；现固定使用 EXE 所在目录，并支持 `DLR_DATA_DIR` 覆盖。
- 修复：数据目录不可写或数据库损坏导致启动失败时，给出可读提示并返回退出码 4，不再无声退出。
- 修复：停止录制后无法确认 FFmpeg 退出时，不再误记为 `completed`，改为 `failed` 并保留原因。
- 修复：备份/恢复在存在 WAL 时改用 SQLite Backup API 复制，避免安全副本缺少已提交数据。
- 改进：开始监控后以后台真实状态刷新“监控中”列，避免 Session 创建失败时界面误报。
- 改进：窗口标题和启动日志显示版本号。
- 验证：完整回归 205 passed；打包 GUI 冒烟与干净目录启动均退出码 0；20 房间基准 20/20 LIVE。

## 安全与授权边界

- 不自动获取或抓取抖音账号凭据 / Cookie；仅可选地由用户手动填写登录 Cookie，
  经 Windows DPAPI 加密后仅保存在本机，程序不读取其他应用的 Cookie。
- 不绕过登录、验证码或访问控制。
- 真实公开接口与指定房间测试已获项目所有者批准；仅使用匿名会话，不读取用户 Cookie。

## 许可

- 本项目源码以 [MIT License](LICENSE) 发布。
- 安装包内含 FFmpeg（LGPL 共享库构建，可替换）、PySide6 / Qt（LGPLv3）等第三方组件，
  其许可文本、构建说明与源码地址见 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)；
  FFmpeg 的 LGPLv3 许可全文随包位于 `ffmpeg\LICENSE`，其余第三方许可全文随包位于 `LICENSES\`。
- FFmpeg 采用 BtbN 的 LGPL 共享构建（ffmpeg.exe + 独立 DLL），未修改、动态链接、可被用户替换，
  版本、来源、校验和与完整编译配置见 [tools/ffmpeg/README.txt](tools/ffmpeg/README.txt)。
- 抖音解析链路的移植代码遵循上游 MIT 许可，版权声明保留在对应源文件中，本项目 MIT 许可不覆盖原作者版权。
