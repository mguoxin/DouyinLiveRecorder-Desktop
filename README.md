<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/readme-banner-dark.png">
    <img src="assets/brand/readme-banner-light.png" alt="DouyinLiveRecorder-Desktop v1.2.1" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.1"><img alt="Release v1.2.1" src="https://img.shields.io/badge/release-v1.2.1-2563EB?style=flat-square"></a>
  <img alt="Windows 10/11 x64" src="https://img.shields.io/badge/Windows%2010%2F11-x64-475569?style=flat-square">
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/license-MIT-16A34A?style=flat-square"></a>
</p>

**DouyinLiveRecorder-Desktop** 是一个面向 Windows 用户的抖音直播监控与录制桌面工具。把关心的主播加进列表后，程序会按间隔检查是否开播，开播后自动录制，结束后用 FFmpeg 无损封装成 MP4；主播、录制任务、历史记录、日志和本地数据都在同一个窗口里管理。

**当前稳定版：v1.2.1**（2026-12-28 发布）。这是基于 v1.2.0 的界面修订版：移除原生标题栏下方重复的 44px 顶部横幅，把全局运行状态整合到侧栏底部，并精简页面标题说明；核心功能与数据兼容 v1.2.0。

<p align="center">
  <a href="https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/download/v1.2.1/DouyinLiveRecorder-v1.2.1-win64.zip"><b>下载 Windows x64 发布包</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.1">发布页 / SHA256SUMS</a>
  &nbsp;·&nbsp;
  <a href="#快速开始">快速开始</a>
  &nbsp;·&nbsp;
  <a href="CHANGELOG.md">更新日志</a>
</p>

![v1.2.1 总览页面（浅色主题）](docs/screenshots/release-1.2.1/01-overview-light.png)

<sub>v1.2.1 正式版在实际 Windows 环境运行时的窗口截图（浅色主题）。截图使用隔离的公共演示数据目录，只包含 3 个明确标注“演示主播”的暂停监控房间；没有接入真实在线直播，也没有构造开播、录制或封装记录。</sub>

## 它能帮你做什么

如果你需要长期关注几位主播，又不想每次开播都盯着时间、手动敲 FFmpeg 命令，这个工具把常见流程放进了桌面界面：

- 把直播间链接、分享文案、主播主页或抖音号加进主播列表，程序持续检查直播状态。
- 确认开播后自动开始录制；确认下播、停止监控或删除主播时自动结束录制并落库。
- 录完后自动无损封装为 MP4，原始录制文件默认保留。
- 在界面里查看录制任务进度、录制历史、封装状态和运行日志；重启后自动恢复监控与未完成的任务。

它不是只有“开始/停止”按钮的录屏工具，也不需要在命令行里自己拼接参数、管理 FFmpeg 进程。普通用户只需要解压、双击运行，然后添加主播即可。

## 主要功能

- **添加主播即进入监控**：支持 13 种抖音入口（直播链接、App 分享短链/分享文案/分享卡片、主播主页、推荐页、搜索页、抖音号、UID、sec_uid、数字房间号等）。确认添加后默认开启自动监控和自动录制。
- **多主播独立管理**：每个主播有独立的监控、直播和录制状态；可单独暂停/恢复监控或关闭自动录制，互不影响。
- **自动录制与异常恢复**：FFmpeg 直接录制直播流为 MPEG-TS（不转码）；网络或接口暂时异常不会被直接当成下播。录制中断会按策略重新解析并续录到新文件；程序异常退出后重启会把遗留任务标为 `interrupted`，按磁盘实际大小回填文件信息。
- **自动无损封装**：录制结束后用 FFmpeg `-c copy` 封装为 MP4，不兼容时回退 MKV；默认保留原始文件。封装失败会保留源文件和失败原因，可在录制历史中重试。
- **录制历史与录制库**：查看每次录制的时间、时长、文件大小、原始/封装文件和封装状态；支持打开或定位文件、重试封装，以及标签、收藏、备注和主播档案管理。删除主播不会删除历史和录制文件。
- **直播封面与主播头像**：只有确认直播中才展示直播间封面，未开播只显示主播头像；封面在后台下载和缓存，失败了显示占位，不用头像冒充封面。录制开始时会异步保存一份历史封面快照。
- **界面与主题**：UI 2.0 共 12 个视图——总览、主播管理、直播监控、录制任务、录制历史、自动封装、录制库、自动化、统计、运行日志、设置、关于。支持深色、浅色和跟随系统三种主题；使用 Windows 原生标题栏，侧栏底部显示全局运行状态，不再保留重复的顶部横幅。
- **数据与诊断**：磁盘最低剩余空间保护、SQLite 一致性备份与恢复、日志敏感信息脱敏、可选 Cookie（Windows DPAPI 本机加密，不写入数据库或日志）。

## 界面一览

下面 8 张截图全部来自 v1.2.1 正式版生产 EXE 在 Windows 上的实际运行窗口（PrintWindow 采集），使用隔离的公共演示数据目录；截图中的 3 个房间均处于暂停监控状态，没有真实在线直播、真实主播数据、录制任务或录制成功记录，因此监控、录制任务、历史和封装页展示的是真实空闲状态。待有获得授权的实时直播环境后，可再补充真实开播与封面场景的截图。

| 总览（深色） | 主播管理 |
| --- | --- |
| ![总览深色主题](docs/screenshots/release-1.2.1/02-overview-dark.png) | ![主播管理](docs/screenshots/release-1.2.1/03-rooms-light.png) |
| **直播监控**（深色） | **录制任务** |
| ![直播监控深色主题](docs/screenshots/release-1.2.1/04-monitor-dark.png) | ![录制任务](docs/screenshots/release-1.2.1/05-record-tasks-light.png) |
| **录制历史** | **自动封装** |
| ![录制历史](docs/screenshots/release-1.2.1/06-history-light.png) | ![自动封装](docs/screenshots/release-1.2.1/07-postprocess-light.png) |
| **设置** | **关于演示数据与截图** |
| ![设置](docs/screenshots/release-1.2.1/08-settings-light.png) | 演示主播仅用于展示界面；历史与封装页没有构造记录。真实直播录制与在线封面验证的当前边界见下方[已知问题](#已知问题与功能边界)。 |

## 下载与安装

1. 打开 [v1.2.1 Release 页面](https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.1)，下载 `DouyinLiveRecorder-v1.2.1-win64.zip` 和 `SHA256SUMS.txt`。
2. 可选但建议：在 PowerShell 里核对 ZIP 的 SHA-256，结果应与 `SHA256SUMS.txt` 一致。

   ```powershell
   Get-FileHash .\DouyinLiveRecorder-v1.2.1-win64.zip -Algorithm SHA256
   ```

   v1.2.1 ZIP 的 SHA-256、文件大小与核心 EXE 哈希以 Release 附件 `SHA256SUMS.txt` 为准。
3. 把 ZIP 解压到任意**当前用户可写**的目录（不要放在 `C:\Program Files` 等受保护目录，也不要在压缩包预览里直接运行）。
4. 进入 `DouyinLiveRecorder\`，双击 `DouyinLiveRecorder.exe`。这是便携版：不需要安装 Python、FFmpeg 或 .NET，也不会写注册表。

**系统要求**：Windows 10 / 11 x64。当前 EXE 没有做 Windows 代码签名，首次运行可能出现 SmartScreen“未知发布者”提示；核对哈希无误后，可选择“更多信息 → 仍要运行”。详细步骤与升级/卸载见 [安装指南](docs/user/INSTALL.md)。

## 快速开始

1. **添加主播**：在总览点击“添加主播”，或进入“主播管理”；粘贴直播间链接、分享文案或数字 ID，等待解析确认后保存。保存后默认开启自动监控与自动录制。
2. **查看状态**：在“直播监控”看主播是否开播，在“录制任务”看当前写入量、速度和健康状态，在“总览”看整体统计。
3. **检查首次设置**：打开“设置”，确认录制目录空间充足、监控间隔（默认 120 秒）和录制清晰度（默认 UHD）符合需要；自动封装和保留源文件默认开启。
4. **管理录制文件**：在“录制历史”“自动封装”“录制库”打开或定位文件、查看封装状态、重试失败任务。
5. **正常退出**：直接关闭主窗口即可。程序会停止监控、录制和封装线程；如果有任务正在录制，会先弹出“退出前停止录制”确认。下次启动会恢复未暂停主播的监控。

更详细的操作说明见 [使用指南](docs/user/USAGE.md)。

## 首次配置与 Cookie

所有用户设置都保存在 `data\app.db` 里；Cookie 单独加密保存。常改的几项：

| 设置 | 默认值 | 说明 |
| --- | --- | --- |
| 主题外观 | 首次启动默认深色；已有数据目录沿用原设置 | 深色 / 浅色 / 跟随系统。手动选择后锁定，只有“跟随系统”会响应 Windows 主题切换 |
| 录制目录 | `data\recordings` | 只影响之后新开始的录制，不移动已有文件 |
| 监控间隔 | 120 秒 | 范围 5–3600 秒；普通使用建议保持默认 |
| 录制清晰度 | UHD（超清） | 可选 OD / UHD / HD / SD / LD；目标不可用时自动回退 |
| 磁盘最低剩余空间 | 512 MB | 低于阈值不开始录制；录制中低于阈值会停止并标记，不自动删文件 |
| 自动封装 | 开启 | 录制完成后无损封装为 MP4/MKV |
| 保留源文件 | 开启 | 自动封装后保留原始录制文件 |

**Cookie 是可选项**，不配置时按匿名访问工作。如果遇到解析接口风控，可在“设置 → 账户与 Cookie”粘贴已登录抖音的 Cookie 并保存；程序通过 Windows DPAPI 当前用户范围加密写入 `data\runtime\douyin_cookie.bin`，界面不会回显。Cookie 不会写进 `app.db`、日志或发布包，请不要把 `douyin_cookie.bin` 发给他人。

完整设置项与自动归档说明见 [配置指南](docs/user/CONFIGURATION.md)。

## 录制目录与数据

打包版以 EXE 所在目录为基准，数据位于同级 `data\`：

```text
data\
  app.db                     SQLite 数据库（Schema v5）
  recordings\                默认录制目录（原始 TS 与封装后的 MP4/MKV）
  logs\                      运行日志（app.log 等）
  backups\                   数据库备份与恢复安全副本
  runtime\                   进程登记表、DPAPI 加密的 Cookie
  covers\recordings\         录制历史封面侧车快照
  cache\covers\live\         当前直播封面缓存（可清理）
  cache\avatars\             主播头像缓存（可清理）
  thumbnails\                FFmpeg 抽帧缩略图
```

- 程序**不会自动删除录制文件**；删除录制记录会把对应媒体文件移入 Windows 回收站，并在数据库保留 `deleted` 记录。
- 备份/恢复只处理数据库，不移动或删除录制文件；恢复前会自动保留当前数据库的安全副本。
- 升级或迁移前请先退出程序，把整个 `data\` 复制到新版本程序目录；不要直接删除旧目录。详见 [数据与备份](docs/user/DATA_AND_BACKUP.md)。

## 自动监控、自动录制与自动封装

- **自动监控**：添加主播后写入长期监控标记；重启程序会自动恢复未暂停主播的监控。网络异常或接口失败只影响本轮检查，不会直接判定为下播。
- **自动录制**：确认开播后启动 FFmpeg 录制；确认下播、停止监控或删除主播后自动停止。关闭某位主播的自动录制后仍可手动录制。
- **自动封装**：录制完成后自动执行 `-c copy` 无损封装，默认输出 MP4，不兼容时回退 MKV；原始 TS 默认保留。失败时保留源文件并在“自动封装/录制历史”记录原因，可重试。

## 常见问题

**解压后打不开或提示启动失败？**
先确认解压目录可写、`data\app.db` 没被其他程序占用。不要直接从 ZIP 预览运行；可以备份 `data\` 后按 [故障排查](docs/user/TROUBLESHOOTING.md) 处理。

**为什么主播列表或录制历史是空的？**
确认启动的是同一份程序。打包版固定读取 EXE 同级的 `data\`，与启动时的当前工作目录无关；检查是否移动过程序目录或设置过 `DLR_DATA_DIR`。

**SmartScreen 提示“未知发布者”怎么办？**
当前未签名。核对 ZIP 与 EXE 的 SHA-256 与 Release 中的 `SHA256SUMS.txt` 一致后，再选择继续运行。

**为什么未开播时没有直播封面？**
未开播只显示主播头像；直播封面只在确认开播后展示，字段缺失或下载失败时显示“封面暂不可用”，不会用头像冒充。真实在线封面验证的现状见下方已知问题。

**升级会丢数据吗？**
程序不会自动删除或迁移数据。退出旧版本 → 备份旧目录的 `data\` → 解压新版本 → 把原 `data\` 复制到新程序目录即可。

更多问题见 [FAQ](docs/user/FAQ.md) 与 [故障排查](docs/user/TROUBLESHOOTING.md)。

## 已知问题与功能边界

- **真实授权在线直播间封面端到端验证：`BLOCKED`（尚未完成）**。已经确认的部分：解析响应里封面与头像字段的区分、仅直播中保留封面字段、CDN 图片下载（真实请求返回 HTTP 200、JPEG 可解码、与头像哈希不同）、本地缓存/更新/离线清除/失败占位/录制快照的单元测试，以及“封面地址不可达不影响录制业务”的降级验证。但此前获得授权的测试直播间在验证时全部未开播，因此**“直播中的目标房间直接返回 `cover` 字段 → 缓存 → 直播监控页展示 → 录制历史快照”的完整链路还没有在真实在线授权直播间确认**。没有用模拟数据或头像冒充真实封面；后续有在线授权房间时可独立补验并更新本文档。详见 [v1.2.1 已知问题](docs/releases/v1.2.1/KNOWN-ISSUES.md)。
- **历史封面快照清理**：删除录制记录会把媒体文件移入回收站，但不会同步清理 `data\covers\recordings\{recording_id}.jpg`。不影响录制和数据完整性，可手动删除对应文件。
- **未签名 EXE**：未做 Windows 代码签名，首次运行可能触发 SmartScreen 提示。
- **当前验证范围**：v1.2.1 正式包在 v1.2.0 基础上重新完成版本资源、启动/退出、核心录制链路、重启恢复和自动封装验收，但录制链路使用 Mock 解析器 + 本地合成流 + 包内真实 FFmpeg，**不代表已重新完成真实抖音主播录制**。历史上的 v1.1.0 曾完成 62 分钟真实直播闭环，不能代替 v1.2.1 的验证。v1.2.1 额外在真实运行界面验收了 12 个视图、深浅主题、100%–200% DPI、窗口最大化/还原/缩放与紧凑侧栏。24 小时长稳、Windows 10 真机、低配 i3/4GB 和多显示器也尚未在本版本重新验收。
- **解析依赖公开接口**：抖音公开接口或签名规则变化时可能需要更新解析逻辑；解析失败不会误开录制。
- **便携版数据风险**：直接删除程序目录会一并删除 `data\` 里的数据库、历史与录制文件；卸载前请先备份。
- 早期版本的历史问题清单见 [docs/FOLLOW_UP_ISSUES.md](docs/FOLLOW_UP_ISSUES.md)；当前版本的已知问题以本节、[KNOWN-ISSUES.md](docs/releases/v1.2.1/KNOWN-ISSUES.md) 和 Release Notes 为准。

## 版本与更新

- 当前正式版：[v1.2.1 Release](https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.1)
- 完整变更记录：[CHANGELOG.md](CHANGELOG.md)
- v1.2.1 发布说明：[V1.2.1-RELEASE-NOTES.md](docs/releases/v1.2.1/V1.2.1-RELEASE-NOTES.md)
- v1.2.1 已知问题：[KNOWN-ISSUES.md](docs/releases/v1.2.1/KNOWN-ISSUES.md)

v1.2.1 基于 v1.2.0 修复了正式版遗留的顶部横幅问题：移除 44px 内嵌 `TitleBar` 横幅与重复版本标签，把全局运行状态整合到侧栏底部，精简页面标题区，并重新构建/回归/验收发布包。v1.2.0 的 Tag、Release 资产和历史文档保持原样，用于追溯与回滚。

## 文档

- 用户文档：[安装指南](docs/user/INSTALL.md) · [使用指南](docs/user/USAGE.md) · [配置指南](docs/user/CONFIGURATION.md) · [常见问题](docs/user/FAQ.md) · [故障排查](docs/user/TROUBLESHOOTING.md) · [数据与备份](docs/user/DATA_AND_BACKUP.md)
- 开发文档：[架构说明](docs/dev/ARCHITECTURE.md) · [开发环境](docs/dev/DEVELOPMENT.md) · [构建与发布](docs/dev/BUILD_AND_RELEASE.md) · [测试指南](docs/dev/TESTING.md) · [录制引擎集成](docs/dev/RECORDING_ENGINE.md) · [FFmpeg 生命周期](docs/dev/FFMPEG_LIFECYCLE.md) · [数据库结构](docs/dev/DATABASE.md)
- 参与贡献与安全：[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md)

## 从源码运行

开发环境、依赖与完整构建流程见 [开发环境](docs/dev/DEVELOPMENT.md) 和 [构建与发布](docs/dev/BUILD_AND_RELEASE.md)。

```powershell
.venv\Scripts\python.exe -m pip install -e ".[test,build]"
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m dlrecorder
```

打包 Windows 便携版：

```powershell
.\build\build.ps1
# 产物：dist\DouyinLiveRecorder\DouyinLiveRecorder.exe
```

发布新版本前需同步 `src\dlrecorder\__init__.py`、`pyproject.toml`、`VERSION.txt` 和 `build\version_info.txt`，不要手工修改已构建 EXE 的文字；发布流程见 [构建与发布](docs/dev/BUILD_AND_RELEASE.md)。

## 许可与第三方声明

- 本项目采用 **MIT License**，全文见 [LICENSE](LICENSE)。
- 发布包内置 FFmpeg（LGPL 共享库构建，非 GPL）与 PySide6 / Qt 6（LGPLv3）等第三方组件；包内附有 `THIRD_PARTY_NOTICES.txt`、`SOURCE-MANIFEST.csv`、`FFMPEG-SOURCE-OFFER.txt`、`LICENSES\` 和 `ffmpeg\` 下的许可说明。本项目不改变任何第三方组件的授权范围。
- 项目图标与 README 横幅使用项目原创的 D-Loop 标识（源文件 `assets/brand/app-icon.svg`），不使用或暗示与抖音官方的关联或授权。
- 本项目仅用于个人合法录播与已获授权内容的保存管理；请遵守平台规则及当地法律法规，不要用于侵犯他人权益或未经授权的录制。