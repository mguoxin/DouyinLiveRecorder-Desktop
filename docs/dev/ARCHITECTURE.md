# 架构说明

## 1. 技术栈

- Windows 桌面 GUI：Python 3.12 + PySide6 Widgets（Qt 6），非 Electron / 非 Web 前端。
- 网络与解析：httpx（HTTP/2）+ urllib 回退；抖音接口解析与公开页 React Flight 回退。
- 媒体：内置 FFmpeg 子进程（LGPL 共享构建），`-c copy` 无损封装。
- 存储：SQLite（Schema v5，WAL 模式），DPAPI 本机加密凭据。
- 打包：PyInstaller 6 onedir 便携目录 → ZIP。

## 2. 分层与依赖方向

```text
presentation/     Qt 控件、12 视图、主题、托盘、通知；只处理 UI 状态与信号
      │
application/      Application 组合根与业务服务：
      │            MonitorService、RecordingService、PostProcessService、
      │            CoverService、ArchiveService、RecordingLibraryService、
      │            RuleEngine、StatisticsService、SettingsService、MediaProbe
      ▼
domain/           Room、RoomState、ParseResult、Recording、归档/自动化规则与查询模型
      │
douyin/ + core/   输入识别（entry_resolver）、解析器/契约/签名、TaskManager（asyncio 监控）
infrastructure/   SQLite、备份恢复、HTTP/代理、DPAPI、FFmpeg/进程、磁盘、日志脱敏、诊断
```

约束：

- UI 不直接联网解析或启动 FFmpeg；通过服务信号刷新界面。
- `application/` 不依赖 Qt 控件，只通过 Qt `Signal`/`QObject` 发出状态通知。
- 抖音接口字段兼容留在 `douyin/`；业务层只依赖标准化 `ParseResult`/`RoomSnapshot`/`ParseDetail`。
- 数据库迁移集中在 `infrastructure/db.py`；浏览器/界面层不直接改 Schema。

## 3. 关键模块

| 模块 | 职责 |
| --- | --- |
| `application/app.py` | 组合根：解析数据目录、初始化日志/DB/服务/主窗口、启动恢复、关闭顺序 |
| `application/monitor_service.py` | 房间输入识别、增改删、监控启动/停止、与 `TaskManager` 对接 |
| `core/task_manager.py` | 独立 asyncio 线程运行每房间监控任务，维护线程安全运行快照 |
| `application/recording_service.py` | 录制命令串行队列、FFmpeg 生命周期、分段/续录、终态落库、任务指标 |
| `application/postprocess_service.py` | 录制完成后自动无损封装、状态机、重试、崩溃恢复 |
| `application/cover_service.py` | 直播封面/头像后台下载缓存、URL 变化更新、历史快照侧车文件 |
| `application/archive_service.py` | 可选归档任务、重试与安全删除源文件闸门 |
| `application/recording_library_service.py` | 录制库标签/收藏/备注/删除（移入回收站）与一致性检查 |
| `application/rule_engine.py` | 自动化规则执行与运行历史 |
| `infrastructure/ffmpeg.py` | FFmpeg 命令构建、启动、q→terminate→kill 有界停止、stderr 诊断 |
| `infrastructure/backup.py` | SQLite Online Backup 一致性备份、恢复登记与失败现场保护 |
| `infrastructure/credential_store.py` | Windows DPAPI Cookie 加密读写 |

## 4. 线程模型

| 执行体 | 职责 | 禁止事项 |
| --- | --- | --- |
| Qt/GUI 线程 | 控件、对话框、信号展示；发起轻量后台解析 | 不同步等待网络、FFmpeg 或长数据库备份 |
| MonitorWorker（asyncio 线程） | 每房间监控任务、HTTP 解析调度、状态更新 | 不直接操作 Qt 控件 |
| `dlr-recording` | 串行处理录制命令、轮询进程、停止、活动表与数据库终态 | 不同步调用流解析器 |
| `dlr-stream-resolve-*` | 仅执行续录解析并完成 Future | 不修改活动录制/数据库/Qt |
| `dlr-room-resolve-*` | 添加/编辑房间的资料解析 | 不读写控件，结果由主线程取回 |
| `dlr-cover`（默认 2 线程） | 封面/头像下载、解码校验、落盘、历史快照 | 失败不得抛到监控/录制线程 |
| FFmpeg stderr 排空线程 | 持续读取 FFmpeg 输出并写有界诊断日志 | 不做录制状态决策 |
| 媒体探针/归档/后处理线程 | 抽帧/探测/封装/归档 | 不接管 FFmpeg 录制进程生命周期 |

### 录制状态不变式

1. 活动表中的房间表示仍有未完成录制会话或正在等待续录。
2. 最终分段先 `finish_recording()`、关闭流并注销进程，再从活动表移除，最后发送 `recording_finished`。
3. `recording_finished(scope="segment", will_retry=False)` 表示历史终态已提交；UI 在此时刷新历史。
4. 自动续录的中间分段可发 `will_retry=True`，活动会话保留。
5. 每个活动录制最多一个续录解析 Future；管理线程轮询后串行应用。
6. 停止/关闭后迟到的解析结果不得启动新进程。
7. 进程退出无法确认时不得在同一输出路径重启，保留错误交人工处理。

## 5. 数据与进程生命周期

- 应用关闭顺序：停止 UI 刷新/监控 → 停止录制（等待 FFmpeg 收尾）→ 停止后处理/归档/媒体线程 → 关闭 CoverService 线程池 → 关闭数据库。
- 启动恢复：处理待恢复备份 → 打开数据库/迁移 → 启动后处理/归档恢复 → 回填遗留 `recording` 为 `interrupted` → 清理身份匹配的遗留 FFmpeg → 恢复主播监控。
- 单实例：Windows 命名互斥量；进程终止前不提前释放。
- 打包数据目录固定为 EXE 同级 `data\`；`DLR_DATA_DIR` 指定基准目录（其下创建 `data\`）；源码运行默认当前工作目录。

## 6. UI 2.0 架构

- `presentation/theme.py`：v2 语义色令牌、三态 `ThemeManager`（`dark/light/system`）、40+ 项 QSS 统一覆盖。
- `presentation/main_window.py`：原生标题栏窗口（不启用 FramelessWindowHint）；不保留顶部横幅，212px 侧栏（<1100px 收窄为 64px 图标态）底部整合全局运行状态胶囊与主题切换；12 视图导航；信号到页面的合并刷新。
- `presentation/pages.py`、`v2_pages.py`、`overview_page.py`、`library_page.py`、`automation_page.py`、`stats_page.py`：各业务视图。
- 封面/头像显示严格区分：`CoverService.current_path("cover", room_id)` 与 `current_path("avatar", room_id)` 分目录；未开播不显示封面。

## 7. 相关文档

- [录制引擎集成](RECORDING_ENGINE.md)
- [FFmpeg 生命周期](FFMPEG_LIFECYCLE.md)
- [数据库结构](DATABASE.md)
- [构建与发布](BUILD_AND_RELEASE.md)
- [测试](TESTING.md)
- UI 2.0 详细设计与验收：`docs/design/UI2_DESIGN_PLAN.md`、`docs/design/UI2_P2_ACCEPTANCE_REPORT.md`