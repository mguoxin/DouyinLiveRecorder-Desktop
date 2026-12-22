# 测试覆盖与证据（TEST_COVERAGE）

- 基准：Git 标签 `v1.1.0`（`64aac64`）｜ 审计日期：2026-12-22
- 状态口径：**PASS**=有实际证据通过 ｜ **FAIL**=发现明确问题 ｜ **NOT TESTED**=没有实际测试 ｜ **BLOCKED**=受环境/权限限制。**NOT TESTED 与 BLOCKED 不计为 PASS。**

---

## 1. 本次实际执行的测试

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| 命令 | `.venv\Scripts\python.exe -m pytest -o addopts= -q`（项目原有测试原样执行，未改任何用例/标准） | 2026-12-22 运行 |
| 结果 | **713 passed / 0 failed / 0 skipped，151.67s** | 本次运行输出（exit 0） |
| 环境 | Python 3.12.16（`.venv`），`sys.prefix` 指向项目 `.venv`；`pythonpath=["src"]`、`testpaths=["tests"]`（`pyproject.toml:25-29`） | 实测 |
| 发布时交叉印证 | `713 passed in 148.30s`，JUnit `tests=713 failures=0 errors=0 skipped=0` | `02-Releases/Stable/v1.1.0/TEST_RESULTS.xml`、`TEST_RESULTS.log`、`REPORT.md` §6 |
| 测试文件 | 52 个（`tests/`） | 目录列表 |
| conftest | `QT_QPA_PLATFORM=offscreen`、`DLR_PARSER=mock`（无头运行基础） | `tests/conftest.py`（历史审计已核，`DEFECT-REGISTER.md:70`） |

---

## 2. 核心业务覆盖矩阵

### 2.1 主播管理与链接识别

| 功能 | 状态 | 证据 |
| --- | --- | --- |
| 13 种入口识别（单测） | PASS | `tests/test_entry_resolver.py:53-107` |
| 短链安全展开（域/协议/端口/内网拒绝、5 跳上限） | PASS | `tests/test_entry_resolver.py:112-148` |
| 真实入口样本验证 | **部分 PASS（10 项）**：BLOCKED 3 项（UID、推荐页、搜索页——平台限制）；**NOT TESTED 1 项（主页 App 分享短链，缺真实样本）** | `02-Releases/Candidates/v1.1.0-rc.6/ENTRY-MATRIX.md:10-25` |
| 重复添加拦截 | PASS | `main_window.py:637-648` + `monitor_service.py:253-255`；`tests/test_v110_workflow.py`、`test_app.py` |
| 信息获取失败降级（不猜昵称） | PASS | `monitor_service.py:243-246`；`tests/test_user_profile.py` |
| 删除/修改/重添加 | PASS | `monitor_service.py:326-392`；`tests/test_app.py` |
| **添加后默认自动监控（特别核查）** | PASS | 生产接线 `main_window.py:708-721`；端到端测试 `tests/test_v110_workflow.py:143-185`（添加→入队→自动监控→重启恢复，DB 偏好=1） |

### 2.2 监控与录制链路

| 功能 | 状态 | 证据 |
| --- | --- | --- |
| 开播检测与状态迁移 | PASS | `tests/test_states.py`、`test_task_manager.py`、`test_app.py`（模拟解析器） |
| 自动录制/手动录制独立 | PASS | `tests/test_recording_service.py`、`test_app.py`（断言 UI 来源 `manual`，`Stable/v1.1.0/REPORT.md` §3） |
| 防重复启动（监控/录制） | PASS | `task_manager.py:172-190`、`recording_service.py:1163-1168`；对应测试通过 |
| 下播确认→正常收尾→历史一致 | PASS | `tests/test_recording_service.py`（含 DB 写失败重试用例 `:185-223`）、`test_recording_library.py` |
| 多主播独立录制 | PASS | `tests/test_batch_c_integration.py`；`Stable/v1.1.0/REPORT.md` §3 回归 |
| 10+ 房间并发压测 | **NOT TESTED** | `docs/CAPABILITY_MATRIX.md:31` 已知限制 |
| 网络异常恢复（模拟/注入） | PASS | `test_app.py`（退避/监督器）、`test_http_client.py`、`test_http_executor.py` |
| 真实网络断开/恢复下的监控续录 | **NOT TESTED** | rc.4 `TEST-REPORT.md:104` |
| 强杀 FFmpeg 后自动续录（真实网络，历史证据） | PASS（0.1.1 时期真机 4.9s 续录，录制引擎延续） | `docs/CAPABILITY_MATRIX.md:61-67` |
| 退出清理与孤儿进程 | PASS | `test_process_registry.py`、`test_single_instance.py`、`test_app.py`（shutdown 断言）；正式包 WM_CLOSE 退出码 0（`Stable/v1.1.0/REPORT.md` §4 #9） |
| 24h 长稳 / 内存句柄增长 | **NOT TESTED** | `KNOWN_RISKS.md` §1.4；v1.0.0 24h 也仅 42m37s INTERRUPTED |
| Windows 10 / 低配 / 多显示器 | **NOT TESTED** | v1.0.0"未验证"清单延续 |

### 2.3 自动封装与文件管理

| 功能 | 状态 | 证据 |
| --- | --- | --- |
| `-c copy` 转封装、保留原始文件 | PASS | `tests/test_postprocess.py`（36 KB）；不变式 `postprocess_service.py:3-10` |
| 后处理崩溃恢复 | PASS（正式包独立验证） | 预置 `processing` → 重启 `completed`、原文件 SHA-256 不变（`Stable/v1.1.0/REPORT.md` §3、§4；`VERIFICATION.json`） |
| 真实本地 FFmpeg 参与的测试 | PASS | `tests/test_real_ffmpeg.py`、`test_ffmpeg.py`（包内 FFmpeg n9.0.2 调用返回 0，`REPORT.md` §2 #7） |
| 跨盘安全复制/原子改名/失败保留源 | PASS（故障注入） | `tests/test_safe_fileops.py`、`test_archive_service.py`、`test_restore_failure_injection.py` |
| 真实跨物理磁盘归档 | **NOT TESTED** | v1.0.0 起已知缺口 |
| 录制文件↔历史一致性 | PASS | `Stable/v1.1.0/REPORT.md` §4（源文件前后 SHA-256 一致）；v1.0.0 真实录制四重一致性（`CHANGELOG.md`） |
| **真实抖音直播录制（v1.1.0）** | **NOT TESTED** | `KNOWN_RISKS.md` §1.1（Mock 解析器 + 本地合成流）；v1.0.0 曾有 62.85 分钟单房间 PASS |

### 2.4 UI / 设置 / 数据

| 功能 | 状态 | 证据 |
| --- | --- | --- |
| UI 主题/组件 | PASS | `tests/test_ui_theme.py`、`test_ui_ux_v110.py`（22 KB） |
| 通知合并/降级策略 | PASS | `tests/test_notification_center.py:84-97`、`:182-197` |
| 窗口关闭轨迹（防重复关闭、收尾提示） | PASS | `tests/test_window_trace.py` |
| 设置事务保存与回滚 | PASS | `tests/test_settings.py`、`test_config_chain.py`（`67cea2e` 修复） |
| 数据库迁移 V1→V5、备份/恢复注入 | PASS | `tests/test_db.py`、`test_backup.py`、`test_restore_failure_injection.py` |
| 单实例、进程登记、磁盘保护 | PASS | `test_single_instance.py`、`test_process_registry.py`、`test_disk_protection.py` |
| 日志脱敏、TLS 校验 | PASS | `test_log_redaction.py`、`test_engine_parser.py`（含真实匿名请求，rc.4 `TEST-REPORT.md:58,85-94`） |
| 首次启动（隔离数据目录） | PASS | `Stable/v1.1.0/REPORT.md` §4 #7-#8（schema v5、6 项配置持久化） |
| 高 DPI 多比例（100/125/200%） | **NOT TESTED** | `KNOWN_RISKS.md` §1.3（仅 DPR=1.5） |
| 图标任务栏/资源管理器目视 | **NOT TESTED** | `KNOWN_RISKS.md` §1.2 |

### 2.5 发布与交付

| 项目 | 状态 | 证据 |
| --- | --- | --- |
| 发布包 SHA-256（本地=SUMS=GitHub digest，本次独立复算） | PASS | `6F3C0B83…34B9`，110,298,598 字节 |
| GitHub Release 独立核验 23 项 | PASS | `_audit/github-release-v1.1.0/verification.json`（`ok:true`）、`REPORT.md` §8 |
| tag/版本元数据一致性 | PASS | `SOURCE-COMMIT.txt`、`pyproject.toml:7`、EXE 元数据（`REPORT.md` §5） |
| 全新 Windows 裸机启动 | **BLOCKED** | 无干净虚拟机/裸机；仅完成隔离环境验证 |
| 真实升级/回滚演练 | **NOT TESTED** | 无演练记录 |
| 卸载残留人工核验 | **NOT TESTED** | 设计上不写注册表，未人工核验 |
| README/CHANGELOG 版本一致性 | **FAIL** | `README.md:3,12-17` 指 v1.0.0；CHANGELOG 无 `[1.1.0]`（见 `ISSUE_REGISTER.md` P1-1/P1-2） |
| 代码签名 | **NOT TESTED** | 未提供签名（rc.4 `TEST-REPORT.md:111`） |
| 第三方依赖漏洞扫描 | **NOT TESTED** | 仅有 `pip check`（依赖完整性，非漏洞扫描） |

---

## 3. 汇总统计（按本报告口径）

| 状态 | 数量（矩阵条目） | 说明 |
| --- | --- | --- |
| PASS | 43 | 均附文件:行号或运行报告证据 |
| FAIL | 2 | README/CHANGELOG 版本不一致（文档层，非功能） |
| NOT TESTED | 14 | 真实直播（v1.1.0）、24h 长稳、DPI 多比例、图标目视、Win10/低配、跨物理盘、升级回滚、卸载核验、10+ 并发、真实断网、主页短链样本、签名、漏洞扫描等 |
| BLOCKED | 4 | 入口矩阵的 UID/推荐页/搜索页（平台限制）+ 全新裸机环境 |

> 注：入口矩阵 BLOCKED 3 项 + 裸机环境 1 项。所有 NOT TESTED/BLOCKED **均未计入 PASS**，与 `KNOWN_RISKS.md`、发布报告 §9 的诚实口径一致。

---

## 4. 测试可信度评估

- **强项**：核心业务全部有自动化覆盖且两轮独立运行结果一致（发布时 148.30s / 本次 151.67s，均 713 全过）；故障注入、崩溃恢复、真实本地 FFmpeg、真实匿名接口均有专门用例。
- **弱项**：真实线上录制、长稳、多 DPI、真机系统级验收缺失——属**环境/时间成本问题**，非测试造假；历史曾有 flaky 记录（`test_stalled_output_resumes_after_stop`，rc.4 基线 1 fail 重跑过，P3-6）。
- **结论**：自动化测试证据可信，可支撑"功能在受控环境内通过"的判断；**不能支撑"所有真实场景已验证"**——后者由 `SUBMISSION_READINESS.md` 的补验要求兜底。
