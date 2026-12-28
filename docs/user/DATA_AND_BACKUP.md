# 数据目录、备份与恢复

## 1. 数据目录位置

打包版以 `DouyinLiveRecorder.exe` 所在目录为基准，默认数据位于同级 `data\`：

```text
data\
  app.db                          SQLite 数据库（Schema v5）
  recordings\                     原始录制文件（默认；可在设置中修改）
  logs\                           应用日志（app.log、FFmpeg 诊断日志等）
  backups\                        数据库备份与恢复安全副本
  runtime\                        进程登记表、DPAPI 加密 Cookie
    ffmpeg_processes.json         本应用启动的 FFmpeg 进程身份登记
    douyin_cookie.bin             可选 Cookie（Windows DPAPI 当前用户加密）
  covers\recordings\              录制历史封面侧车快照（{recording_id}.jpg）
  cache\covers\live\              当前直播封面缓存（可清理）
  cache\avatars\                  主播头像缓存（可清理）
  thumbnails\                     FFmpeg 抽帧视频缩略图
  migration_backups\              数据库 Schema 迁移前自动备份（如发生迁移）
```

源码运行默认以当前工作目录为基准；`DLR_DATA_DIR` 可指定基准目录（程序会在其下创建 `data\`）。

## 2. 哪些数据重要

| 数据 | 是否可重建 | 建议 |
| --- | --- | --- |
| `data\app.db` | 否（包含主播、设置、录制历史、标签、规则等） | 必须备份 |
| `data\recordings\` 与自定义录制目录 | 否（原始录制/封装视频） | 必须备份/自行保留 |
| `data\covers\recordings\` | 否（历史封面快照） | 建议随数据库一起备份 |
| `data\runtime\douyin_cookie.bin` | 可从浏览器重新获取 Cookie | 备份时注意保密，不要上传/分享 |
| `data\cache\`、`data\thumbnails\` | 可重新生成/缓存 | 可清理，非核心 |
| `data\logs\` | 诊断用 | 不需要长期保存；反馈问题时可提供脱敏片段 |

## 3. 程序内备份

打开“设置 → 诊断与数据安全”：

1. **备份数据**：使用 SQLite Online Backup API 生成一致性数据库备份并校验完整性，保存到 `data\backups\`。
2. **恢复备份**：界面只登记恢复请求；正常退出并重新启动后才会替换数据库。
3. 恢复前会自动将当前数据库复制为安全副本（`data\backups\pre-restore-*.db` 等）；当前数据库损坏无法读取时，会把损坏现场重命名保留后再应用有效备份，不会直接丢弃现场。
4. 备份/恢复仅针对数据库，不移动、不删除任何录制文件。需要完整备份时请同时复制录制目录与 `data\covers\recordings\`。

## 4. 手动完整备份（推荐升级/迁移前执行）

1. 正常退出程序（确保 `DouyinLiveRecorder.exe` 与 FFmpeg 均不再运行）。
2. 复制整个 `data\` 到独立位置（例如带日期的备份文件夹）；如录制目录在自定义位置，也一并复制。
3. 校验复制后的 `data\app.db` 可打开且文件大小完整。
4. 升级/迁移时把备份的 `data\` 复制到新版本程序目录，再启动新版本并检查主播、历史、设置与录制文件路径。
5. 不要用旧版本覆盖新版本写入后的数据库；如需回退程序版本，请使用升级前的备份并保留现场，不要删除现有数据。

## 5. 清理与安全

- 程序不会自动删除录制文件；删除录制记录会把对应媒体文件移入 Windows 回收站，并在数据库保留 `deleted` 记录。
- 可安全清理的缓存：`data\cache\covers\live\`、`data\cache\avatars\`（会重新下载）；`data\covers\recordings\` 为历史快照，除非确认不需要，否则不要清理。
- 当前已知次要限制：删除录制记录时不会同步清理 `data\covers\recordings\{recording_id}.jpg`；可手动删除对应快照。
- 共享诊断日志或截图前先检查是否包含个人路径、房间名或账号信息；不要提供 Cookie 文件或带签名流 URL。
- 删除程序目录即卸载，但也会一并删除程序目录内的 `data\`；卸载前务必先备份。