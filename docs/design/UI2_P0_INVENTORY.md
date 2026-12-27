# UI 2.0 · P0 现状盘点

- 盘点日期：2026-12-27
- 源码基线：`C:\Users\kglpl\Desktop\DouyinLiveRecorder\01-Project\DouyinLiveRecorder-Desktop`
- Git 基线：`develop/v1.2` @ `69dd46b`（工作区已跟踪文件干净；未跟踪的历史证据目录未改动）
- 范围：只盘点 UI 层（`src/dlrecorder/presentation/`）与业务层的调用边界。项目接管审计（`docs/audit/LEAD_TAKEOVER_AUDIT_20261227.md`）已有可靠证据，不重复。
- 结论定位：现有 UI 是“已可用、较整洁的后台式界面”；要做成商业桌面产品质感，需要换的是**壳层（标题栏+导航）、页面骨架、层级语言与组件密度**，而不是重写业务。

---

## 1. 技术栈与运行形态

| 项目 | 现状 |
| --- | --- |
| GUI 框架 | PySide6（Qt Widgets），QSS 模板驱动样式；无 QML / WebView |
| 窗口 | 单个 `MainWindow`，系统原生标题栏（`DwmSetWindowAttribute` 仅改深色标题栏颜色），非无边框 |
| 默认尺寸 | 1120×780，最小 1024×640（按屏幕可用区下调） |
| DPI | 运行时设置高 DPI 策略；小屏/高缩放通过中央 `QScrollArea` 兜底 |
| 导航 | 左侧 `Sidebar`（224px，可折叠至 64px，宽度动画）+ 顶部 breadcrumb / 连接胶囊 / 刷新按钮 + `QStackedWidget` 页面容器 + 底部状态栏 |
| 主题 | `ThemeManager`，模式 `system / light / dark`（默认 dark）；`ThemeTokens` 数据类 + 单个 `_QSS` 模板；切换时重建样式并 re-polish，后台监控/录制不受影响 |
| 字体 | UI：Microsoft YaHei UI 9.5pt；等宽：Cascadia Mono（时间、大小、路径） |
| 图标 | `icons.py` 自绘图标集（`logo_pixmap()` / `pixmap()` / `icon()`），非字体图标，无外部依赖 |
| 动效 | `motion.py`（侧栏宽度动画、Toast 淡入淡出、状态呼吸点），轻量、可关闭 |

---

## 2. 源码结构与体量（presentation 层）

| 文件 | 行数 | 职责 |
| --- | ---: | --- |
| `theme.py` | 1400 | `ThemeTokens`（DARK/LIGHT）、Spacing/Radius/Layout/Typography 常量、`_QSS` 样式模板、`ThemeManager` |
| `main_window.py` | 2006 | 窗口壳、页面装配、业务信号↔UI 槽（`_on_*` 约 50 个）、刷新节拍（`_on_tasks_tick`）、退出流程 |
| `pages.py` | 1729 | `Sidebar`、`RoomsPage`、`TasksPage`、`HistoryPage`、`LogsPage`、`SettingsPage` |
| `widgets.py` | 2687 | `SettingsPanel` 与全部表单弹窗：`AddRoomDialog`、`ResolveResultDialog`、`RoomEditDialog`、`RecordingHistoryDialog`、`PostProcessDetailDialog` 等 |
| `library_page.py` | 1251 | 录制库：检索/筛选/列表/详情/标签/主播档案/AI 删除确认等 |
| `overview_page.py` | 672 | 总览：KPI 卡片、正在录制、最近录制、环境信息、动态 |
| `stats_page.py` | 668 | 统计：摘要 KPI、趋势图、排行、分布 |
| `automation_page.py` | 617 | 自动化规则列表 + `_RuleDialog` 规则编辑 |
| `components.py` | 580 | `PageHeader`、`SectionCard`、`StatCard`、`StatusBadge`、`StatusPillDelegate`、`Spinner`、`Toast`、`IconButton`、`ToggleSwitch`、`EmptyState`、`ConfirmDialog`、`ThemedDialog` |
| `icons.py` | 525 | 自绘图标与 Logo |
| `notification_center.py` | 243 | 通知中心/事件记录 |
| `metrics_panel.py` | 210 | `SparklineWidget` / `MetricsPanel`（速度曲线） |
| `tray.py` | 81 | 系统托盘 |
| `window_trace.py` / `motion.py` | 54 / 75 | 窗口诊断与动效 |
| **合计** | **约 11100 行** | 其中 ~90% 是布局与样式代码，业务逻辑不在 UI 层 |

相关测试：`tests/test_ui_ux_v110.py`（504 行）、`tests/test_v110_workflow.py`（617 行）、`tests/test_ui_theme.py`、`tests/test_window_trace.py`。这些测试对部分 `objectName`、按钮文案、空状态文案、主题 Token 有断言，是 P2 的硬约束。

### UI 与业务层的边界

- 页面类均为**被动视图**：业务侧只调用 `set_rows / set_tasks / set_postprocess_rows / set_runtime_info / set_environment …` 推数据；用户操作通过 Qt Signal（如 `room_selected`、`postprocess_retry_requested`、`theme_mode_requested`）交由 `main_window._on_*` 调用 application/service 层。
- `main_window.py` 承担“控制器/装配器”角色（约 2000 行中一半是业务事件处理），是 UI 与业务唯一的汇合点。
- 主题、图标、布局常量只被 presentation 引用；`theme.py` 中没有业务逻辑。
- 结论：**可以只改 presentation 层 + `main_window` 壳层装配完成 UI 2.0**，不需要触碰 domain/application/infrastructure、数据库结构和设置表结构。

---

## 3. 页面、弹窗与子窗口清单（现状）

### 3.1 主导航页面（9 个）

| # | 导航项 | 类 / 文件 | 主要内容 | 现有入口/动作 |
| --- | --- | --- | --- | --- |
| 1 | 总览 | `OverviewPage` / overview_page.py | 运行横幅、4+5 张 KPI 卡、正在录制、最近录制、系统与运行环境、最近动态 | 打开录制目录、添加主播、查看全部 |
| 2 | 主播管理 | `RoomsPage` / pages.py | 搜索/筛选、主播表格、右侧或下方详情、监控/录制状态 | 添加主播、编辑、删除、开始/停止监控、开始/停止录制、自动策略、自动录制开关、打开录制目录、批量选择 |
| 3 | 录制任务 | `TasksPage` / pages.py | 实时录制任务表、后处理（自动封装）状态表 | 刷新、打开录制目录、查看详细错误、查看原始文件、重新封装 |
| 4 | 录制历史 | `HistoryPage` / pages.py | 搜索、状态筛选、历史表格、选中详情条 | 刷新、打开录制目录、查看详情、打开原始/封装文件、定位文件、重新封装 |
| 5 | 录制库 | `LibraryPage` / library_page.py | 搜索、日期/状态/归档/收藏/标签/排序筛选、录制列表、详情（封面/备注/标签/主播档案）、容量与一致性 | 刷新、一致性检查、打开所在目录、打开文件、收藏、编辑标签…、主播档案…、删除所选…、更多、提取媒体信息、保存备注 |
| 6 | 自动化 | `AutomationPage` / automation_page.py | 规则列表（启用/停用、类型、范围、时间、优先级） | 刷新、新增规则、编辑、启用/停用、删除 |
| 7 | 统计 | `StatsPage` / stats_page.py | 时间范围切换、摘要指标、趋势、排行、分布 | 刷新/时间范围 |
| 8 | 运行日志 | `LogsPage` / pages.py | 日志文本视图、级别着色 | 清空显示、打开日志目录、复制错误 |
| 9 | 设置 | `SettingsPage` / pages.py + `SettingsPanel` | 左侧 6 分区：外观 / 录制与监控 / 存储与归档 / 账户与 Cookie / 运行环境与版本 / 诊断与数据安全 | 保存设置、备份数据、恢复备份、导出诊断报告…、FFmpeg 浏览/检测、主题模式等全部设置项 |

> 说明：任务书列出的“直播监控”“自动封装与媒体处理”“关于及版本信息”目前**不是独立页面**：直播监控分散在总览/主播管理，自动封装是录制任务与录制历史中的区块/列，“关于及版本”是设置页的一个分区。P1 方案将把它们升级为独立视图（只聚合现有数据与入口，不新增业务能力）。

### 3.2 弹窗 / 对话框（主要）

| 弹窗 | 位置 | 用途 |
| --- | --- | --- |
| `AddRoomDialog` | widgets.py | 输入分享内容/链接/标识 → 解析 → 添加主播 |
| `ResolveResultDialog` | widgets.py | 展示解析结果并确认添加 |
| `RoomEditDialog` | widgets.py | 编辑主播显示名/标识 |
| `RecordingHistoryDialog` | widgets.py | 单个主播的历史录制记录 |
| `PostProcessDetailDialog` | widgets.py | 封装详情：命令、退出码、日志、历次尝试 |
| `SettingsDialog` + `SettingsPanel` | widgets.py | 独立设置窗口（与设置页共用面板） |
| `_RuleDialog` | automation_page.py | 新增/编辑自动化规则（名称、范围、类型、优先级、时段、标签） |
| `_TagDialog` | library_page.py | 编辑录制标签 / 新建标签 |
| `_AnchorProfileDialog` | library_page.py | 主播档案（简介、头像路径、备注） |
| `ConfirmDialog` | components.py | 通用确认 / 危险操作二次确认 |
| 导出诊断进度框 | main_window.py | 后台导出诊断报告进度 |
| `NotificationCenter` / `Toast` | notification_center.py / components.py | 事件通知与轻提示 |
| `TrayController` | tray.py | 托盘菜单与最小化到托盘 |

---

## 4. 现有设计系统（theme.py）摘要

- **主题模式**：`system / light / dark`，默认 dark。`system` 监听系统配色变化。
- **深色 Token（现有）**：bg `#0F141B`、sidebar `#121821`、surface `#151C26`、accent `#3B82F6`；等宽字体 Cascadia Mono；正文 Microsoft YaHei UI 9.5pt。
- **浅色 Token（现有）**：bg `#F5F7FA`、surface `#FFFFFF`、accent `#2563EB`。
- **间距**：4px 刻度；**圆角**：4–12px；**布局**：`SIDEBAR_WIDTH 224`、`SIDEBAR_COLLAPSED_WIDTH 64`、`TOPBAR_HEIGHT 54`、`PAGE_MARGIN_X 24`、`CARD_RADIUS 10`、`CONTROL_HEIGHT 34`、`ROW_HEIGHT 48`、`COMPACT_BREAKPOINT 1100`。
- **字号**：10–24px；**样式**：单个 `_QSS` 字符串模板，按 `objectName` / 属性选择器着色（如 `#Sidebar`、`QPushButton[nav="true"]`、`QFrame#TrayCard`）。
- **组件资产**：`StatusBadge`、`ToggleSwitch`、`IconButton`、`Toast`、`Spinner`、`EmptyState`、`SparklineWidget`、`PageHeader`、`SectionCard`、`StatCard` 已具备，但样式规则散落在 1400 行 QSS 中，缺少结构化 Token 分层（原始色 / 语义色 / 组件变量）。

---

## 5. 现状问题与差距（证据驱动）

| 编号 | 问题 | 证据 |
| --- | --- | --- |
| UI-P0-01 | **窗口标题栏与主体割裂**：系统标题栏颜色由 DWM 单独设置，与左侧深色导航、浅色内容区在视觉上形成 2–3 层色带，缺少统一窗口栏 | 现有窗口截图顶部（`_audit/ui_ux_v110/after/after-dark-overview.png`、`after-light-overview.png`）与 `main_window.py` 原生标题栏实现 |
| UI-P0-02 | **层级冗余**：面包屑（工作台 / 总览）+ 英文 eyebrow（OVERVIEW）+ 大标题 + 说明文字，一屏要读 4 层标题 | 截图：overview / settings / library 顶部 |
| UI-P0-03 | **卡片堆叠与机械化布局**：总览页一次铺 4+5 张 KPI 卡，其中 5 张长期显示 0；每个页面都是“大标题 + 卡片/表格堆叠”，视觉节奏单一 | `after-dark-overview.png`；overview_page.py KPI 网格；各页 `SectionCard` 用法 |
| UI-P0-04 | **状态色块过重**：大量实心蓝/绿胶囊（运行正常、自动录制已开启、托盘可用、录制中、已完成、待归档…）同时出现，信号被稀释 | `after-dark-overview.png`、`after-dark-library.png` |
| UI-P0-05 | **任务书页面模型缺独立入口**：直播监控、自动封装与媒体处理、关于及版本信息没有独立导航项（后两者分别是区块/列与设置分区） | 第 3 节清单；`Sidebar.GROUPS` |
| UI-P0-06 | **窄宽度/高 DPI 裁剪（历史截图证据）**：1024 宽时历史表格需横向滚动；录制库详情面板按钮文字被裁剪（“保存”显示为“保…”）；统计页副标题曾出现孤字换行 | `after-dark-library.png` 右下按钮；`docs/audit/LEAD_TAKEOVER_AUDIT_20261227.md` 中 L-03 记录 |
| UI-P0-07 | **设计 Token 未分层**：原始色值、语义色、组件色混在 `ThemeTokens` 与 QSS 模板里，改一个状态色需要全文搜索；阴影/圆角/焦点环无统一规范 | `theme.py` `_QSS` 模板 |
| UI-P0-08 | **侧栏底部信息过密**：托盘状态卡 + 主题三态切换 + 版本文字占据侧栏底部约 130px，压缩导航空间；三态切换仅图标，可发现性一般 | `after-dark-overview.png` 左下 |
| UI-P0-09 | **状态反馈/空态/加载样式不完整**：有 Toast/EmptyState/Spinner，但缺少统一的骨架屏/局部加载、危险按钮、表格选中态与批量操作栏规范 | `components.py`、各页面截图 |
| UI-P0-10 | **窗口控制与系统交互保持原生但无融合**：未做窗口栏融合；任务书要求“尽可能融合”，需要以技术可行性为前提设计 | 第 1 节窗口现状 |

已修复项（不再重复）：150% DPI 空状态说明文字被按钮遮挡（L-03，已在 `848f132` 修复并有 `_audit/lead_audit_20261227/ui_fixed_150/` 截图证据）。

---

## 6. 可复用资产 vs 需要重做的资产

**可复用（保留 API/行为，仅换皮与精修）**
- `icons.py` 自绘图标机制与 Logo（统一 16px 网格、1.6px 线宽、currentColor）。
- `ThemeManager` 的主题模式持久化与运行时切换机制（后台任务零影响，有测试覆盖）。
- `ThemedDialog`、`ConfirmDialog` 的模态/ESC/返回值语义；`Toast`；`NotificationCenter`；`TrayController`；`motion.py`；`SparklineWidget`。
- 页面类的公开 `set_*` 数据接口与 Signal（避免牵动 `main_window` 业务槽）。
- `_audit/`、`HANDOVER_20261227/`、`Submission_Package/` 等历史证据目录只读。

**需要重做/新增**
- 窗口壳：融合标题栏（应用标识 + 全局状态 + 搜索/命令入口 + 窗口控制）、侧栏（分组、选中态、底部精简）、状态栏。
- Token 体系：原始色 → 语义色 → 组件变量三层，深浅两套完整值；扩展 `ThemeTokens` 字段（保持旧字段兼容）。
- 基础组件：按钮/输入/下拉/开关/复选、表格与行选中、状态标签（弱化）、进度条、空态、加载态、菜单/弹出层、对话框框架。
- 页面骨架：每类页面一种专属骨架（见 P1 设计方案），替换“大标题 + 卡片堆叠”。
- 独立视图：直播监控、自动封装、关于。

---

## 7. 保护边界与风险提示

1. **测试约束**：`test_ui_ux_v110.py` / `test_v110_workflow.py` 断言了部分 `objectName`、按钮文字、空状态文案与主题 Token。P2 迁移时保留这些接口；如确需重命名，必须同步修改测试本身（不是放松断言），并单独提交说明。
2. **设置零破坏**：不改设置表结构、不删除任何设置项；主题模式 `system/light/dark` 语义保持不变。若窗口融合需要新增“使用原生标题栏”兜底开关，只作为隐藏环境变量/恢复项，不改变现有设置默认行为。
3. **后台任务连续性**：主题切换、页面切换、标题栏重绘都不得触发监控/录制/封装重启；相关逻辑只在 presentation 层。
4. **高 DPI**：100%–200% 逐档截图验收；最小窗口 1024×640 不出现横向滚动与文字裁剪。
5. **标题栏风险**：自绘标题栏可能影响 Snap、拖动、最大化、多显示器 DPI 切换；必须在 P2 做技术验证并保留原生标题栏自动回退。
6. **数据保护**：不触碰 `dist/DouyinLiveRecorder/data/`、用户配置与录制历史、`HANDOVER_20261227`、`_audit/`、正式发布物 `v1.1.0` 与既有候选版本。

---

## 8. 本轮盘点依据

- 源码：`src/dlrecorder/presentation/*.py`（行数见第 2 节，2026-12-27 实测）。
- 截图证据：`_audit/ui_ux_v110/after/after-{dark,light}-*.png`、`Submission_Package/03_Feature_Screenshots/candidate_rc1/`。
- UI 测试：`tests/test_ui_ux_v110.py`、`tests/test_ui_theme.py`、`tests/test_window_trace.py`、`tests/test_v110_workflow.py`。
- 接管审计：`docs/audit/LEAD_TAKEOVER_AUDIT_20261227.md`。