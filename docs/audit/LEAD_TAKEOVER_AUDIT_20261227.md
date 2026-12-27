# 接管审计报告（新主开发独立核验）

- 审计日期：2026-12-27（Asia/Shanghai）
- 审计人：豆包工作（新任唯一开发负责人）
- 审计对象：`C:\Users\kglpl\Desktop\DouyinLiveRecorder\01-Project\DouyinLiveRecorder-Desktop`
- 代码基准：`bd02862d961915664eb1672371a08a2dbcd096b2`（`candidate/v1.1.1-rc.1`，`v1.1.0-3-gbd02862`）
- 审计方式：通读 TRAE 交接档案 + 独立阅读源码 + 独立复跑测试 + 独立真实网络只读探测 + 独立复核发布包/真实录像/数据库/UI 截图
- 结论口径：PASS / CONDITIONAL_PASS / FAIL；未独立验证的一律不标 PASS

---

## 0. 审计结论（先看这里）

**总体结论：CONDITIONAL_PASS（可以接管，但附条件）。**

- 核心链路（监控 → 录制 → 自动封装 → 历史/数据库）是**真实、成体系的工程实现**，不是套壳脚本；未发现确认的 P0 级核心功能缺陷。
- v1.1.0 正式版的真实直播录制证据经独立复核**真实有效**（文件哈希、FFmpeg 解码、时长、数据库记录全部对上）。
- 但项目**尚不能称为“完全成熟稳定”**：候选版 `v1.1.1-rc.1` 的真实开播闭环仍为 BLOCKED；全量回归存在 1 项时序型不稳定测试（本次独立复跑 712/713，TRAE 交接运行 713/713）；真实多房间并发、24h 长稳、真实断网续录等未验证。
- UI 存在已确认的可见缺陷：150% DPI 下“录制任务”“录制历史”空状态说明文字被按钮遮挡/裁剪（候选包截图为证）。
- 交接档案整体可信度高，但有 **2 份文档缺失**、**2 处描述与源码不符**、README 测试口径过于绝对，需更正。

| 维度 | 评级 | 依据摘要 |
| --- | --- | --- |
| 仓库/Git/发布物真实性 | PASS | HEAD、标签、SHA-256、bundle 独立复核一致 |
| 核心链路实现完整性 | PASS | 监控/录制/封装/解析/DB 源码逐模块实读，均有实质实现 |
| 真实直播证据（v1.1.0 正式包） | PASS | 62 分钟实录 TS/MP4 哈希、解码、DB 三方可互证 |
| 真实直播证据（v1.1.1-rc.1 候选） | BLOCKED | 2026-12-22 未开播；今日复查两个授权房间仍未开播 |
| 自动化回归稳定性 | FAIL（当前） | 全量运行 1/713 时序失败，README“713 passed/0 failed”不成立为稳定事实 |
| 解析能力 | CONDITIONAL_PASS | 今日真实探测 4/4 房间成功；3 类入口受平台限制，1 类缺真实样本 |
| 自动录制（多房间/长稳） | CONDITIONAL_PASS | 单房间真实证据充分；真实多房间、24h、当前版本真实断网未验证 |
| 自动封装 | PASS | 代码+测试+真实 62 分钟封装产物独立复核一致 |
| UI 与交互 | CONDITIONAL_PASS | 整体完成度高；空状态高 DPI 裁剪为已确认缺陷 |
| 数据库/配置兼容 | PASS | Schema V5 迁移带备份/回滚/校验，测试通过 |
| 版本/发布治理 | CONDITIONAL_PASS | 有标签与归档纪律；master 停在 v1.0.0、分叉分支、无自动更新/安装器 |

---

## 1. TRAE 交接档案核验

### 1.1 档案清点

| 项目 | 交接声明 | 独立核验 |
| --- | --- | --- |
| 档案目录 | `HANDOVER_20261227/` | 存在 |
| 文档 | 9 份（含 HANDOVER-REPORT、TEST-STATUS） | **仅 7 份**；缺 `HANDOVER-REPORT.md`、`TEST-STATUS.md` |
| Git 恢复点 | `evidence/repo-bundle-20261227.bundle` | 存在，`git bundle verify` 通过：完整历史，含 HEAD `bd02862` 与 9 个标签 |
| 交接待测日志副本 | `evidence/handover_pytest_20261227.log` | **缺失**；实际日志在 `_audit/handover_pytest_20261227.log`，末行 `713 passed in 708.47s (0:11:48)` |
| 工作区已跟踪修改 | 0 | 0（`git status --short --untracked-files=no` 为空），0 stash |
| HEAD / 分支 | `candidate/v1.1.1-rc.1` @ `bd02862` | 一致 |
| 未跟踪文件 | 4499 个（4495 在 `_audit/`） | 数量级一致（本轮审计新增前后有差异）；不得 `git clean` |

### 1.2 与源码不符的描述（需要更正）

1. **KI-01 静态根因描述错误。**
   - 交接档案称“`recording_service.py:1148` 先 `recording_finished.emit(...)`，`:1167` 后 `_active.pop(...)`”。
   - 实读源码：`:1148` 的 emit 在 `_end_without_segment()`，同函数 `:1133` 已调用 `_drop_active()`；`:1167` 的 pop 在 `_drop_active()` 内；正常结束路径 `_complete_finalize()` 则是 `:1297 _drop_active()` 后再 `:1300 emit`。**两条路径都是先释放活动状态、后发信号**，`_active.pop` 并非在 1148 之后单独执行。
   - 真实原因在测试侧：`tests/test_v110_workflow.py::_wait_for` 以 `not recording.is_recording(offline_room.id)`（工作线程内的状态）作为完成条件，谓词成立后立即执行 `assert any(... finished)`；而 `finished` 由主线程通过队列信号追加，可能在 `processEvents()` 返回之后才被投递。这是**测试同步竞态**，不是产品顺序缺陷。
2. **KI-10 称“解析层无第二数据源”不准确。**
   - 生产装配 `application/app.py:88-104`：主链路 `EngineDouyinParser`（webcast web enter + a_bogus），并显式注入 `fallback=RealDouyinParser`（公开直播页 React Flight 解析），共享同一 HTTP 客户端/CookieJar/代理快照。**存在两条内部数据源 + Cookie 失效匿名回退**。
   - 准确表述应为：仍依赖抖音单一平台，接口/页面同时改版时无第三方兜底。
3. **README 测试口径**：“713 passed / 0 failed / 0 skipped”不是稳定事实。TRAE 交接运行确为 713 passed（708.47s），但本审计独立全量复跑为 **1 failed, 712 passed（257.74s）**，失败项就是上述时序测试；单独运行该测试 5.88s 通过。
4. **`docs/PROJECT_STATUS.md`** 仍停在 2026-11-29（v1.0.0）/ rc.4 阶段，与交接档案描述一致（属已知文档债）。

### 1.3 交接总体评价

- 交接档案（架构、功能清单、开发历史、构建发布、Git 状态、已知问题）与真实源码/产物**高度吻合**，可作为参考；但**不能直接照抄其 PASS**，其中 2 处根因/现状描述失真、2 份文档缺失、README 口径过满。

---

## 2. 仓库、版本与发布物核对

### 2.1 Git 状态

| 项 | 实际值 |
| --- | --- |
| 正式版 | v1.1.0，annotated tag `v1.1.0` → `64aac64`（2026-12-18） |
| 上一正式版 | v1.0.0，tag `v1.0.0` → `76c28b4`（2026-11-29） |
| 候选版 | v1.1.1-rc.1 @ `bd02862`，相对 v1.1.0 仅 3 个提交：`3623d87`（收尾后处理守卫 + 版本号 1.1.1-rc.1）、`4218b65`/`bd02862`（文档） |
| 候选相对正式版源码差异 | `src/` 仅 `__init__.py`（版本号）与 `presentation/main_window.py`（+4 行守卫） |
| 分支 | `master` 仍停在 `76c28b4`（v1.0.0）；v1.1.0 在 `ui/ux-v1.1.0-redesign` 分支和 tag 上；候选分支为本地分支、无 upstream、未打标签 |
| 未合入分支 | `feat/v1.1.0`（8 个提交，从 2026-11-29 的 `b1cbe2b` 分叉）：含 `export_migration_package`、媒体完整性探测（`_detect_container`/`_sniff_media_problem`）等备份/迁移加固，基于旧 UI 架构，**不可整分支合并**，需评估后按功能移植 |
| 远端 | `origin https://github.com/mguoxin/DouyinLiveRecorder-Desktop.git` |
| 本次新增基线 | 分支 `develop/v1.2`、标签 `baseline-20261227`（均指向 `bd02862`，未推送） |

### 2.2 发布物哈希独立复核（2026-12-27 实算）

| 版本 | 文件大小 | SHA-256 | 与记录比对 |
| --- | --- | --- | --- |
| v1.0.0 正式包 | 110,047,188 B | `1CC5AC85…76CF` | 一致 |
| v1.1.0 正式包（Stable） | 110,298,598 B | `6F3C0B83…34B9` | 一致 |
| v1.1.1-rc.1 候选包 | 110,297,339 B | `441E35F7…9D6C` | 一致（`SHA256SUMS.txt` 同值） |
| 候选包结构 | 433 条目 | — | 无 `data/` 运行数据条目；含 `DouyinLiveRecorder.exe` 5,981,890 B |

- 注意：`dist\DouyinLiveRecorder\data\` 有 2026-12-22 验证残留运行时数据（`app.db` 等），**不得直接重新压缩 `dist/` 发布**；重新发布应重新构建到干净目录或先打包再验证。

---

## 3. 核心功能真实实现审计

代码规模：`src/dlrecorder` 72 个 Python 文件 / 28,869 行；`tests` 49 个测试模块 / 12,936 行；收集 713 项用例。

### 3.1 监控系统 —— CONDITIONAL_PASS

实读证据：
- `core/task_manager.py`：单一共享 `SelectorEventLoop` 专用线程，每房间独立 asyncio 任务与 stop event；HTTP 执行器队列容量 8，`queue_full` 每房间只报一次并自动重试；会话记录 running/stopped/interrupted/error。
- `application/app.py`：启动恢复监控（仅未暂停房间）；每 10s 监督器，对意外退出任务按 2/5/10/20/30s 退避重启；`OFFLINE_CONFIRM_POLLS=2` 连续两次离线才确认下播并停录，单次离线/网络错误不误停。
- 真实今日（2026-12-27）独立只读探测：4 个房间全部返回 SUCCESS 且拿到昵称，3 个未开播（status=4）、1 个直播中（status=2 且有流地址），耗时 0.56–4.70s。
- 单测/集成：`test_task_manager`、`test_app`、`test_stability`、`test_engine_parser` 等均通过。

缺口/风险：
- 真实**多房间并发监控**无实测证据（仅 Mock 测试）；10+ 房间压测未做。
- 解析依赖抖音接口/页面，长周期稳定性受平台改版影响。

### 3.2 自动录制 —— CONDITIONAL_PASS

实读证据：
- `application/recording_service.py`（约 1450 行）：队列驱动的录制线程 + 持久化状态机；每个录制有停止/暂停/续录事件；`_active` 活动表防重复，`_drop_active` 幂等；5 次有界重连（退避 2/5/10/20/30s），支持“FFmpeg 退出但直播仍在”的重新解析续录、输出停滞检测续录；磁盘阈值保护（不删文件）；FFmpeg 进程用 Windows Job Object + 进程注册表 + 启动孤儿清理（PID+创建时间+路径三项匹配）。
- 终态落库：`_complete_finalize` 先提交历史终态（带重试），再释放活动房间，最后发 `recording_finished`；启动时将遗留 `recording` 标 `interrupted`。
- 真实证据（v1.1.0 正式包，2026-12-22）：单房间 15:58:43 开播 → 约 3.5s 自动开录 → 17:00:44 真实下播自动结束，时长 01:01:56.33，TS 2,068,194,580 B，DB 记录 `completed`。本审计独立复算 SHA-256 与记录完全一致，FFmpeg 解码首段正常。

缺口/风险：
- v1.1.1-rc.1 候选包尚未做真实开播闭环（见 §4.2）。
- 真实**多房间并发录制**从未验证；**24 小时长稳**未完成；**真实断网/强行杀 FFmpeg 续录**仅在 v0.3.0 历史源码版验证过，当前版本未复测。

### 3.3 自动封装 —— PASS

实读证据：
- `application/postprocess_service.py`（约 1077 行）：`recording_finished`（completed）自动入队；`-c copy` 无损封装为 MP4（编码不兼容回退 MKV）；先写临时产物 → FFmpeg 成功 → 媒体探测校验 → 原子改名；**永不删除/覆盖原始文件**；失败记录原因且不改录制状态；每次重试新增 `postprocess_jobs` 行保留历史；启动恢复 `processing` 遗留任务；单工作线程 FIFO，与录制互不阻塞。
- 真实证据（独立复核）：TS→MP4 在真实下播后 15 秒完成（日志 `postprocess_1_1.log`、DB `postprocess_jobs: completed, trigger=auto, exit_code=0`）；MP4 1,993,902,194 B，SHA-256 `70493861…bef7` 与记录一致；时长 01:01:56.37（与 TS 差 0.04s）；FFmpeg 解码正常；TS SHA-256 `578f7ab4…1786` 一致。

结论：代码、自动化（`test_postprocess.py` 18 项通过）、真实产物三方一致，评定 PASS。

### 3.4 链接解析 —— CONDITIONAL_PASS

实读证据：
- `douyin/entry_resolver.py`：13 种 `EntryKind`；短链安全展开（最多 5 跳、逐跳校验抖音域名/协议/端口，拒绝 IP/内网/非 http(s)/认证信息）；失败均给明确原因（域名不符、平台限制、风控、网络等）。
- `douyin/engine/parser.py`：主链路 + `RealDouyinParser` 页面回退 + Cookie 失败匿名回退；错误分类 `RISK_CONTROL` / `API_MALFORMED` / `NETWORK_ERROR` 分开，不把风控/网络错误误判为下播或不存在。
- `douyin/profile.py`：主页链接解析昵称/抖音号/room_id/直播状态，失败不把“未开播”判为无效链接。
- 今日真实探测：`https://live.douyin.com/<room>` → 识别为直播页、确认开播状态；纯数字房间号 → 确认存在；`https://example.com/...` → 明确拒绝“非抖音域名”；无意义文本 → 归为抖音号并给出平台受限原因。
- 历史入口矩阵（rc.6，2026-12 前）：10 PASS / 3 BLOCKED（UID、推荐页、搜索页受平台登录/签名限制）/ 1 NOT TESTED（主页 App 分享短链缺真实样本）。

缺口/风险：平台入口/接口改版风险长期存在；3 类入口不可用属平台限制，UI 需持续给出清晰说明。

### 3.5 UI 与交互 —— CONDITIONAL_PASS

实读 + 截图复核：
- 9 个页面（总览、主播管理、录制任务、录制历史、录制库、自动化、统计、运行日志、设置），深浅主题、状态胶囊、空状态、Toast、托盘、单实例；整体视觉统一、信息层级清晰。
- 独立离屏启动真实 `Application` + `QMainWindow`（1366×900，隔离数据目录）9 个页面全部可渲染，无崩溃。
- **已确认缺陷**：候选包 1612×1179（150% DPI）截图中，“录制任务”和“录制历史”空状态的两行说明文字被下方主按钮遮挡/裁剪（仅露出约 1.2 行）。源码定位：`presentation/widgets.py:2856 EmptyState` 的 `text_label` 使用 `setWordWrap(True)` + `setMaximumWidth(460)` 且以 `AlignHCenter` 加入 `QVBoxLayout`，高 DPI 下换行后未获得换行高度；`library_page.py:1264 _LibraryEmpty` 同类风险。需修复并回归。
- 次要问题：统计页副标题在 1612 宽下尾部“计）”孤字换行；1024 宽录制历史表需横向滚动（已知）；100%/125%/200% DPI、多显示器、Win10 未验证。

### 3.6 稳定性与性能 —— CONDITIONAL_PASS

- 已有：日志轮转（5MB×3）与脱敏格式化器；单实例命名互斥量；SQLite WAL + 外键 + 迁移备份；数据库 Online Backup 恢复（含损坏库隔离）；诊断导出；资源监控（内存/CPU/磁盘）；性能预算测试。
- 未完成/缺口：24h 长稳（历史多次中断/提前终止）；真实多房间；真实升级/回滚/卸载残留；真实跨物理盘归档；代码签名与依赖漏洞扫描；`feat/v1.1.0` 的 `export_migration_package` 与媒体完整性嗅探未移植；无内置更新源/自动下载（仅只读检查用户配置的清单 URL）。

### 3.7 数据库与配置兼容 —— PASS

- 实读 `infrastructure/db.py`（Schema V5，14 张表，WAL、外键、事务化迁移链 V1→V5）；V4→V5 迁移前 SQLite Online Backup 校验备份、事务内校验记录数与外键、失败回滚并保留备份。
- 配置：未知/非法设置项单事务校验后整体不写入；旧库偏好按 `rooms.enabled` 回填；真实 62 分钟运行库（Schema V5）实读记录结构一致。

### 3.8 测试与代码一致性 —— FAIL（当前不满足发布门禁）

- 收集 713 项；TRAE 2026-12-27 运行 713 passed（708.47s）；本审计 2026-12-27 运行 **712 passed / 1 failed**（257.74s），失败项 `tests/test_v110_workflow.py::test_multiple_rooms_record_independently`；单独运行该项通过（5.88s）。
- 该测试失败为**测试自身同步竞态**（见 §1.2），不是产品行为错误；但“存在必现/频发红灯测试”意味着发布门禁不可信，必须修正测试同步方式（不改业务断言语义）。
- 其余 712 项与源码行为一致；测试中有真实 FFmpeg（本地合成流/本地限速 HTTP）集成测试，不是纯 mock。

---

## 4. 真实证据独立复核

### 4.1 v1.1.0 正式包真实直播 62 分钟（复核 PASS）

证据目录：`_audit/phase2_real_live_20261222/`

| 复核项 | 结果 |
| --- | --- |
| TS 文件 | 2,068,194,580 B；SHA-256 `578f7ab4…1786` 与 `file_hashes_and_db.json` 一致；mpegts H.264 960×720 + AAC，时长 01:01:56.33，解码正常 |
| MP4 文件 | 1,993,902,194 B；SHA-256 `70493861…bef7` 一致；mp4 H.264+AAC，时长 01:01:56.37，解码正常 |
| 数据库 | `recordings` 1 条 completed（duration_s 3716.33）；`postprocess_jobs` 第 1 次尝试 completed、trigger=auto、exit_code=0；`monitor_sessions` 有真实开关播起止 |
| 日志 | `app.log`、`ffmpeg-stderr.log`、`postprocess_1_1.log` 存在 |

说明：该证据属于 **v1.1.0 正式包**（`64aac64`）。候选 `v1.1.1-rc.1` 的源码差异仅 `main_window.py` +4 行与版本号，风险低，但不能据此写成候选版 PASS。

### 4.2 v1.1.1-rc.1 候选真实开播闭环（BLOCKED）

- 2026-12-22 交付尝试：两个授权直播间均未开播，无录制产物。
- 本审计 2026-12-27 复查授权房间：`639931851799`、`646379392926` 均未开播（status=4）；另一历史样本 `95694179922` 未开播；`805329551023` 正在直播（status=2，有流地址），但**不是已授权的录制对象，本审计仅做只读探测，不擅自录制**。
- 结论：候选真实开播闭环维持 **BLOCKED**，待授权直播间开播时按 `docs/audit/REAL_LIVE_SMOKE_TEST.md` 12 项补验。

---

## 5. 问题清单（按优先级）

| 编号 | 级别 | 问题 | 处置建议 |
| --- | --- | --- | --- |
| L-01 | P1 | 候选版真实开播→下播→自动封装闭环 BLOCKED | 授权房间开播时执行 12 项真实流程；未通过前不得宣称候选“真实录制已验证” |
| L-02 | P1 | 全量回归时序型不稳定失败（KI-01） | 修测试同步：等待 `recording_finished` 事件/信号到达后再断言（保持业务断言强度），隔离与全量各跑验证；修正交接文档根因描述 |
| L-03 | P1 | 150% DPI 空状态说明文字被按钮遮挡（任务页、历史页） | 修 `EmptyState` 换行高度约束（固定宽度 + 让布局按高度换行分配，或按字体度量设最小高度），补布局回归测试并用真实 Windows 字体截图复核；同步检查 `_LibraryEmpty` |
| L-04 | P2 | 真实多房间并发录制/监控从未验证 | 获得 ≥2 个真实开播房间后做并发录制验证并归档哈希/DB/日志 |
| L-05 | P2 | 24h 长稳未完成 | 在隔离数据目录用真实/本地流做 ≥8–24h 连续运行，记录内存/句柄/线程/日志异常/退出码 |
| L-06 | P2 | 当前版本真实断网续录未复测；真实升级/回滚/卸载/跨盘归档/Win10/低配/其他 DPI 未验证 | 纳入 v1.2 验证矩阵，逐项出证据 |
| L-07 | P2 | 版本治理：master 停在 v1.0.0；v1.1.0 在功能分支；候选未打标签；`feat/v1.1.0` 分叉 | 基线分支 `develop/v1.2` 已建；后续将发布线统一（main 指向最新正式），评估移植 `export_migration_package` 与媒体完整性嗅探 |
| L-08 | P2 | 文档不一致：README 测试口径、PROJECT_STATUS 过时、交接缺 2 文档/日志副本、KI-01/KI-10 描述错误 | 更新 README/PROJECT_STATUS；开工单更正交接说明；缺失文档用本审计报告替代并注明 |
| L-09 | P2 | 仓库卫生：`dist/.../data` 残留；未跟踪证据 4499+ 个；`.env` 未忽略 | 重新发布必须重新构建到干净目录；`.gitignore` 补 `.env`；证据归档策略另行评审（不删） |
| L-10 | P2 | 安装与更新：无安装器/代码签名；更新检查仅只读且需手工配置清单 URL | v1.2 评估安装器与内置更新清单（不自动替换），保留回滚；需用户确认范围与成本 |
| L-11 | P3 | `recordings` 无失败原因列；1024 宽历史表横向滚动；统计页副标题孤字换行；`monitor_sessions` 正常关窗被记为 interrupted | 随 v1.2 体验迭代处理，涉及 Schema 的变更单独评估 |
| L-12 | P3 | 解析入口 3 类受平台限制、1 类缺真实样本 | 保持清晰原因提示；收集真实样本后补验 |

---

## 6. 架构评估与必须优化的架构问题

优点（应保留）：
- 分层清晰：`presentation / application / core / domain / douyin / infrastructure`，业务与 UI 分离。
- 状态与错误分类严格：解析结果分类、录制状态机、数据库迁移事务化，均不静默吞错。
- 进程与文件安全：Job Object、孤儿进程三项匹配清理、临时文件 + 原子改名、源文件不覆盖。

需优化：
1. **测试同步依赖散落的 `QApplication.processEvents()` 轮询**：应提供明确的事件/条件等待基建并统一使用，消除时序红灯（L-02）。
2. **主窗口/应用装配类偏大**：`MainWindow` 约 2000+ 行、`Application` 约 600 行，演进时应抽离会话协调/策略对象，保持现有行为不变（小步、带回归）。
3. **发布分支治理**：正式版应与主线对齐；引入单一版本来源生成三处版本号；候选包元数据（SOURCE-COMMIT/VERIFICATION/TEST）标准化。
4. **分叉分支处理**：`feat/v1.1.0` 不整分支合并；按需移植其两项可靠能力（迁移导出、媒体完整性嗅探）到当前架构并补测试。
5. **验证自动化分层**：给 pytest 增加 unit / integration-ffmpeg / ui / slow 标记；发布门禁跑全量，日常 CI/本地先跑快速层，但不得以删减用例代替修红灯。
6. **更新与回滚机制**：当前“检查更新”仅为链接提示；若要“成熟桌面软件”，需评估安装包、版本清单与哈希校验、失败回滚（需单独立项批准）。

---

## 7. 审计局限声明

- 未在前台启动正式候选 GUI（避免抢占用户窗口），仅离屏启动真实主窗口并截图 + 审阅候选运行截图。
- 未进行新的真实直播录制（无授权开播房间；不对未授权直播间录制）。
- 未修改任何正式发布物、生产数据或用户配置；未推送远端。
- 本轮新增仅：分支 `develop/v1.2`、标签 `baseline-20261227`、本审计与路线图文档、`_audit/lead_audit_20261227/` 证据副本。

---

## 8. 审计证据索引

- 独立全量测试日志：`_audit/lead_audit_20261227/lead_pytest_full_20261227.log`（1 failed / 712 passed / 257.74s）
- 交接运行日志：`_audit/lead_audit_20261227/handover_pytest_20261227.log`（713 passed / 708.47s）
- 真实录像哈希复核：`_audit/lead_audit_20261227/real_recordings_sha256.txt`
- 真实库只读核对：`_audit/phase2_real_live_20261222/extracted/DouyinLiveRecorder/data/app.db`
- 空状态离屏截图：`_audit/lead_audit_20261227/ui_empty/`、`ui_empty_150/`
- 候选包运行截图：`Desktop\DouyinLiveRecorder-Desktop\Submission_Package\03_Feature_Screenshots\candidate_rc1\`
- 交接 Git 恢复点：`HANDOVER_20261227/evidence/repo-bundle-20261227.bundle`（已验证）