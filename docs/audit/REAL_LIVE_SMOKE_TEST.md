# 真实抖音直播录制冒烟测试（REAL_LIVE_SMOKE_TEST）

- 测试日期：2026-12-22（Asia/Shanghai）
- 测试对象：**v1.1.0 正式发布包** `DouyinLiveRecorder-v1.1.0-win64.zip`
  （SHA-256 `6F3C0B83798FC7A98FC25EFF8EBF80B05E5E5C4371F5F56817E4BBE8595C34B9`，
  与 Release 附件 / `docs/releases/v1.1.0/SHA256SUMS.txt` 一致；ZIP 解压 434 文件）
- 测试方式：正式 ZIP 解压后独立运行（非开发源码、非 Mock、非本地合成流）；
  隔离数据目录 `extracted\DouyinLiveRecorder\data\`（不触碰用户数据）
- 测试主播：真实抖音直播间（**报告脱敏**；昵称、房间号仅存本地证据
  `_audit/phase2_real_live_20261222/evidence/room_probe_before_test.json`）
- 隐私声明：未公开主播账号、昵称、房间号与任何个人身份信息

## 结论：**12 / 12 全部 PASS**（真实环境验证通过）

| # | 验证项 | 结果 | 证据 |
| --- | --- | --- | --- |
| 1 | 启动正式发布包 | **PASS** | 窗口标题「抖音直播录制工具 v1.1.0」；日志 `应用初始化，版本=1.1.0`（15:55:45）；FFmpeg 路径指向包内 `_internal\ffmpeg` |
| 2 | 添加真实主播 | **PASS** | 输入真实直播页链接后自动识别，真实接口确认「直播中」；截图 `ui_02_recognized_duplicate_blocked.png`（同时验证重复添加拦截） |
| 3 | 添加后自动进入监控 | **PASS** | 日志 `新增主播已自动进入监控 room_id=1`（15:58:41）；顶栏「● 1 监控中」 |
| 4 | 真实开播检测 | **PASS** | 主播管理页「直播状态=直播中 / 最近解析=解析正常」，指标卡「正在直播=1」；截图 `ui_05_recording_active.png`、`ui_06_tasks_healthy.png` |
| 5 | 自动启动录制 | **PASS** | 添加后 **约 3.5 秒**：日志 `FFmpeg 已启动 pid=32024` + `开始录制 recording_id=1`（15:58:43）；状态栏「直播间 1 开始录制」 |
| 6 | 录制过程与文件增长 | **PASS** | 持续 62 分钟，写入速率约 500–570 KB/s；UI 指标卡（写入量/速度/健康）与 Python `os.stat` 实时测量一致；（测量方法说明见 §4） |
| 7 | 真实下播后录制自动结束 | **PASS** | 主播 17:00 下播（解析 status=4、live=False）→ 日志 `录制完成 … requested=False`（17:00:44，**非用户请求=自动停止**）；ffmpeg-stderr 记录 CDN 正常断流（`Stream ends prematurely … I/O error`） |
| 8 | 录制文件完整 | **PASS** | 原始 `.ts` 独立探测：`Duration 01:01:56.33`，h264 960x720 + aac 48kHz stereo，与封装日志「输入媒体信息」一致 |
| 9 | 自动封装转换执行 | **PASS** | 日志 `后处理任务已入队 trigger=auto`（17:00:44）→ `后处理完成 … 容器=mp4`（17:00:59，**15 秒**，DB `exit_code=0`）；UI 状态栏「录制 #1 封装完成：…mp4」、任务页后处理表「封装完成 / mp4」（截图 `ui_07_tasks_completed_postprocess_mp4.png`） |
| 10 | 转换后文件可读 | **PASS** | 独立探测 `.mp4`：`Duration 01:01:56.37`，h264(avc1)+aac(mp4a)、faststart；封装日志「输出验证通过」；两文件时长差 0.04s（无损转封装 `-c copy`） |
| 11 | 历史记录与实际文件对应 | **PASS** | DB `recordings`：`completed / file_size=2068194580 / duration_s=3716.33 / metadata ready`；`postprocess_jobs`：`completed / auto / exit_code=0 / output_size=1993902194`；UI 历史页「12-22 15:58:43 → 17:00:44 · 1 小时 02 分 · 已完成 · 1.9 GB」（截图 `ui_08_history_completed_62min.png`）——三方与实际文件一致 |
| 12 | 退出后文件无损 | **PASS** | 关闭路径日志 `关闭收尾完成 ok=True`、各服务阶段完成（总耗时 0.08s/0.05s）；**退出码 `EXITCODE=0`**（WM_CLOSE 捕获）；退出前后 ts/mp4 SHA-256 完全一致（`ALL_UNCHANGED=True`）；WAL 正常 checkpoint、`ffmpeg_processes.json` 清空、无 `.part` 残留 |

## 1. 关键时间线

| 时间 | 事件 |
| --- | --- |
| 15:55:45 | 正式包启动（版本 1.1.0，自动录制已启用） |
| 15:58:41 | 添加真实主播 → 自动进入监控 |
| 15:58:43 | 自动开始录制（FFmpeg pid=32024） |
| 16:00–16:34 | 持续录制，指标 455.8MB→1014.8MB，速率 504–569 KB/s，健康良好 |
| 17:00:44 | 真实下播 → 自动停止录制（requested=False）→ 自动入队封装 |
| 17:00:59 | MP4 封装完成（15 秒，exit_code=0） |
| 17:11:49 | 第一次 UI 关闭：收尾 ok=True（0.08s） |
| 17:14:33 | 第二次独立启动：历史与封装结果完整恢复（「录制完成 · 封装完成」、自动恢复监控） |
| 17:22:33 | 退出码采集关闭：EXITCODE=0（0.05s 清理完成） |

## 2. 文件与哈希（录制 61 分 56 秒，15:58:43–17:00:44）

| 文件 | 大小（字节） | SHA-256 |
| --- | --- | --- |
| `…_15040c.ts`（原始） | 2,068,194,580 | `578f7ab4dc5c2560a7144eba328c2b065d2715b4b1eab3294473e508e4411786` |
| `…_15040c.mp4`（封装） | 1,993,902,194 | `70493861e839b5760f44f74f2c251addebe3bd49b98e971e7201a90ea679bef7` |

- 退出前后两次全量哈希比对：**完全一致**（证据 `evidence/file_hashes_and_db.json`）。
- 哈希与 DB 记录的 `file_size` / `output_size` 一致。

## 3. 证据文件（本地 `_audit/phase2_real_live_20261222/`）

- `evidence/room_probe_before_test.json` — 测试前房间真实状态探测
- `evidence/ui_02_recognized_duplicate_blocked.png` — 真实链接识别 + 重复添加拦截
- `evidence/ui_05_recording_active.png`、`ui_06_tasks_healthy.png` — 录制中 UI 与指标
- `evidence/ui_07_tasks_completed_postprocess_mp4.png` — 封装完成任务页
- `evidence/ui_08_history_completed_62min.png` — 历史页 1 小时 02 分/已完成
- `evidence/file_hashes_and_db.json` — 文件哈希与数据库快照
- `extracted\DouyinLiveRecorder\data\logs\app.log`、`postprocess_1_1.log`、`ffmpeg-stderr.log`
- `extracted\…\data\app.db`（recordings / postprocess_jobs 完整行）

## 4. 环境观察（如实记录，均非产品缺陷）

1. **PowerShell 文件 stat 读数陈旧**：录制中途 PowerShell 连续读到文件大小/mtime 冻结
   （一度误判停滞），Python `os.stat` 与 FFmpeg `WriteTransferCount` 显示实时增长且
   UI 指标准确。结论：**测量工具异常，非录制停滞**；后续文件测量一律使用 Python。
2. **Shell 启动的 GUI 进程被沙箱回收**（约 1–2 分钟内退出，无崩溃事件、无错误日志）：
   改用 Computer Use `launch_app` 启动后长期稳定。此为执行环境限制，与产品无关。
3. **用户全屏应用占用屏幕**：桌面全屏截图两次被覆盖 → B2 图标证据改用
   快捷方式图标提取（`shortcut_app_icon.png`）与任务栏 PrintWindow
   （`taskbar_icons.png`），未干扰用户应用。
4. 150% 高 DPI（AppliedDPI=144）下全程 UI 渲染正常（截图无裁切/糊化）。

## 5. 未覆盖与后续

- **多房间同时真实录制**：本阶段仅验证单房间（与 v1.0.0 时期口径一致）；
  多房间真实证据仍为 NOT TESTED（见 `SUBMISSION_EVIDENCE_AUDIT.md` E5）。
- 24 小时长稳：NOT TESTED（从未完成，README 已如实声明）。
- 测试窗口内主播于 17:00 自然下播，**下播自动结束路径已被真实触发**，无遗留项。
