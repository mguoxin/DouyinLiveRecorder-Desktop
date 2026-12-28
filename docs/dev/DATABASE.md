# 数据库结构（Schema v5）

数据库为 SQLite（WAL 模式），默认位于 `data\app.db`；连接使用 `check_same_thread=False + RLock`，写事务由调用方管理。**v1.2.1 继续沿用 Schema v5，未修改数据库 Schema**；历史封面使用 `data\covers\recordings\{recording_id}.jpg` 侧车文件，不新增列。

## 1. 表清单

| 表 | 主键/关键字段 | 说明 |
| --- | --- | --- |
| `schema_version` | `version` | 当前 Schema 版本（v5） |
| `rooms` | `id`, `web_rid`, `display_name`, `anchor_id`, `nickname`, `enabled` | 主播/直播间配置 |
| `room_preferences` | `room_id`, `auto_monitor`, `auto_record`, `monitor_paused` | 房间偏好；新增主播默认自动监控、自动录制 |
| `settings` | `key`, `value` | 用户设置键值（不存 Cookie/凭据） |
| `monitor_sessions` | `id`, `room_id`, `started_at`, `ended_at`, `status`, `error_message`, 快照字段 | 监控会话历史 |
| `recordings` | `id`, `room_id`, `session_id`, `started_at`, `ended_at`, `file_path`, `file_size`, `status`, `archive_status`, `archive_path`, `duration_s`, `width`, `height`, `video_codec`, `audio_codec`, `thumbnail_path`, `metadata_status`, `favorite`, `note`, 快照字段 | 录制记录；状态含 `recording`/`completed`/`failed`/`interrupted`/`deleted` 等 |
| `postprocess_jobs` | `id`, `recording_id`, `attempt_no`, `source_path`, `output_path`, `container`, `status`, `trigger`, `exit_code`, `command`, `error`, `stderr`, `log_path`, 大小/时长/编码 | 自动无损封装任务（每次重试新增一行） |
| `archive_jobs` | `id`, `recording_id`, `source_path`, `target_path`, `status`, `attempts`, `sha256`, `error` | 可选归档任务 |
| `tags` | `id`, `name`, `color` | 录制库标签 |
| `recording_tags` | `recording_id`, `tag_id` | 录制-标签关联（CASCADE） |
| `anchor_profiles` | `room_id`, `avatar_path`, `bio`, `note` | 录制库主播档案（`avatar_path` 为手工本地头像，不是直播封面） |
| `automation_rules` | `id`, `room_id`, `name`, `rule_type`, `enabled`, `priority`, `config` | 自动化规则配置 |
| `rule_runs` | `id`, `rule_id`, `room_id`, `status`, `started_at`, `finished_at`, `message` | 自动化规则运行记录 |

> `recordings.thumbnail_path` 为 FFmpeg 抽帧缩略图；`anchor_profiles.avatar_path` 为手工档案头像；直播封面与历史快照不写入数据库，避免把不同语义混为一谈。

## 2. 迁移与备份规则

- 迁移实现位于 `infrastructure/db.py`：版本号递增、每步先备份到 `data\migration_backups\`、事务内迁移、迁移后完整性/字段验证；已有旧库打开时自动补齐兼容结构。
- 任何新 Schema 变更必须：评估必要性（能用侧车文件/独立表等低风险方案优先）、新增迁移测试、故障注入、迁移前备份、回滚/恢复演练与文档更新。
- 恢复备份：备份请求先登记，退出重启后在打开数据库前应用；当前库会先复制安全副本；当前库损坏无法读取时重命名保留现场（`app.db.corrupt-<时间戳>*`）再应用有效备份。正常恢复路径与安全副本语义保持不变。
- 数据库备份使用 SQLite Online Backup API，存在 WAL 时也能取得一致快照并校验完整性；备份/恢复不删除录制文件。

## 3. 查询与写入约束

- 录制终态必须先在数据库中提交，再释放活动状态并发信号（见录制状态不变式）。
- `Database.set_settings(mapping)` 使用 `BEGIN IMMEDIATE` 批量提交；不要在已有事务中嵌套调用。
- 删除录制记录调用 `mark_recordings_deleted()` 仅把状态改为 `deleted`，不删除数据库历史行；媒体文件由库服务移入回收站。
- 数据库初始化与升级失败必须保留原文件/备份并给出可读提示；禁止通过删除用户数据库“修复”启动问题。