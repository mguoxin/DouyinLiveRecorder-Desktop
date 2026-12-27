# UI 2.0 P2–P5 验收报告 — v1.2.0-rc.1 候选版本

- 日期：2026-12-28（Asia/Shanghai）
- 仓库：`C:\Users\kglpl\Desktop\DouyinLiveRecorder\01-Project\DouyinLiveRecorder-Desktop`
- 分支：`develop/v1.2`（未推送远端）
- P2 提交：
  - `d7a122d`（封面数据链路与缓存）
  - `df94339`（UI 2.0 壳层、12 视图、三态主题）
  - `c487408`（修复 Windows 标题栏 Win32 句柄封送；移除关于页信息在刷新热路径的重复读取）
- 本报告与候选对应源码提交：`c487408`（候选包已在该提交后重新构建）
- P1 既有提交保持不变：`a8f8057`、`00b4232`、`e4e87ff`
- 结论：**候选版本已构建并通过最终全量回归；尚未替换正式版、未发布、未推送。等待用户批准正式生产部署。**

---

## 1. 交付物与保护边界

| 项目 | 结果 |
|---|---|
| 候选目录 | `C:\Users\kglpl\Desktop\DouyinLiveRecorder\02-Releases\Candidates\v1.2.0-rc.1\` |
| 候选 ZIP | `DouyinLiveRecorder-v1.2.0-rc.1-win64.zip`，113,425,788 字节 |
| ZIP SHA-256 | `246EA7637620EE867F74E93121C2AA97B2DF2FB1122CAF0F08BD35E0A7CB2EE0` |
| 打包 EXE SHA-256 | `33229A73C0C677BB0696816C7E808EB0647EF688E9D7DD28EC109E2D88448D7A`（6,024,037 字节） |
| EXE 版本资源 | FileVersion `1.2.0.0`；ProductVersion `1.2.0-rc.1` |
| ZIP 结构 | 431 个条目，顶层唯一目录 `DouyinLiveRecorder/`；**不含任何 `data/` 运行数据** |
| 正式版 / 历史候选 | 未修改。复核 `v1.1.1-rc.2` ZIP SHA-256 仍为 `E1068644071984B612AEFAA9B72F33903FC23B349B1B1E98CE5E17FB146FA791`；未触碰 `v1.1.0`、`rc.1`、`rc.2` |
| 工作 `dist/` | 未触碰（构建使用 `_audit/ui2_p2_20261227/build_output/` 独立 dist/work 路径） |
| Git 操作 | 仅本地 `git add/commit`；未推送、未打标签、未 rebase/reset/clean 等破坏性操作 |
| 审计资料 | P1 与历史 `_audit/` 全部保留；P2 新证据位于 `_audit/ui2_p2_20261227/` |

打包后静态检查：`_internal/ffmpeg/bin/ffmpeg.exe` 存在；根目录包含 LICENSE、LICENSES/、THIRD_PARTY_NOTICES.txt、SOURCE-MANIFEST.csv、FFMPEG-SOURCE-OFFER.txt、README.md。  
打包版静默冒烟（`QT_QPA_PLATFORM=offscreen`，临时 `DLR_DATA_DIR`）：进程存活，生成 `data/app.db`、`data/logs/app.log`，日志记录 `应用初始化，版本=1.2.0-rc.1`、FFmpeg 使用包内路径，解析器初始化成功。

## 2. P2 实现摘要

- **v2 Design System**：`presentation/theme.py` 落地已批准深色/浅色令牌、布局常量与统一 QSS 覆盖层；所有页面使用同一语义色与控件规范。
- **三态主题**：`ThemeManager` 支持 深色 / 浅色 / 跟随系统。默认深色；手动选择后持久化到 `appearance.theme` 并锁定，不响应系统主题变化；仅“跟随系统”才响应 `colorSchemeChanged`。新增测试 `tests/test_ui2_pages.py::test_theme_three_states_default_dark_lock_manual_and_follow_system` 覆盖。
- **12 个业务视图**（顺序固定）：总览、主播管理、直播监控、录制任务、录制历史、自动封装、录制库、自动化、统计、运行日志、设置、关于。新增 `MonitorPage`、`PostProcessPage`、`AboutPage` 与 `CoverView`/`AvatarView`；其余页面接入 v2 主题与封面/头像展示。
- **壳层布局**：44px 应用标题区（品牌 + 单胶囊全局状态）+ 212px 三组侧栏 + 底部三态主题切换与版本号；窗口逻辑宽度 `< 1100px` 自动收窄为 64px 图标态（`compact-overview-dark.png` 验证）。
- **业务整合**：保留原有监控、自动录制、录制任务、历史、录制库、自动封装、自动化、统计、日志、设置、备份恢复逻辑；未改写录播引擎与数据库结构。
- **稳定性修复**：`MonitorWorker.is_running()` 由 GUI 线程阻塞等待 `future.result(timeout=5)` 改为读取事件循环线程维护的线程安全运行快照；解决 UI 刷新/测试偶发卡住（全量回归中 `test_app.py` 不再挂起）。
- **视觉修复（本轮验收发现并修复）**：
  - 总览刷新时旧控件 `deleteLater` 前残留导致文字重影 → 立即 `hide()+setParent(None)`；
  - 直播监控页重复刷新旧卡片叠加 → 同类清理并重置行列拉伸；
  - 自动封装页第 0 列被公共表格样式隐藏 → 显式恢复显示；
  - 录制历史 9 列表格列宽溢出 → 调整固定列宽，原始文件列弹性伸缩。

## 3. 直播封面真实性验证（重要边界）

### 3.1 已完成的事实核验

1. **真实响应字段结构**：在公开直播目录只读探测到真实直播房间对象（`data.similar_rooms[0].room`，来自公开接口 `webcast/room/web/enter`），其包含 `room.cover.url_list`、`room.owner.avatar_thumb.url_list` 等字段。实现仅读取明确的 `cover` 系字段，不猜测、不把头像字段当封面。
2. **CDN 可访问性**（`_audit/ui2_p2_20261227/cdn_probe_report.json`）：
   - 真实封面 URL：带 Referer 与不带 Referer 均为 HTTP 200、`image/jpeg`、13,259 字节、魔数 `ffd8ff...`、哈希 `6aad2dbc3b46b261`；
   - 真实头像 URL：两种方式均 HTTP 200、`image/jpeg`、2,416 字节、哈希 `abf2b539894899a4`；
   - 封面与头像为不同图片，大小与内容哈希均不同。
3. **代码链路**：`EngineDouyinParser`/`RealDouyinParser` 提取封面与头像 → `RoomState` 内存字段（仅 LIVE 保留封面，离线清空封面并保留头像）→ `TaskManager` 状态快照 → `CoverService` 后台并发 2、超时 6s、重试 2、图片魔数与 8MB 上限、原子写、负缓存、有界缓存（400 文件/120MB）→ `MainWindow`/`MonitorPage` 展示 → 录制开始时保存历史快照。7 项新增测试 `tests/test_cover_service.py` 全部通过（字段提取/契约保留、LIVE 时间与离线清封面、下载去重与 URL 变化、离线保留头像、快照、失败不伪造封面、页面解析）。
4. **严格区分封面与头像**：未开播房间不显示封面，只显示头像/首字占位与“未开播 · 不展示直播封面”；直播中若无真实缓存封面，显示“封面暂不可用”，绝不回退头像冒充封面。

### 3.2 未完成 / 风险披露

- 授权的测试房间（`95694179922`、`141601416352`、`814607739589`、`639931851799`、`646379392926`）在探测时**全部离线**；公开发现的 `369324308707` 直接探测 `status=4`。
- 因此：**“直播中目标房间直接响应的 `data.data[0].cover` 字段”尚未在授权在线房间实机确认**；当前 live 封面结构证据来自真实响应中的 `similar_rooms[].room` 直播对象与 CDN 下载证据。未录制任何直播间内容。
- 该缺口不影响离线/未开播正确性，也不影响失败时安全占位；但上线前建议用一间**已授权且正在直播**的测试房间补一次端到端确认（解析→缓存→监控页展示→录制历史快照）。若届时字段缺失或不稳定，界面会按设计显示“封面暂不可用”，不会伪造封面。

## 4. 数据库变更决策与兼容性

- **最终决策：不修改数据库 Schema**，`SCHEMA_VERSION` 保持 `v5`，未新增 `recordings.cover_path`，`db.py` 零改动。
- 依据用户意见“如现有架构可通过更简单安全方式保存封面路径，应优先选择风险更低方案”：历史封面使用以 `recording_id` 命名的确定性侧车文件 `{data_dir}/covers/recordings/{recording_id}.jpg`；直播封面/头像缓存位于 `{data_dir}/cache/covers/live/...`、`{data_dir}/cache/avatars/...`。旧记录或缺失文件统一显示占位。
- 因无 Schema 变更，未执行生产库备份/迁移/恢复演练；现有数据库文件未被修改，旧版本数据天然兼容，回滚不涉及数据库。
- 备份/恢复既有功能回归见 `tests/test_backup.py` 等（全量回归通过）。未定位到本机生产运行库文件，未对任何用户数据做写入/清理。

## 5. 窗口融合、DPI 与 Windows 行为验收

### 5.1 方案结论：采用批准的“原生标题栏回退”

- 未启用 `FramelessWindowHint`：当前窗口为 Qt 标准原生窗口（`frameless=false`，存在 `WS_CAPTION` 与 `WS_THICKFRAME`），保留系统标题栏与全部系统窗口能力。
- 44px 应用标题区位于原生标题栏下方，内含品牌与全局状态胶囊；没有重复放置最小化/最大化/关闭按钮，避免与原生控件重复。
- 理由：UI 2.0 重点是界面与业务保护，无边框自绘在 Windows 下需额外处理 DPI 命中测试、Snap、多屏与任务栏，风险高；按用户“不稳定时回退原生标题栏”的批准边界选择稳定回退方案。

### 5.2 五档缩放验证（Windows 平台插件，`dpi_verify.log`）

系统基准为 150% DPI，测试通过进程级 `QT_SCALE_FACTOR` 归一化得到目标设备像素比，未修改系统显示设置；窗口用 `WA_DontShowOnScreen` 创建真实 HWND，不抢占前台。

| 目标缩放 | 设备像素比 | 窗口尺寸 | 应用标题区高 | 侧栏宽 | 12 页切换 | 最大化/还原 | 原生标题栏/可缩放边框 |
|---|---|---|---|---|---|---|---|
| 100% | 1.0 | 1280×820 | 44 | 212 | 全部正确 | PASS | true / true |
| 125% | 1.25 | 1280×820 | 44 | 212 | 全部正确 | PASS | true / true |
| 150% | 1.5 | 1280×820 | 44 | 212 | 全部正确 | PASS | true / true |
| 175% | 1.75 | 1280×820 | 44 | 212 | 全部正确 | PASS | true / true |
| 200% | 2.0 | 1280×764（按可用工作区收窄） | 44 | 212 | 全部正确 | PASS | true / true |

- 五档真实 Windows 窗口渲染截图（不激活窗口 `active=False`）：`_audit/ui2_p2_20261227/dpi/real-overview-dpr{1,1.25,1.5,1.75,2}.png`；人工查看 100% 与 200% 截图，中文、指标卡、双栏区域无重叠/裁切，200% 下通过滚动区访问完整内容。
- 窄窗紧凑侧栏（64px）在 1024 宽离屏截图 `screens/compact-overview-dark.png` 验证；DPI 初测在系统 150% 基准下叠加高倍率导致逻辑屏宽 <1100 时亦自动折叠（日志见 `dpi_verify.log` 早期轮次）。
- 窗口原生行为边界：拖动、缩放、任务栏、Alt+F4、Windows 11 Snap 由系统原生标题栏/边框处理，代码不接管非客户区消息；自动化验证了标准样式位、可缩放边框与最大化/还原，未在前台人工逐项操作拖动、Snap 布局面板与 Alt+F4。候选包可交用户在真实桌面手动复核；若需真正的无边框融合标题栏，应作为独立课题再验证，本次未声称已实现。

## 6. 业务逻辑保护和回归测试

- 最终全量回归（提交 `c487408` 工作区；Python 3.12.16 / pytest 9.2.0 / PySide6 6.12.0）：**725 passed in 285.94s，stderr 0 字节，无崩溃/无挂起**（日志 `_audit/ui2_p2_20261227/final_full_tests_v3.log`、`.err`）。
- 覆盖：应用启动/关闭、主播增删改与自动监控默认开启、监控状态机、自动录制与手动停止抑制/下播恢复、录制任务、分段与自动封装、录制历史、录制库、自动化规则、统计、日志、设置、备份恢复、解析契约、封面服务、主题三态、12 视图组件、UI 规范与性能预算等。
- 关键回归修复：
  - `test_app.py` 全量串跑曾因 `TaskManager.is_running()` 跨线程 future 等待挂起；改为无阻塞运行快照后 `test_task_manager.py + test_app.py` 55 项 67.16s 通过。
  - **全量回归中暴露并修复的原生崩溃**：首轮 `final_full_tests.log` 在 98% 时异常中止（`final_full_tests.err` 记录为原生访问冲突/Aborted），第二轮 `final_full_tests_v2.log` 在 `test_backup.py::test_application_startup_applies_restore` 的关闭阶段中止。定位到 `theme.apply_title_bar()` 通过 `ctypes.windll` 调用 `DwmSetWindowAttribute`/`SetWindowPos` 时**未声明 argtypes/restype**，在 64 位 Windows 上 `HWND` 被 ctypes 默认按 32 位 `c_int` 转换（截断/符号扩展），向系统传入无效窗口句柄，造成间歇性原生访问冲突；同时 `_refresh_postprocess_rows()` 在每次刷新时调用 `_about_info()->settings_service.load()`，使 UI 高频刷新路径存在不必要的同步设置读取。
  - 修复（`c487408`）：`_title_bar_apis()` 使用 `ctypes.WinDLL` 显式声明 `HWND/DWORD/c_void_p/long`、`SetWindowPos` 的 `HWND/HWND/int×4/UINT` 原型；移除 `_refresh_postprocess_rows()` 内对关于页信息的刷新（仍保留进入“关于”页时刷新）。修复后定向组合 `test_backup + test_ui2_pages + test_ui_theme + test_ui_ux_v110` = 28 passed；随后全量回归 725 passed、stderr 0。两次失败日志均保留在审计目录，未删除证据。
- 测试预期调整仅限 P1 v2 已批准的新色板/尺寸令牌（`test_ui_theme.py`、`test_ui_ux_v110.py`），未删减业务断言；新增 `test_cover_service.py`(7)、`test_ui2_pages.py`(3)。

### 风险与后续建议

1. 补一次授权在线直播间的真实封面端到端验证（见 §3.2）。
2. 正式部署前，用户可在候选包上人工确认系统原生标题栏下的窗口拖动/缩放/Snap/Alt+F4 与任务栏体验。
3. 若希望进一步实现 44px 真正融合系统标题栏，需要单独的无边框 Windows 适配验证，不在本次已交付范围内。

## 7. 回滚说明

- **不部署候选**：继续使用 v1.1.0 正式版；候选目录不影响现有安装。
- **代码回滚（非破坏性）**：在 `develop/v1.2` 本地依次 `git revert c487408`（标题栏/刷新修复）、`git revert df94339`（UI 2.0）、`git revert d7a122d`（封面链路），再按需重新构建；不要 reset/force push。三个提交相对 P1 `e4e87ff` 可分别回退。
- **数据回滚**：本次无数据库 Schema 变更与数据迁移，无需回滚 SQL；如需清理运行缓存，仅可删除 `{data_dir}/cache/covers/`、`{data_dir}/cache/avatars/`、`{data_dir}/covers/recordings/`（用户明确要求前不主动删除）。
- **候选包回退**：不替换正式版即可；候选 ZIP 独立存放于新目录 `v1.2.0-rc.1`，旧 `rc.1`/`rc.2` 未改动。

## 8. 证据索引（仓库内）

- 视觉截图（12 视图 × 深浅 = 24 张 + 紧凑侧栏 1 张）：`_audit/ui2_p2_20261227/screens/`
- DPI 真实窗口截图与日志：`_audit/ui2_p2_20261227/dpi/`、`dpi_verify.log`、`real_show_shot.log`
- 封面真实探测/CDN 证据：`_audit/ui2_p2_20261227/cover_probe*.log`、`cover_probe_report.json`、`cdn_probe_report.json`
- 最终全量回归日志：`_audit/ui2_p2_20261227/final_full_tests_v3.log` / `.err`（725 passed in 285.94s）；失败与诊断证据保留：`final_full_tests.log/.err`、`final_full_tests_v2.log/.err`、`workflow_only.log/.err`、`backup_only.log/.err`
- 构建日志：`_audit/ui2_p2_20261227/build_candidate_final.err`（最终 `c487408` 构建）；候选 ZIP：`_audit/ui2_p2_20261227/candidate/` 与 `02-Releases/Candidates/v1.2.0-rc.1/`；`_audit/ui2_p2_20261227/candidate/superseded_df94339_build/` 保留修复前首包（不用于交付，仅作审计证据）
- 打包冒烟数据目录：`_audit/ui2_p2_20261227/smoke_packaged_final_data/data/logs/app.log`（`应用初始化，版本=1.2.0-rc.1`、使用包内 FFmpeg）
- 截图脚本：`_audit/ui2_p2_20261227/capture_all_pages.py`、`dpi_verify.py`、`real_show_shot.py`、`smoke_app.py`

> 说明：截图中的“演示主播/演示录制行”来自临时数据目录的视觉验收夹具，不代表真实主播、真实录制记录或真实直播封面；真实封面探测数据仅用于 CDN 与字段结构证据，未写入生产数据。