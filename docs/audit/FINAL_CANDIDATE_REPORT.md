# 最终候选版本报告（FINAL_CANDIDATE_REPORT）

- 日期：2026-12-22 ｜ 阶段：参赛前第二阶段（版本与发布管理）
- 基准：Git 标签 `v1.1.0`（`64aac647817f70836b2b78a2c546d37189c3f50d`，验证未变）
- 候选分支：`candidate/v1.1.1-rc.1`（自 v1.1.0 检出）

## 最终结论：**B —— 核心功能通过，但存在 BLOCKED 项与需说明的风险，候选包已就绪**

| 依据 | 状态 |
| --- | --- |
| A1 真实抖音直播录制 12 步 | **12/12 PASS**（`REAL_LIVE_SMOKE_TEST.md`）——真实环境验证通过 |
| 候选包构建 + 独立启动 + 退出码 0 | **通过**（本报告 §4） |
| 针对性修复（README/CHANGELOG/证据口径/状态竞态） | 完成（`DOCUMENTATION_FIX_REPORT.md`、`SUBMISSION_EVIDENCE_AUDIT.md`） |
| 完整回归 | **712/713**，唯一失败经对照实验证明为**环境时序敏感的既有测试竞态**（非候选引入；`REGRESSION_TEST_REPORT.md`） |
| BLOCKED / 未覆盖项 | 多显示器抽查（单屏环境）；多房间真实录制、24h 长稳（NOT TESTED）——见 §5 |

## 1. 提交与改动清单（全部本地，未推送）

| 提交 | 内容 |
| --- | --- |
| `3623d87` fix | `main_window._on_postprocess_updated` 收尾完成守卫（修复状态标签竞态，对照实验证明该竞态存在于 v1.1.0 基线）；版本元数据 → `1.1.1-rc.1`（`__init__.py` / `pyproject.toml` / `build/version_info.txt`） |
| `4218b65` docs | README 13 处修复（下载入口/徽章/截图/功能/测试/打包/已知问题统一至 v1.1.0）；CHANGELOG 补 `[1.1.0]` 正式条目 + A1 冒烟行 + `[1.1.1-rc.1]` 候选条目；`docs/audit/` 10 份报告；`docs/releases/v1.1.0/` 归档；`docs/screenshots/release-1.1.0/` 三张**重拍**截图 |
| （本报告） | `FINAL_CANDIDATE_REPORT.md` |

- 测试代码改动：**0**（`git status` 中 `tests/` 无任何修改；未为通过测试修改任何断言）。
- 证据勘误（rc.4 双房间 3 处文末追加）：见 `SUBMISSION_EVIDENCE_AUDIT.md` §3。

## 2. 未触碰清单（逐项复核）

- ❌ 未推送任何提交、未创建/修改任何标签（标签仍为原 9 个，`git describe` = `v1.1.0-2-g4218b65`）
- ❌ 未覆盖 GitHub Release / 已发布资产：正式包 SHA-256 复核
  `6F3C0B83798FC7A98FC25EFF8EBF80B05E5E5C4371F5F56817E4BBE8595C34B9` **UNCHANGED=True**
- ❌ 未修改用户数据：A1 全程使用隔离数据目录；测试使用独立临时目录；用户桌面快捷方式已清理
- ❌ 未改写历史记录/未编造 Session ID/未虚构截图（`SUBMISSION_EVIDENCE_AUDIT.md`）

## 3. 测试汇总

- 针对性：状态竞态修复单测 **1 passed**（修复前同环境 3/3 失败）。
- 完整回归（候选树）：**712 passed / 1 failed**（`test_multiple_rooms`，环境时序敏感：
  单跑 1/1 过、文件级 10/10 过、全量 3 次失败且**对照树（纯 v1.1.0 源码）同样失败 2 failed**）。
- 对照实验反向证明：候选树**修复了基线上也存在的 `test_close` 失败**（对照 2 failed → 候选 1 failed）。
- 真实直播冒烟：**12/12 PASS**（v1.1.0 正式包，62 分钟真实录制，含真实下播自动结束与自动封装）。
- 判定：**CONDITIONAL_PASS**（详见 `REGRESSION_TEST_REPORT.md` §5）。

## 4. 候选包与独立验证

| 项 | 值 |
| --- | --- |
| 构建 | `build\build.ps1`（PyInstaller，`BUILD_EXIT=0`） |
| 产物 | `dist\DouyinLiveRecorder\`（432 文件 / 254 MB；与正式包文件清单**逐一对齐**，差异仅为 A1 运行数据） |
| EXE 元数据 | FileVersion `1.1.1.0`、ProductVersion `1.1.1-rc.1`、产品名「抖音直播录制工具」 |
| 内嵌 README | 已为修复版（`release-v1.1.0` 徽章与 `releases/tag/v1.1.0` 链接） |
| 发布包 | `02-Releases/Candidates/v1.1.1-rc.1/DouyinLiveRecorder-v1.1.1-rc.1-win64.zip`（110,297,339 字节） |
| SHA-256 | `441e35f7d7e024b8f5e36be3c8ee29f81485fdb40993042e666d3d45dbbf9d6c`（已写入同目录 `SHA256SUMS.txt`） |
| 打包顺序 | **先打包后运行验证**，ZIP 内不含任何运行数据 |
| 独立启动 | 全新首启：日志 `应用初始化，版本=1.1.1-rc.1`、FFmpeg/解析器/自动录制正常、窗口标题 `抖音直播录制工具 v1.1.1-rc.1` |
| 退出验证 | `WM_CLOSE` → **`EXITCODE=0`**，进程干净退出，运行时注册表（WAL/shm/ffmpeg_processes）清理正常 |
| 正式包对照 | 同一退出验证方法在 v1.1.0 正式包上亦为 `EXITCODE=0` |

## 5. 风险与 BLOCKED 披露（参赛材料必须如实引用）

| # | 项 | 级别 | 说明 |
| --- | --- | --- | --- |
| R1 | 回归 712/713 | P2/测试 | `test_multiple_rooms` 为队列信号投递与状态翻转的测试同步竞态，环境变慢（套件 ×3）时必现；**对照实验证明非候选引入**；真实业务路径由 A1 实证；按纪律未修改测试，处置建议与复评方案见 `REGRESSION_TEST_REPORT.md` §3 |
| B1 | 多显示器窗口适配 | **BLOCKED** | 本机仅单屏，无法验证（B 阶段抽查项） |
| N1 | 多房间真实录制 | NOT TESTED | 六类证据分级中 E5 为空，**严禁**任何“双房间真实录制”表述（`SUBMISSION_EVIDENCE_AUDIT.md`） |
| N2 | 24 小时长稳 | NOT TESTED | 从未完成，README 已如实声明 |
| N3 | 低配机器 / Windows 10 真机 | NOT TESTED | 保留为已知缺口 |
| E1 | 执行环境限制 | 记录 | PowerShell 文件 stat 陈旧读数、Shell 子进程沙箱回收、第三方安全软件在后台运行——均为环境问题，已如实记录且未影响产品判定 |

## 6. B 阶段抽查结果（时间允许项）

- **高 DPI**：150%（AppliedDPI=144）下 A1 全程 + 截图重拍均渲染正常 → **PASS（实测）**
- **首装与首启**：官方包与候选包各完成一次全新数据目录首启（自建库、全零指标、运行正常）→ **PASS**
- **图标与文件关联**：桌面快捷方式创建并核验（目标/参数/图标来源）、任务栏 PrintWindow 捕获运行中按钮、EXE 图标提取留档 → **PASS（等效证据）**；桌面全屏目视 BLOCKED（用户全屏应用占用，未干扰）
- **多显示器**：BLOCKED（见 B1）
- **长时间运行资源**：真实录制 62 分钟采样（应用 125 MB/25 线程/1425 句柄、FFmpeg 23 MB，无泄漏迹象）→ **PASS（观察样本）**

## 7. 后续

- 本阶段到此停止；候选包与报告待最终参赛材料制作安排。
- 若需将候选转为正式发布：需另行授权创建标签、生成 Release 并推送（本阶段均未执行）。
