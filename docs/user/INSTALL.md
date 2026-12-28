# 安装指南（Windows x64）

## 1. 系统要求

- Windows 10 / 11 x64。
- 可用磁盘空间：程序本体与内置 FFmpeg 约 250 MB；录制文件另计，建议至少预留数 GB。
- 无需安装 Python、FFmpeg、.NET 或数据库；程序为便携版，不写注册表。

## 2. 下载

从 GitHub Release 下载 v1.2.0 资产：

- `DouyinLiveRecorder-v1.2.0-win64.zip`
- `SHA256SUMS.txt`（用于校验下载文件）
- `RELEASE_NOTES.md`（发布说明）

下载地址：<https://github.com/mguoxin/DouyinLiveRecorder-Desktop/releases/tag/v1.2.0>

## 3. 校验下载文件

在 PowerShell 中执行（将路径替换为实际下载路径）：

```powershell
Get-FileHash .\DouyinLiveRecorder-v1.2.0-win64.zip -Algorithm SHA256
```

将输出哈希与 `SHA256SUMS.txt` 中同名文件的 SHA-256 对比，二者必须完全一致。核对失败请不要运行，重新下载。

## 4. 解压与首次启动

1. 右键 ZIP 选择“全部解压缩”，解压到任意**当前用户可写**的文件夹（不要放在 `C:\Program Files` 等只读/受保护目录，也不要直接在压缩包预览窗口内运行）。
2. 进入 `DouyinLiveRecorder\`，双击 `DouyinLiveRecorder.exe`。
3. 首次启动默认使用深色主题，数据目录自动创建为程序同级的 `data\`。
4. 首次使用：在“主播管理”或总览点击“添加主播”，粘贴直播间链接、分享文案或数字房间号，确认后默认自动监控并自动录制。

## 5. SmartScreen 提示

当前 EXE 未进行 Windows 代码签名，首次运行可能出现“Windows 已保护你的电脑 / 未知发布者”。请先确认 ZIP 与 EXE 的 SHA-256 与发布页一致，再选择“更多信息 → 仍要运行”。不要从非官方镜像下载。

## 6. 升级与卸载

### 升级

1. 在程序内正常关闭主窗口，确认托盘/任务管理器中没有残留的 `DouyinLiveRecorder.exe` 或 `ffmpeg.exe`。
2. 备份旧程序目录的整个 `data\` 文件夹（含 `app.db`、设置、历史、封面快照；录制文件如在自定义目录也请单独备份）。
3. 将新版本 ZIP 解压到新的独立目录；把旧版 `data\` 复制到新版本 `DouyinLiveRecorder\data\`。
4. 启动新版本并检查“关于”页版本号、主播列表与设置。旧数据库在程序启动时按既有迁移机制自动兼容；不需要手工改数据库。

### 卸载

程序没有独立安装器：退出程序后删除程序目录即可。**卸载前请先备份 `data\`**；删除程序目录会同时删除其中的数据库、日志与默认位置录制文件。程序不会替你自动删除任何录制文件。

## 7. 数据位置速查

- 数据库：`data\app.db`（SQLite Schema v5）
- 默认录制目录：`data\recordings\`
- 日志：`data\logs\app.log`
- 备份：`data\backups\`
- 封面快照：`data\covers\recordings\`
- 封面/头像缓存：`data\cache\covers\live\`、`data\cache\avatars\`
- Cookie（可选）：`data\runtime\douyin_cookie.bin`（DPAPI 加密）

详见 [数据与备份说明](DATA_AND_BACKUP.md)。