# 抖音直播监控与录制工具（Windows 桌面版）

[![Release](https://img.shields.io/badge/release-v1.2.0-blue)](https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.0)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey)]()
[![Python](https://img.shields.io/badge/python-3.12-blue)](pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

DouyinLiveRecorder-Desktop 是一款面向普通用户的 Windows 抖音直播监控与录制桌面工具：支持多主播管理、自动监控、自动录制、断连续录、自动无损封装、录制历史与录制库；内置 FFmpeg，解压即用，无需安装 Python 或额外运行库。

> **当前正式版本：v1.2.0（2026-12-28 发布）**
> 下载入口：<https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.0>
> 发布包：`DouyinLiveRecorder-v1.2.0-win64.zip`；校验文件：`SHA256SUMS.txt`。

## 下载与安装

1. 打开 [v1.2.0 Release](https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.0)，下载 `DouyinLiveRecorder-v1.2.0-win64.zip` 和 `SHA256SUMS.txt`。
2. 可选：在 PowerShell 中核对下载文件哈希（结果应与 `SHA256SUMS.txt` 一致）：
   ```powershell
   Get-FileHash .\DouyinLiveRecorder-v1.2.0-win64.zip -Algorithm SHA256
   ```
3. 将 ZIP 解压到任意**可写目录**（不要放在只读目录或需要管理员权限的系统目录），双击 `DouyinLiveRecorder\DouyinLiveRecorder.exe`。
4. 首次启动默认使用深色主题；程序是便携版，不写注册表、不提供独立安装器。
5. 如需升级或迁移：先完全退出旧版本，备份旧程序目录下的 `data\`，再解压新版本并把原 `data\` 复制到新程序目录；不要删除原有录制文件。

**系统要求**：Windows 10 / 11 x64；无需安装 Python、FFmpeg 或 .NET。当前 EXE 未做 Windows 代码签名，首次运行可能出现 SmartScreen“未知发布者”提示。详细步骤见 [安装指南](docs/user/INSTALL.md)。

## 软件界面截图

以下为 v1.2.0 实际桌面界面的离屏截图；截图中的“演示主播/演示录制”来自隔离测试数据，仅用于展示界面，**不代表真实主播、真实直播或真实直播封面**。

浅色主题 · 总览：

![v1.2.0 总览浅色主题](docs/screenshots/release-1.2.0/01-overview-light.png)

深色主题 · 总览：

![v1.2.0 总览深色主题](docs/screenshots/release-1.2.0/02-overview-dark.png)

深色主题 · 直播监控：

![v1.2.0 直播监控](docs/screenshots/release-1.2.0/03-monitor-dark.png)

浅色主题 · 录制历史：

![v1.2.0 录制历史](docs/screenshots/release-1.2.0/04-history-light.png)

浅色主题 · 自动封装：

![v1.2.0 自动封装](docs/screenshots/release-1.2.0/05-postprocess-light.png)

浅色主题 · 设置：

![v1.2.0 设置](docs/screenshots/release-1.2.0/06-settings-light.png)

## 核心功能

- **添加主播即自动监控**：支持 13 种抖音入口（直播间链接、分享文案、分享卡片、主播主页、抖音号、UID、数字房间号等）；添加并确认后默认开启自动监控与自动录制，重启后自动恢复未暂停主播的监控。
- **多主播并发监控与自动录制**：每个房间独立任务与状态；确认开播后启动录制，确认下播、停止监控或删除房间后自动停止；网络异常/接口异常不会直接当作下播。
- **稳定录制与异常恢复**：FFmpeg 直接录制直播流到 MPEG-TS（不转码）；异常退出后按策略重新解析并续录到新文件，重试次数有上限；应用异常退出后重启可标记 `interrupted` 历史并按磁盘实际大小回填。
- **自动无损封装**：录制完成后自动使用 FFmpeg `stream copy` 无损封装为 MP4（不兼容时回退 MKV），**默认保留原始录制文件**；失败保留源文件与失败原因，可在录制历史中重试。
- **录制历史、录制库与自动封装页**：查看状态、时长、原始文件、封装文件、失败原因；支持打开/定位文件、重试封装、标签、收藏、备注与主播档案等管理能力；删除房间不会删除历史记录与文件。
- **自动化、统计、运行日志**：自动化规则、录制统计、按级别记录且敏感信息脱敏的运行日志、诊断与备份恢复。
- **UI 2.0 与三态主题**：12 个业务视图（总览、主播管理、直播监控、录制任务、录制历史、自动封装、录制库、自动化、统计、运行日志、设置、关于）；深色 / 浅色 / 跟随系统三态主题（首次默认深色，手动选择后锁定，仅“跟随系统”响应 Windows 主题变化）；原生系统标题栏保证窗口拖动、缩放、Snap 与 Alt+F4 等行为稳定。
- **直播封面与主播头像分离**：直播中才展示直播间封面，未开播只展示主播头像与状态；封面下载、缓存与历史快照全部在后台执行，失败显示占位，**绝不用主播头像冒充直播封面**；历史封面以侧车文件保存，不修改数据库结构（Schema 保持 v5）。
- **数据安全**：磁盘最低剩余空间保护、SQLite 一致性备份与下次启动恢复、Cookie 使用 Windows DPAPI 本机加密且不进入数据库/日志/发布包。

## 快速使用

1. **添加主播**：左侧进入“主播管理”或总览点击“添加主播”，粘贴直播间链接/分享文案/数字 ID，按提示确认。添加后默认自动监控 + 自动录制。
2. **查看状态**：在“总览”“直播监控”“录制任务”查看监控、直播与录制进度；录制任务页实时显示写入量、写入速度、健康状态与重试计数。
3. **管理录制文件**：在“录制历史”“自动封装”“录制库”查看历史、打开原始/封装文件、重试封装或整理标签。
4. **首次配置建议**：打开“设置”确认录制目录所在磁盘空间充足、监控间隔（默认 120 秒）与录制清晰度（默认 UHD）；可按需开启/关闭自动封装并保留源文件，选择主题。
5. **正常退出**：关闭主窗口即可；程序会按 `q → terminate → kill` 顺序有界停止 FFmpeg 并完成数据库收尾。再次启动会恢复未暂停主播的监控。

更完整步骤见 [使用指南](docs/user/USAGE.md)。

## 首次配置与设置说明

打开“设置”可配置以下项目（均持久化到本地数据库 `data/app.db`，Cookie 单独加密存放）：

| 设置 | 默认值 | 说明 |
| --- | --- | --- |
| 主题外观 | 跟随系统（已有数据目录） / 首次启动默认深色 | 深色、浅色、跟随系统；手动选择后锁定，仅跟随系统模式响应 Windows 主题变化 |
| 录制目录 | `data\recordings` | 修改后对之后开始的录制生效，不移动已有文件 |
| 监控间隔 | 120 秒 | 每个主播的轮询间隔，可在 5–3600 秒之间调整 |
| 录制清晰度 | UHD（超清） | 支持 OD 原画、UHD、HD、SD、LD；目标不可用时自动回退 |
| 磁盘最低剩余空间 | 512 MB | 低于阈值阻止开始录制；录制过程中低于阈值会停止录制并标记，不会自动删文件 |
| FFmpeg 路径 | 程序内置 FFmpeg | 打包版优先使用 `_internal\ffmpeg\bin\ffmpeg.exe`，可在设置中检测/指定其他路径 |
| 自动封装 | 开启 | 录制完成后无损封装为 MP4/MKV，默认保留原始文件 |
| 自动监控默认 | 开启 | 添加主播后默认进入自动监控 |
| 保留源文件 | 开启 | 自动封装完成后保留原始录制文件 |

### Cookie 配置

- Cookie 为**可选**项，仅用于提高接口稳定性；未配置时按匿名访问工作。
- 在“设置 → 账户与 Cookie”粘贴 Cookie 并保存后，程序通过 **Windows DPAPI** 加密写入本机 `data\runtime\douyin_cookie.bin`；只有当前 Windows 用户可解密，界面不回显已保存内容。
- Cookie 不写入 `app.db`、日志、导出报告或发布包；点击“清除”会删除本机凭据并回到匿名访问。
- 请勿将 `data\runtime\douyin_cookie.bin` 发给他人或上传到网络。

### 录制目录与数据说明

打包版以 EXE 所在目录为基准，数据位于 `data\`：

```text
data\app.db                     SQLite 数据库（Schema v5）
data\recordings\                原始录制文件（默认）
data\logs\                      应用运行日志
data\backups\                   数据库备份与恢复安全副本
data\runtime\                   进程登记表、DPAPI Cookie 凭据
data\covers\recordings\         录制历史封面快照（侧车文件，随记录编号命名）
data\cache\covers\live\         当前直播封面缓存（可清理）
data\cache\avatars\             主播头像缓存（可清理）
data\thumbnails\                FFmpeg 抽帧视频缩略图
```

- `DLR_DATA_DIR` 指定的是**基准目录**，程序会在其下创建 `data\`；主要用于自动化验收隔离数据，普通用户无需设置。
- 程序**不会自动删除录制文件**；删除录制记录会把对应媒体文件移入 Windows 回收站。
- 备份/恢复不删除任何录制文件；恢复前会保留当前数据库的安全副本。

详细说明见 [配置指南](docs/user/CONFIGURATION.md)、[数据与备份](docs/user/DATA_AND_BACKUP.md)。

## 自动监控、自动录制与自动封装

- **自动监控**：添加主播时写入长期监控标记；应用重启时自动恢复未暂停主播的监控任务。可在主播列表/自动策略中独立暂停或恢复。
- **自动录制**：确认直播间开播后自动启动；确认下播（连续确认，接口/网络异常不直接视为下播）后自动停止；停止监控/删除房间也会停止对应录制。关闭自动录制后仍可手动录制。
- **自动封装**：录制完成后自动执行无损封装（`-c copy`），默认输出 MP4，不兼容时回退 MKV；原始文件默认保留。封装通过校验并记录状态；失败保留源文件、记录原因并允许重试。

## 常见问题

- **解压后打开没反应 / 提示启动失败？** 确认程序目录可写、`data\app.db` 未被其他程序占用或损坏；可先备份 `data\` 后重试，或使用界面中的恢复功能。详见 [故障排查](docs/user/TROUBLESHOOTING.md)。
- **为什么历史记录或主播列表是空的？** 确认启动的是同一份程序；打包版数据固定在 EXE 同级 `data\`，与启动时的工作目录无关。
- **SmartScreen 提示“未知发布者”？** 当前未签名；请核对 `SHA256SUMS.txt` 哈希一致后运行。
- **升级会丢数据吗？** 不会自动删除或迁移；请先退出旧版本，备份整个 `data\`，再把数据目录复制到新版程序目录。
- **未开播时为什么没有直播封面？** 未开播只显示主播头像；直播封面仅在确认开播后显示，解析失败时显示“封面暂不可用”占位，不会用头像冒充。

更多问题见 [FAQ](docs/user/FAQ.md) 与 [故障排查](docs/user/TROUBLESHOOTING.md)。

## 已知问题与限制

- **真实授权在线直播间封面端到端验证：BLOCKED（尚未完成）**。已完成的验证包括：真实响应中的封面字段结构、封面与头像分离、CDN 图片下载（HTTP 200、JPEG 可解码、与头像哈希不同）、本地缓存/更新/离线清除/失败占位/录制快照单元测试，以及生产验收中“封面地址不可达不影响核心录制业务”。但授权测试房间在验证时均未开播，**“直播中目标房间直接响应 `cover` 字段 → 缓存 → 监控页展示 → 历史快照”的完整链路尚未在真实在线授权直播间确认**。未用模拟数据或主播头像冒充真实封面；详见 [在线封面验证说明](docs/releases/v1.2.0/KNOWN-ISSUES.md)。
- **历史封面快照清理**：删除录制记录会把对应媒体移入回收站，目前不会同步清理 `data\covers\recordings\{id}.jpg` 侧车快照（不影响录制、历史展示与数据完整性，作为已知次要问题披露）。
- **未签名 EXE**：未进行 Windows 代码签名，首次运行可能触发 SmartScreen 提示。
- **长时稳定性与硬件覆盖**：当前版本未重新完成 24 小时 soak；Windows 10、低配 i3/4GB 真机、多显示器尚未真机验收；v1.2.0 核心链路验收使用 Mock 解析器 + 部署包内置真实 FFmpeg（不涉及真实主播录制）。历史上 v1.0.0 / v1.1.0 曾完成真实直播录制闭环（v1.1.0 补验 62 分钟，含真实下播自动结束与自动封装），该历史结论不代表 v1.2.0 已重新完成真实直播测试。
- **解析依赖公开接口**：主解析链路依赖抖音公开接口与签名规则，接口变化时可能需要同步维护；失败不会误开录制。
- **便携版数据风险**：直接删除程序目录会一并删除 `data\` 下的数据库、历史与录制文件；卸载前请先备份。
- 完整历史问题清单见 [docs/FOLLOW_UP_ISSUES.md](docs/FOLLOW_UP_ISSUES.md)（早期版本档案）；当前版本已知问题以本节与 Release Notes 为准。

## 更新日志与发布说明

- 版本变更：[CHANGELOG.md](CHANGELOG.md)
- v1.2.0 发布说明：[docs/releases/v1.2.0/V1.2.0-RELEASE-NOTES.md](docs/releases/v1.2.0/V1.2.0-RELEASE-NOTES.md)
- v1.2.0 已知问题与封面验证说明：[docs/releases/v1.2.0/KNOWN-ISSUES.md](docs/releases/v1.2.0/KNOWN-ISSUES.md)
- 历史版本：v1.1.0 发布说明见 [docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md](docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md)

## 许可与第三方声明

- 本项目采用 **MIT License**，全文见 [LICENSE](LICENSE)。
- 发布包内置 FFmpeg（LGPL 共享库构建，非 GPL）与 PySide6/Qt 6（LGPLv3）等第三方组件；发布包根目录附带 `THIRD_PARTY_NOTICES.txt`、`SOURCE-MANIFEST.csv`、`FFMPEG-SOURCE-OFFER.txt`、`LICENSES\` 与 `ffmpeg\` 说明文件，请一并阅读。本项目不更改任何第三方组件的授权范围。
- 本项目仅用于个人合法录播与授权内容管理；请遵守平台规则及当地法律法规，不用于侵犯他人权益或未授权录制。

## 文档与开发

- 用户文档：[安装](docs/user/INSTALL.md) · [使用](docs/user/USAGE.md) · [配置](docs/user/CONFIGURATION.md) · [FAQ](docs/user/FAQ.md) · [故障排查](docs/user/TROUBLESHOOTING.md) · [数据与备份](docs/user/DATA_AND_BACKUP.md)
- 开发文档：[架构](docs/dev/ARCHITECTURE.md) · [开发环境](docs/dev/DEVELOPMENT.md) · [构建与发布](docs/dev/BUILD_AND_RELEASE.md) · [测试](docs/dev/TESTING.md) · [录制引擎集成](docs/dev/RECORDING_ENGINE.md) · [FFmpeg 生命周期](docs/dev/FFMPEG_LIFECYCLE.md) · [数据库结构](docs/dev/DATABASE.md)
- 参与贡献：[CONTRIBUTING.md](CONTRIBUTING.md)；安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

### 从源码运行与测试

```powershell
.venv\Scripts\python.exe -m pip install -e ".[test,build]"
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m dlrecorder
```

构建 Windows 便携版：

```powershell
.\build\build.ps1
# 产物：dist\DouyinLiveRecorder\DouyinLiveRecorder.exe
```

版本发布前需同步 `src\dlrecorder\__init__.py`、`pyproject.toml`、`VERSION.txt` 与 `build\version_info.txt`，并遵循 [构建与发布](docs/dev/BUILD_AND_RELEASE.md) 的验证与哈希记录流程。