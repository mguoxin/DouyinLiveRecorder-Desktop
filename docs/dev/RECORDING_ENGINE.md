# 录制引擎集成说明

## 1. 数据流

```text
用户输入（链接/分享文案/抖音号/房间号）
    → douyin/entry_resolver.py 识别与规范化
    → MonitorService 解析/确认/落库
    → core/task_manager.py 按房间启动 asyncio 监控任务
    → douyin/engine/douyin.py 请求 webcast room enter（a_bogus 签名）
        └─ 失败/兼容回退：douyin/parser.py 公开页 React Flight 解析
    → ParseResult 契约校验 → RoomState 更新（LIVE/OFFLINE/异常）
    → 自动录制决策 → RecordingService（串行命令队列）→ FFmpeg 进程
    → 录制历史落库 → PostProcessService 自动无损封装
```

## 2. 解析器与契约

- 生产默认 `EngineDouyinParser`：请求 `https://live.douyin.com/webcast/room/web/enter/` 并携带 `a_bogus`，读取 `data.data[0]` 与 `data.user`；响应字段可提取 `status`、`title`、`stream_url`、`anchor_name`、`avatar_url`、`cover_url`。
- `cover_url` 只在直播中（status=2）保留；未开播（status=4 等）清空封面并保留 `avatar_thumb` 头像；二者语义严格分离。
- `RealDouyinParser` 作为公开页第二数据源/回退；`DouyinParseAdapter` 与 `douyin/contracts.py` 负责标准化 `ParseDetail` 字段（含可选 `title`/`cover_url`/`avatar_url`）。
- 解析失败、风控、无房间数据不会误判为直播；异常分类见 `ParseResult`（`NETWORK_ERROR`、`RISK_CONTROL`、`API_MALFORMED` 等）。
- `DLR_PARSER=mock` 仅用于开发/自动化验证，可配合 `DLR_MOCK_STREAM_URL` 指向本地媒体/测试流。

## 3. 监控任务管理

- `TaskManager` 在独立线程运行 asyncio 事件循环；每房间一个监控任务，任务间隔由设置 `monitor.interval_s` 控制。
- 维护线程安全的运行快照，`is_running()` 等查询不再跨线程阻塞等待 Future（修复 UI 刷新/测试偶发挂起）。
- 状态由 `RoomState` 保存：最后确认状态、最近解析结果/时间、标题、头像/封面 URL、`live_detected_at`（本次运行首次确认 LIVE 的近似时间，非抖音官方开播时间）。
- 房间偏好（`auto_monitor`、`auto_record`、`monitor_paused`）持久化在 `room_preferences` 表；添加主播默认开启自动监控与自动录制，重启恢复未暂停主播监控。

## 4. 录制服务状态机

- `RecordingService` 使用独立命令线程串行处理开始/停止/恢复命令，并轮询运行中的 FFmpeg 进程。
- 开始录制：检查磁盘最低剩余空间、FFmpeg 可用性 → 生成输出路径 → 落库 `recordings(status='recording')` → 启动 FFmpeg → 登记进程身份 → 通知 `CoverService.snapshot_for_recording` 保存历史封面快照。
- 结束录制：确认下播/手动停止/停止监控/关闭程序时停止 FFmpeg；先提交终态到数据库并移除活动状态，再发 `recording_finished`。
- 异常续录：FFmpeg 异常退出、退出码 0 但无法确认直播状态、输出长时间不增长时，重新解析并续录到新文件；重试次数与退避有上限（默认 5 次，2/5/10/20/30 秒），不会无限重连。
- 崩溃恢复：启动时将遗留 `recording` 标记为 `interrupted`，按磁盘实际文件大小回填；仅终止进程身份（PID+创建时间+路径）完全匹配的遗留 FFmpeg。
- 单实例保护：Windows 命名互斥量避免同一程序目录重复启动；不提前释放互斥量。

## 5. 自动封装（后处理）

- `PostProcessService` 在录制完成后（`auto_monitor`/`auto_record` 成功录制的分段）执行无损封装：FFmpeg `-c copy`；优先 MP4，不兼容回退 MKV。
- 默认保留原始录制文件（`recording.keep_source=1`）；封装任务记录在 `postprocess_jobs` 表，包含尝试次数、退出码、命令（脱敏）、输出大小、时长、编码、错误与日志路径。
- 封装失败保留原始文件与错误，可在历史中重试；启动时恢复未完成的后处理任务；关闭时等待后处理线程有界收尾。
- 与封面快照分离：封面侧车文件为 `data\covers\recordings\{recording_id}.jpg`，不写数据库 Schema；FFmpeg 抽帧缩略图在 `data\thumbnails\`，二者不混用。

## 6. 录制相关扩展约束

- 不得在 GUI 线程同步等待网络或 FFmpeg；解析结果通过信号回到主线程。
- 不得阻塞录制启动线程去下载封面；`CoverService.snapshot_for_recording` 异步执行，失败允许空快照且不影响录制。
- 不得伪造 FFmpeg 退出结果：异常/无法确认时标记失败或中断，不写成完成。
- 修改解析字段或录制状态机时，必须同步更新 `tests/test_cover_service.py`、`tests/test_engine_parser.py`、`tests/test_recording_service.py` 等相关回归并保留失败日志。