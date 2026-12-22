# 正式文档修复报告（DOCUMENTATION_FIX_REPORT）

- 日期：2026-12-22 ｜ 阶段：参赛前第二阶段（A2 + A3 + A4）
- 基准：Git 标签 `v1.1.0`（`64aac64`）｜ 原则：只修复有证据的问题；不改写历史记录；不修改已发布资产

---

## 1. A2：README 修复（仓库根 `README.md`）

| # | 问题（第一阶段审计 P1-1） | 修复 | 位置 |
| --- | --- | --- | --- |
| 1 | Release 徽章指向 v1.0.0 | 改为 `release-v1.1.0` 并链接 `releases/tag/v1.1.0` | `README.md:3` |
| 2 | "当前正式版本：v1.0.0" + 下载入口指向旧 Release | 改为 **v1.1.0（2026-12-18 发布）**，链接 `releases/tag/v1.1.0` | `README.md:12-13` |
| 3 | 正式包文件名过时 | 改为 `DouyinLiveRecorder-v1.1.0-win64.zip`，SHA-256 指向 Release 附件与 `docs/releases/v1.1.0/SHA256SUMS.txt`（新增归档，与 Release 附件逐字节一致，`SUMS_MATCH=True`） | `README.md:15-17` |
| 4 | 界面截图为 0.4.0 旧 UI（与实际软件不一致） | 更新为 v1.1.0 实际截图 3 张（浅色主界面/深色主界面/主播管理）。**二检发现**：初选副本拍摄于 12-18 20:41（版本统一提交 21:00 之前），侧栏为 rc 版本号——已用官方 v1.1.0 正式包、全新隔离数据目录、最大化窗口**重新拍摄**（浅色 249 / 深色 29 / 浅色 253 平均亮度客观校验通过；UI 树确认侧栏 `v1.1.0 · Windows 桌面`；全新首启体验同时构成 B5 首启抽查证据，首启数据归档 `evidence/first_run_data*/`） | `README.md` 界面截图段 |
| 5 | 文档索引缺 v1.1.0 | 增加 [v1.1.0 发布说明] 链接；新增 `docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md`（复制自 `02-Releases/Stable/v1.1.0/RELEASE_NOTES.md`） | `README.md` 文档段 |
| 6 | 功能介绍滞后（仅 3 种链接） | 更新为 **13 种入口统一识别**（含安全短链 ≤5 跳）、识别→确认→自动监控一步完成 | `README.md` 当前实现状态 |
| 7 | GUI 描述为 0.4.0 时代 | 更新为 UI/UX 2.0：九页布局、语义 Token 主题、状态胶囊、通知中心、任务实时指标 | 同上 |
| 8 | Schema 版本过时（V4） | 更新为 **Schema V5** | `README.md` 数据与文件 |
| 9 | 测试数过时（577） | 更新为 **713 passed / 0 failed / 0 skipped**（注明两次独立运行一致） | `README.md` 测试段 |
| 10 | 打包段落指向 v1.0.0 包与 `maintenance/v1.0.x` | 更新为 v1.1.0 包、提交 `64aac64`、分支 `ui/ux-v1.1.0-redesign` | `README.md` 打包段 |
| 11 | "已验证"仅 v1.0.0 | 新增 v1.1.0 发布验证小节（9+10 项、SHA 三方一致、713 回归），保留 v1.0.0 历史小节 | `README.md` 已验证段 |
| 12 | 版本变更记录缺 1.1.0 | 新增 `### 1.1.0` 摘要（新增/修复/验证） | `README.md` 版本变更记录 |
| 13 | 已知问题段缺 A1/B 阶段结论 | 24h 条目补记 v1.1.0 真实直播 62 分钟补验（含真实下播自动结束与自动封装）；高 DPI 条目更新为「150% 已实测、多显示器单屏无法验证」；低配/Win10 口径保留 | `README.md:51-57` |

**验证**：全文检索 `releases/tag/v1.0.0`、`release-v1.0.0`、`v1.0.0-win64`、`577 passed`、当前 `Schema V4` —— **0 残留**（历史版本小节中的 v1.0.0/v0.x 记录按“保留历史”原则未改）。
修正过程中自查发现并修复自身笔误 1 处（`www.douin.com` → `www.douyin.com`，`README.md:76`）。

**发布包内 README（A2 范围第 2 项）**：
- 已发布资产 `02-Releases/Stable/v1.1.0/DouyinLiveRecorder-v1.1.0-win64.zip` 内的 `DouyinLiveRecorder/README.md` 仍为 v1.0.0 指向——**按“不修改已发布资产”原则未改写**（SHA-256 保持三方一致）。
- 该问题随下一版本发布自然消除；本次生成的候选包内 README 为修复后版本（见 `FINAL_CANDIDATE_REPORT.md`）。

---

## 2. A3：CHANGELOG 补齐 `[1.1.0]` 正式条目

- 位置：`CHANGELOG.md` 顶部（rc.6 之前），标题 `## [1.1.0] - 正式发布（2026-12-18）`。
- 依据：`git log 76c28b4..64aac64`（13 个提交）+ `02-Releases/Stable/v1.1.0/` 发布记录 + 测试运行记录。
- 结构：发布元数据 / 新增 / 修复 / 测试与内部调整，与 rc 候选条目**不重叠复制**。
- 事实核对（每条对应提交或证据）：
  - 新增：13 种入口统一识别（`05448d1`）、短链 reflow（`b08e555`）、UI/UX 2.0（`64aac64`、`f52080e`，133 张截图验收）、添加即入监控（`test_v110_workflow.py`）；
  - 修复：历史先落库再释放房间（`10b118a`）、历史提交重试（`8574899`）、TLS 校验（`87310d3`）、解析移出 GUI 线程（`eed45fa`）、设置单事务（`67cea2e`）；
  - 测试与内部：日志计数测试（`732c342`）、架构文档（`2d76e49`、`1b83c3e`）、FFmpeg 承诺澄清（`7914cbf`）、713 回归；
  - 如实声明 CONDITIONAL_PASS 与 4 项 NOT TESTED。
- **未把规划写成已实现**；**未复制 rc 条目充当正式条目**；历史 rc 条目原样保留。
- A1 完成后已追加真实直播冒烟验证行（12 项 PASS，指向 `REAL_LIVE_SMOKE_TEST.md`）。

---

## 3. A4：参赛证据口径清理

详见 [SUBMISSION_EVIDENCE_AUDIT.md](SUBMISSION_EVIDENCE_AUDIT.md)，摘要：

- **纠正不实声明 1 类 3 处**：“rc.4 已有真实双房间录制证据”——在 rc.5/rc.6 三个候选文档**文末追加带日期勘误**（原文保留、不改写历史），给出正确口径与证据链。
- 全文扫描结论：无 24 小时虚假通过声明、无 TRAE Session ID 声明、无虚构开发截图、无历史改写；演示脚本不存在（属第三阶段新制）。
- 建立 E1–E6 证据分级与参赛引用规则（允许/禁止清单）。

---

## 4. 改动文件清单（本阶段 A2/A3/A4）

| 文件 | 类型 |
| --- | --- |
| `README.md` | 修改（12 处，见 §1） |
| `CHANGELOG.md` | 修改（新增 `[1.1.0]` 条目） |
| `docs/releases/v1.1.0/V1.1.0-RELEASE-NOTES.md` | 新增（复制归档） |
| `docs/releases/v1.1.0/SHA256SUMS.txt` | 新增（复制归档，哈希与 Release 附件一致） |
| `docs/screenshots/release-1.1.0/01/02/03-*.png` | 新增（复制归档） |
| `02-Releases/Candidates/v1.1.0-rc.5/ACCEPTANCE-REPORT.md` | 修改（追加勘误章节） |
| `02-Releases/Candidates/v1.1.0-rc.6/ACCEPTANCE-REPORT.md` | 修改（追加勘误章节） |
| `02-Releases/Candidates/v1.1.0-rc.6/ENTRY-MATRIX.md` | 修改（追加勘误块） |
| `docs/audit/SUBMISSION_EVIDENCE_AUDIT.md` | 新增（A4 交付物） |

- **A2/A3/A4 范围内**未修改：业务代码、测试、Git 历史/Tag、已发布 ZIP 及其内容、任何历史发布资产。
- 本阶段另有两项**范围外**改动（详见 `REGRESSION_TEST_REPORT.md` 与 `FINAL_CANDIDATE_REPORT.md`）：
  ① `main_window._on_postprocess_updated` 收尾状态守卫（修复回归测试暴露的状态竞态，P2）；
  ② 版本元数据升级至 `1.1.1-rc.1`（`__init__.py` / `pyproject.toml` / `build/version_info.txt`），
  并在独立分支 `candidate/v1.1.1-rc.1` 上提交（不推送、不打标签）。
