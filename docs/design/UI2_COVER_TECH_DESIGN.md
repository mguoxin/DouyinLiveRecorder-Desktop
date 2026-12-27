# UI 2.0 直播封面功能技术可行性、缓存策略与历史关联方案

> 阶段：P1 设计（只读核验与方案设计）；**不修改源码、不改数据库、不执行迁移**  
> 核验日期：2026-12-27；基线：分支 `develop/v1.2` / `HEAD a8f8057` / 候选版本 `v1.1.1-rc.2`  
> 配套设计：`docs/design/UI2_P1_V2_DESIGN_PLAN.md`；原型：`docs/design/prototype/douyin-live-recorder-ui2-v2-prototype.html`

---

## 1. 结论摘要

1. **当前软件并未读取、保存或展示抖音直播间封面与主播头像。** 监测链路中的解析结果、房间状态与数据库表都没有封面/头像字段；页面上的头像是首字生成或录制库中手工选择的本机档案图，不能当作封面。
2. **数据来源可行，且无需新增抖音接口请求**：现有生产解析 `EngineDouyinParser.fetch_room_data` 已经请求 `https://live.douyin.com/webcast/room/web/enter/`，响应中同时包含 `data.user`（含 `avatar_thumb.url_list` 与 `nickname`）、`data.data[0]`（房间对象，含 `status`、`title` 等）。可在现有响应解析阶段追加提取可选字段并沿状态链路上传，由独立封面缓存服务下载与解码。
3. **已确认的事实**（2026-12-27 公开接口只读探测 3 个公开直播间，探测时 3 个房间均为 `status=4` 未开播）：
   - `data.user.avatar_thumb.url_list` 存在，即主播头像 URL 在未开播响应中也可获得（尚未接入代码）；
   - `data.data[0]` 未开播时约 22–23 个字段，含 `status`、`title`、`id_str`、`anchor_name` 等，**不含 `cover`、不含 `owner`**；
   - 直播标题 `title` 在未开播响应中存在（探测样本 `TITLE_LEN 17`），但当前 `ParseDetail` 与 `RoomSnapshot` 透传链在 `fetch_and_parse_detail` 中丢弃了 title，需要接线；
   - **直播中房间的 `cover` 字段结构、URL 稳定性与可用性尚未在真实直播房间观测到 → 状态：待真机验证**。在验证通过前不得宣称“已支持直播封面”。
4. 推荐实现路径（P2 经批准后实施）：解析层可选字段提取 → 监控内存态缓存（`RoomState`）→ 独立封面缓存服务（后台线程下载/解码/落盘，限流、重试、负缓存、容量控制）→ UI 只读内存/本地缓存状态，不直接请求抖音接口。
5. 历史封面：**录制开始时对当前直播间封面做本地快照**，以 `recording_id` 绑定并保存到 `data/covers/recordings/`，历史页面只读本地快照。即使主播之后更换直播间封面，旧记录不会变化；旧记录/无快照统一显示占位，不用主播当前封面或主播头像回填。数据库仅需在 P2 提案新增可空列（建议 SCHEMA v6 `recordings.cover_path`），P1 不执行。

---

## 2. 现状链路只读核验

| 层级 | 位置（真实源码） | 核验事实 |
|---|---|---|
| 解析器接口 | `src/dlrecorder/douyin/parser.py` | `ParseDetail` 仅含 `result`、`status`、`stream_url`、`anchor_name`；无 cover/avatar/title 字段 |
| 生产解析实现 | `src/dlrecorder/douyin/engine/douyin.py` | `EngineDouyinParser.fetch_room_data` 请求 `https://live.douyin.com/webcast/room/web/enter/`（携带 a_bogus 签名）；读取 `data.data[0]` 房间对象与 `data.user`；向房间对象注入 `anchor_name = data.user.nickname` 与 title 回退；`parse_room_snapshot` 输出 `RoomSnapshot(status, anchor_name, title, flv_url, hls_url, quality)`，无封面/头像字段；`fetch_and_parse_detail` 构造 `ParseDetail(result, status, stream_url, anchor_name)`，**title 也未继续传递** |
| 适配/契约 | `DouyinParseAdapter` / `contracts.validate_parse_detail` | 会重建 `ParseDetail`，仅保留 result/status/stream_url/anchor_name；新增字段必须同时修改契约与适配并保持旧测试兼容 |
| 旧解析实现 | `RealDouyinParser` 及旧页面解析 | 同样无封面/头像字段 |
| 监控状态 | `src/dlrecorder/core/task_manager.py`、`src/dlrecorder/domain/states.py` | `RoomState` 仅 `last_confirmed_room_state`、`current_observation`、`last_parse_result`、`last_parse_success_at`、`last_confirmed_state_at`、`last_stream_url`；`snapshot_state()` 仅输出这些字段；`room_meta_updated` 只发 `anchor_name`；`room_state_updated` 发状态快照 |
| 录制启动 | `src/dlrecorder/application/recording_service.py` | `_handle_start(room_id, stream_url)` 只读取 `db.get_room` 并 `db.start_recording(room_id, output_path, session_id=...)`，不接收标题/头像/封面元数据；`recording_started` 信号只带 recording_id/room_id/file_path/status/file_size/error |
| 数据库 | `src/dlrecorder/infrastructure/db.py`（`SCHEMA_VERSION=5`） | `rooms`、`recordings`、`monitor_sessions`、`anchor_profiles` 等表均无直播封面字段。`recordings` 有 `thumbnail_path`（FFmpeg 视频抽帧缩略图）与若干 snapshot 字段，但无 cover 字段；`anchor_profiles.avatar_path` 只是录制库手工指定/编辑的主播头像路径，由 `library_page.py` 用 `QFileDialog` 选本地文件填写，不代表抖音头像 |
| 媒体探测 | `media_probe_service` | 生成 `data/thumbnails/{recording_id}.jpg`，来源为 FFmpeg 从录制视频抽帧，属于视频缩略图，不是直播间封面 |
| 资源下载/缓存 | 项目源码 | 未发现现成的网络图片下载/缓存服务；P2 需新增独立服务，不得把网络请求写进 UI 页面 |
| 数据目录 | `base_dir/data`（受 `DLR_DATA_DIR` 覆盖） | 结构含 `data/app.db`、`data/logs`、`data/recordings`、`data/thumbnails`；未发现 `covers` 或封面缓存目录 |

### 2.1 接口只读探测记录

- 时间：2026-12-27；环境：仓库 `.venv` Python；请求方式：复用仓库现有请求/签名实现，仅访问公开直播间 `webcast room enter`，只读。
- 样本：3 个公开房间 `95694179922`、`141601416352`、`814607739589`，探测时均为 `status=4`（未开播）。
- 观察：
  - `data.user` 包含 `avatar_thumb`（内含 `url_list`）、`nickname`、`sec_uid` 等键。
  - `data.data[0]` 未开播时约 22–23 个键，含 `status`、`title`、`id_str`、`anchor_name` 等；未出现 `cover` / `owner`。
  - 标题长度样本 `TITLE_LEN 17`。
- 限制：未在真实开播房间采样，**`cover` 字段存在性、结构、URL 过期/签名参数、CDN 下载是否需要特定 User-Agent/Referer、图片格式（WebP/AVIF 等）均待真机验证**。不得将未开播响应结论外推为直播封面已可用。

---

## 3. 推荐技术架构（P2 实施设计）

```
现有监控解析请求（webcast room enter，不新增接口）
        │
        ▼
EngineDouyinParser / ParseDetail(RoomSnapshot)  ── 可选字段：cover_url / avatar_url / title
        │
        ▼
监控状态（RoomState 内存态）── 仅在一次解析成功后更新，随既有信号通知 UI 壳层
        │
        ├──────────────► 独立封面缓存服务（后台线程 / 线程池 + 有界队列）
        │                     ├─ 规范化 URL + 去重（同一 URL 单飞）
        │                     ├─ 下载（超时、重试、限流、全局并发上限）
        │                     ├─ 解码/缩放/压缩 → 原子写盘（tmp + rename）
        │                     ├─ 内存 LRU 位图缓存（主线程外解码）
        │                     └─ 状态信号：命中 / 加载中 / 已更新 / 失败（保留旧图）
        ▼
UI 页面（QWidget）——只读缓存服务状态，不发起网络请求
        │
        ▼
录制开始事件 ──► 封面快照保存（recordings/{recording_id}.jpg）──► 历史/录制库只读本地快照
```

### 3.1 解析层扩展（设计，未实施）

- `RoomSnapshot` 新增可选字段（默认空字符串/`None`，旧调用不传时行为不变）：`cover_url: str = ""`、`avatar_url: str = ""`、`title` 已有。
- `ParseDetail` 新增可选字段：`title: str = ""`、`cover_url: str = ""`、`avatar_url: str = ""`；`DouyinParseAdapter` 与 `contracts.validate_parse_detail` 同步透传，不允许在适配层丢弃。
- 提取逻辑只读现有响应对象：
  - `avatar_url`：取 `data.user.avatar_thumb.url_list[0]`（或等价的 `avatar_larger`/`avatar_medium` 回退，以真机响应为准）；
  - `title`：取房间对象 `title`（现有回退逻辑已覆盖）；
  - `cover_url`：优先取房间对象 `cover.url_list[0]`；若直播态真实字段为 `cover` 下其他结构或需要 `owner`/`room_cover`，**在真机采样确认后再实现**，不靠猜测写解析。
- 兼容性：旧测试断言构造的 `RoomSnapshot` / `ParseDetail` 使用位置参数时，新增字段必须带默认值并放在末尾，避免破坏既有测试；新增单测覆盖“字段缺失/空列表/字段异常类型”时返回空字符串，解析不得因此失败。
- 不改变签名、请求地址、监控周期、录制解析与状态判定逻辑；封面字段提取失败绝不影响 `status`、`stream_url` 判定。

### 3.2 监控状态（内存态）

- `RoomState` 增加（仅内存，不写 DB）：`title`、`avatar_url`、`cover_url`、`live_detected_at`（本次运行首次确认 LIVE 的单调时钟/时间戳）、`cover_updated_at`。
- 更新条件：仅在既有监控解析成功后，且字段与当前值不同（或进入 LIVE 且尚无封面）时更新；`room_state_updated` 快照附带这些可序列化字段（或新增专用 `room_media_updated` 信号；若新增信号，需由 UI 壳层订阅，禁止页面直接订阅业务内部线程对象）。
- `live_since` / 已直播时长：由 `live_detected_at` 计算，是**本次运行首次确认 LIVE 的近似时间**，不是抖音官方开播时间；软件重启后重新计时，并在 UI 明确说明。
- 未开播时保留最近一次标题/头像/历史封面引用，但 UI 不显示“当前直播封面”；下一次开播或封面 URL 变化时再更新。
- 并发：监控线程只写入不可变字段/快照；封面下载由缓存服务异步执行，不阻塞监控循环。

### 3.3 独立封面缓存服务

建议新增独立模块（名称仅设计建议）：`src/dlrecorder/application/cover_cache_service.py`（或 `infrastructure/covers/`）。

- 线程模型：单后台工作线程或 2 线程池 + 有界队列（容量如 256）；网络 I/O 与图片解码均在工作线程完成；解码后缩放为目标显示尺寸再缓存 QImage/QPixmap 占位数据，主线程只做绘制。
- 请求去重：以规范化 URL（去空白）为键，同一 URL 在队列/进行中/已缓存时不重复请求；同一 room 同时最多 1 个在途下载。
- 限流：全局并发 ≤ 2；下载超时 6s；最多重试 2 次（退避 2s、6s）；单轮监控周期新增封面下载不超过可配置上限（例如 8 个/周期），其余排队；连续失败（如 3 次）进入冷却/负缓存，等待后续监控周期重新提供新 URL 再试。
- 请求头：使用项目既有网络代理/超时配置与常规浏览器 UA；**CDN 是否需要 Referer/UA 待真机验证**，不写入任何用户 Cookie 到封面请求（公开图片请求不使用登录态）。
- 线程安全：UI 更新通过 Qt 队列连接（QueuedConnection）回到主线程；服务停止时取消未开始任务，等待在途任务超时退出；原子写盘避免半张图片。
- 异常隔离：任何封面异常（DNS/TLS/超时/HTTP 4xx/5xx/解码失败/磁盘满）只记录日志与指标，不向监控/录制线程抛异常，不改变房间状态与录制状态。

---

## 4. 缓存与更新策略设计

### 4.1 缓存目录与命名

| 类型 | 建议目录（相对 `data/`） | 命名 | 说明 |
|---|---|---|---|
| 当前直播封面缓存 | `cache/covers/live/{room_id}/` | `{sha1(url)[:16]}.jpg` | URL 内容寻址；同一房间 URL 变化产生新文件，旧缓存按 LRU 清理 |
| 主播头像缓存 | `cache/avatars/{room_id}/` | `{sha1(url)[:16]}.jpg` | 头像单独目录，不与封面混存 |
| 历史录制封面快照 | `covers/recordings/` | `{recording_id}.jpg` | 属于用户历史数据，不参与自动 LRU 清理；随录制记录删除/用户手动清理（沿用现有逻辑） |

- 数据库或历史记录中保存**相对 `data/` 的路径**（如 `covers/recordings/42.jpg`），避免数据目录迁移或跨盘符后失效；现有代码已支持 `DLR_DATA_DIR` 重定向，路径解析统一走现有数据目录解析函数。
- 临时文件先写入同目录 `*.tmp`，完成后 `os.replace` 原子改名；应用异常退出最多遗留 tmp，下次启动清理超过 24h 的 tmp。
- 为控制体积：缓存文件统一缩放至 16:9 的 560×315 或 640×360（QImage 缩放，JPEG 质量约 82–85），单张约 25–60 KB；原图不落盘。
- 与 `data/thumbnails/`（FFmpeg 抽帧）和 `anchor_profiles.avatar_path`（手工档案图）完全分离，不改动它们。

### 4.2 更新条件

| 场景 | 行为 |
|---|---|
| 主播由未开播 → 直播中 | 解析返回的 `cover_url` 非空时请求封面；加载中先显示骨架 |
| 直播中，监控周期返回相同 `cover_url` | 若内存/磁盘缓存命中，直接使用，不重复下载 |
| 直播中，`cover_url` 变化（主播更换封面） | 作为新资源下载，成功后启用新图；下载失败继续使用上一张有效缓存 |
| 主播下播 | 停止为该房间发起新下载；UI 不再将其作为“正在直播封面”展示；缓存文件保留供下次开播/历史引用，按容量策略回收 |
| 封面 URL 带过期签名参数 | 不依赖旧签名 URL 永久有效：每次以最新监控响应返回的 URL 为准；本地已有图片可离线继续展示（文件已落盘） |
| 主播头像 URL 变化 | 同样按 URL 哈希更新；头像缓存可设较长 TTL（如 24h，或按最新 URL 内容寻址自然替换） |
| 网络失败/超时 | 保留上次成功缓存并展示（若有），否则显示占位；写负缓存（默认 5 分钟）避免高频率重复打同一失败 URL；不影响监控周期 |
| 软件关闭/重启 | 磁盘缓存保留；重启后首次展示直接读取磁盘缓存（若监控返回同 URL 命中），再按需异步更新；内存 LRU 清空正常 |

### 4.3 失效处理与回退

- 统一占位：封面加载中为骨架；下载失败且无旧图为虚线“封面暂不可用”占位（带图片图标）；未开播不渲染封面组件（仅头像+状态）。
- 旧图保底：直播中若新 URL 下载失败但本地有该房间上一张有效封面，可继续显示旧封面，同时记录 `warn` 日志（“封面下载超时，保留上一次缓存”）。
- 损坏/非图片响应：解码失败丢弃文件并记负缓存与日志；不反复重试同一坏 URL。
- 历史快照缺失：历史表/录制库显示统一虚线占位（“无历史封面”），绝不回退到主播当前封面，也不用主播头像或 FFmpeg 抽帧缩略图冒充。
- 缓存键冲突：URL 规范化后取 SHA-1 前 16 位；写文件带原始 URL 检查（文件名足够避免冲突，如未来需要可在 metadata 记录原始 URL 哈希全量）。

### 4.4 内存、磁盘容量与清理

- 内存：解码后的显示尺寸位图 LRU，上限建议 120 张或约 80 MB（先到者触发淘汰）；页面只持有引用，不长期持有原图。
- 磁盘：`data/cache/covers/live` 与 `data/cache/avatars` 合计上限建议 500 MB 或 3000 个缓存文件；超出按“最近访问时间（atime/mtime）最旧且当前不在直播”优先淘汰；`data/covers/recordings/` 历史快照不自动删除。
- 清理触发：应用启动后延迟执行一次容量检查 + 每周一次或设置页“清理封面缓存”（P2 可在“诊断与数据安全”增加清理按钮；默认不删除历史快照，若未来提供“清理全部封面缓存”必须明确提示并让用户选择是否包含历史快照）。
- per-room 当前封面：每个主播在 live 缓存目录建议只保留最近 2–3 个 URL 文件（或由总 LRU 自然回收），避免频繁改封面导致单房间占用过大。

### 4.5 请求频率控制（避免激增/阻塞）

- 封面请求只在监控解析返回新 URL 时触发，不随页面切换、UI 刷新、窗口重绘、主题切换而触发。
- 同一 URL 单在途、同房间单在途；全局并发 ≤ 2；有界队列超出时丢弃最旧的非直播中任务或延迟至下一周期。
- 大批主播同时开播：下载任务受队列与全局并发限制；UI 先显示骨架，完成后逐个淡入；不阻塞监控线程与 UI 主线程。
- UI 页面只接收缓存服务信号（命中/加载中/完成/失败），不存在 UI 直接网络调用路径；P2 的代码评审需检查页面层没有任何直接请求抖音/抖音 CDN 的代码。

---

## 5. 历史封面保存与关联方案

### 5.1 方案比较

| 方案 | 做法 | 优点 | 缺点/风险 | 结论 |
|---|---|---|---|---|
| A（推荐）录制开始时保存快照 | 录制启动时取该房间当前直播封面，保存到 `data/covers/recordings/{recording_id}.jpg`，记录引用 | 与主播后续换封面完全解耦；历史展示稳定；文件独立可备份；实现直接 | 需少量磁盘（单张约 25–60 KB）；需新增可空 DB 列；开播瞬间尚未取到封面时可能暂无快照 | **采用** |
| B 仅保存外链 | recordings 表存当时 cover URL | 不占本地磁盘 | 抖音 CDN URL 可能带签名过期，历史图会失效；依赖网络；不符合“不能仅依赖当前直播间封面”的离线可靠要求 | 不采用 |
| C 按场次/主播目录共享 | 以 room_id + session 命名共享 | 相同封面去重 | 主播换封面/多场次易混淆；清理逻辑复杂 | 不采用（每 recording 独立文件更简单可靠） |
| D 用视频抽帧缩略图代替 | 复用现有 `data/thumbnails/` | 无新增字段 | 抽帧不是直播间封面；与历史封面语义不同，会误导用户 | 不采用；两者保持不同来源 |

### 5.2 快照时机与流程（P2 设计）

1. 监控确认 LIVE 后，解析层已拿到 `cover_url`；封面缓存服务异步下载并缓存当前封面（正常网络下在进入录制前通常已有内存/磁盘缓存）。
2. `recording_service._handle_start(room_id, stream_url)` 启动录制记录后，**异步**通知封面快照器：`snapshot_for_recording(recording_id, room_id)`。
3. 快照器从缓存服务获取该房间当前封面：
   - 若已有内存/磁盘缓存：直接复制/解码转存为 `data/covers/recordings/{recording_id}.jpg`；
   - 若尚无缓存：提交一个“录制优先”的封面下载任务（与普通缓存相同的单飞/限流，但在队列中优先），成功后再写入快照；可设短超时窗口（如 15 秒）与最多 1 次重试，期间不阻塞录制；
   - 若最终无封面（下载失败/解析无封面字段）：`cover_path` 保持空，历史记录显示统一占位；**绝不**在录制结束后用主播“当前”封面补写，确保历史快照真实对应开播时/录制开始时的直播封面。
4. 快照写入数据库：`recordings.cover_path = "covers/recordings/{recording_id}.jpg"`（仅成功写入后更新该字段）；写入失败只记日志，不影响录制状态。
5. 录制结束、封装、归档与历史列表均不影响已有封面文件；记录被用户删除时按现有录制删除逻辑同步清理对应快照（P2 明确并加测试；删除确认弹窗中可说明会删除封面快照）。

> 说明：在录制开始瞬间、若当前封面尚未下载完成，则以“录制开始后的首次成功下载（同一 LIVE 场次的封面）”作为该场次快照；同一场次内主播频繁改封面时只取首次成功的一张，确保不会在录制中途替换历史认定。该策略需在 P2 与产品确认后固定。

### 5.3 数据库变更提案（P2 执行条件批准；P1 不执行）

- 目标版本：SCHEMA_VERSION 5 → 6（仅提案）。
- 变更内容：对 `recordings` 表仅执行 `ALTER TABLE recordings ADD COLUMN cover_path TEXT`（可空，默认 NULL）；不修改、不删除既有列；不对旧记录回填；不新建复杂关联表（如未来需要封面元数据如 `cover_captured_at`、`cover_source_url_hash`，可再评估，但 P1/P2 初版保持最小变更）。
- 迁移实现：沿用现有 DB 迁移框架的版本号递增与幂等迁移脚本；迁移前自动备份 `app.db`（或沿用现有备份机制）；执行前在候选环境/测试库验证“旧库升级后读写正常、旧记录 cover_path 为 NULL 显示占位、回滚可恢复备份”。
- 读取兼容：`Recording` 模型/查询新增可选 `cover_path`；缺失或 NULL 时历史页面显示占位；UI 不因列缺失崩溃（灰度/回滚保护）。
- 回滚：恢复迁移前数据库备份 + 回退程序版本；新增列可保留不读（SQLite 列可空无副作用）。
- **硬约束**：在用户明确批准数据库变更前，不得写迁移脚本到生产路径、不得修改 `app.db`、不得在正式/候选发布目录执行迁移。

### 5.4 旧录制记录

- 旧记录没有历史封面，`cover_path` 为 NULL；统一显示虚线占位，不使用主播当前封面补全。
- 现有 `data/thumbnails/{recording_id}.jpg` 视频抽帧缩略图保留原用途；如录制库需要视频缩略图，可继续使用现有缩略图，但字段和 UI 标注必须区分“直播封面快照”和“视频缩略图”，不互相覆盖。
- 不追溯抓取主播历史直播封面（技术上也不可行/不稳定）。

---

## 6. 页面展示规则（与设计方案的接口约定）

| 页面 | 展示规则 | 无封面/未开播/失败 | 数据来源 |
|---|---|---|---|
| 总览 | 正在直播区块展示前 4 位直播主播的 16:9 封面缩略卡 | 未开播不展示；失败占位；无直播空状态 | 内存缓存 + 本地磁盘缓存 |
| 直播监控 | 4 列 16:9 封面卡片为主视觉；未开播列表仅头像 | 未开播不显示空白封面；加载骨架；失败“封面暂不可用” | 缓存服务发布状态 |
| 主播管理 | 仅直播中行显示 52×30 缩略封面；所有行显示主播头像 | 未开播列虚线“未开播”；失败占位 | 同上（头像与封面分别取） |
| 录制历史 | 52×30 历史封面快照；无快照占位 | 旧记录占位；不取当前直播封面 | `recordings.cover_path` 本地文件 |
| 录制库 | 列表缩略图 + 详情封面快照（如存在） | 无快照占位；视频抽帧缩略图如需展示须单独标注 | 历史快照 + 现有缩略图（不混淆） |
| 运行日志 | 输出封面缓存命中/更新/超时警告等真实服务日志 | 无网络日志时按正常日志记录 | 封面缓存服务日志 |

原型中的封面全部为 AI 生成的模拟场景图（音乐/游戏/美食/聊天），只用于视觉评审；原型明确标注“原型数据/模拟数据”。

---

## 7. 风险、限制与待验证清单

| 编号 | 事项 | 当前判定 | 处理/验证计划 |
|---|---|---|---|
| C-01 | 真实直播房间响应是否存在 `cover` 字段及其结构 | **待真机验证** | P2 开始前/初期，在获得用户许可后观察真实开播房间的只读响应样本；若字段不存在或频繁缺失，则 UI 保留占位/不展示当前封面能力，并回报用户，不假装支持 |
| C-02 | 直播封面 CDN 下载是否需要 UA/Referer、是否限制防盗链 | 待验证 | 真机采样后测试常规请求头；失败则记录风险并回报，不绕过访问控制 |
| C-03 | 封面 URL 过期/签名参数有效期 | 待验证 | 本地落盘缓存 + 每次监控响应刷新 URL；验证长直播（超过 URL 有效期）期间封面显示与更新策略 |
| C-04 | 图片格式解码（WebP/AVIF/HEIC 等） | 待验证 | 检查 PySide6/Qt 图片格式插件；不支持时仅解码 JPEG/PNG 或标记失败占位，不引入额外重依赖 |
| C-05 | 请求频率与抖音风控/签名依赖 | 设计控制：只复用现有监控响应，不新增请求周期；全局并发 ≤2 | 真机验证期间观察请求量与稳定性；封面失败不触发监控失败 |
| C-06 | 高并发（大量主播同时开播）下内存/队列/UI 表现 | 设计控制 + 待压测 | P2 使用合成 URL/模拟大量任务压测队列与 LRU 上限 |
| C-07 | 录制开始瞬间尚无封面 | 设计为优先异步快照，允许空快照 | P2 测试慢网络/无网络场景，确认录制不阻塞、历史占位正常 |
| C-08 | 历史封面清理与备份/恢复一致性 | 设计：随记录删除；不自动 LRU | P2 在录制删除、备份恢复、目录迁移（`DLR_DATA_DIR`）测试 |
| C-09 | DB v6 可空列迁移 | **待用户批准**，P1 不执行 | 批准后备份并做迁移/回滚测试；未批准则不实现历史封面持久化（仅能保留当前运行内存态展示） |
| C-10 | 头像 URL 接线 | 数据已确认存在，代码未接线 | P2 与封面字段同批接线，失败回退首字头像 |
| C-11 | `title` 透传缺失 | 已确认 | P2 扩展 `ParseDetail`/适配层/contracts 并补测试 |
| C-12 | 未开播样本仅 3 个且状态均为 4 | 结论范围受限 | 不将未开播结论外推到开播状态；P2 真机验证补足样本 |

> 以上待验证项在 P1 均不标记 PASS；P2 启动后按验证结果更新本表。

---

## 8. P2 实施拆解与测试建议（仅规划，未执行）

1. **解析层可选字段**：扩展 `RoomSnapshot`、`ParseDetail`、`DouyinParseAdapter`、`contracts.validate_parse_detail` 与契约测试；新增缺失字段/异常类型容错用例；断言原有 status/stream_url/title 行为不变。
2. **监控状态**：`RoomState` 保存 `title/avatar_url/cover_url/live_detected_at`，提供不可变快照；监控周期行为不变；补状态更新单测。
3. **封面缓存服务**：下载/解码/缩放/落盘/单飞/限流/重试/负缓存/LRU/容量清理；使用模拟 HTTP 服务单测超时、404、非图片、坏图、磁盘异常；验证不抛异常到监控/录制线程。
4. **录制快照**：`snapshot_for_recording` 异步执行；无网络/慢网络不阻塞录制启动；写 DB 失败不影响录制；删除记录清理快照。
5. **DB v6（需批准）**：最小可空列迁移 + 备份 + 回滚验证。
6. **UI 接线**：首字头像作为默认；封面/封面骨架/失败占位/无封面占位四态；主题 Token 化；历史快照只读本地路径；页面层无任何直连抖音接口请求（代码审查 + 网络调用断言）。
7. **回归验证重点**：添加/删除主播、监控启停、自动/手动录制、多主播任务、录制状态刷新、录制结束处理、自动封装、历史记录、文件打开定位、设置保存恢复、日志、退出重启，加上真实直播房间封面字段验证与弱网/断网测试。