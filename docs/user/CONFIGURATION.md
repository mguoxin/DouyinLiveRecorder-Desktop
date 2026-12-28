# 配置指南

程序的用户设置保存在 `data\app.db` 的 `settings` 表中；Cookie 单独通过 Windows DPAPI 加密保存在 `data\runtime\douyin_cookie.bin`，不写入数据库。

## 1. 设置项

| 设置项 | 数据库键 | 默认值 | 说明 |
| --- | --- | --- | --- |
| 主题外观 | `appearance.theme` | 新数据默认深色；旧数据可保留已有值（如 `system`） | `dark` / `light` / `system`；手动选择后锁定，仅 `system` 响应系统主题变化 |
| 录制目录 | `recording.output_dir` | `data\recordings` | 修改后对新开始的录制生效，不移动已有文件 |
| 监控间隔 | `monitor.interval_s` | `120` 秒 | 范围 5–3600 秒；对之后启动的监控任务生效 |
| 录制清晰度 | `recording.quality` | `UHD` | `OD` 原画、`UHD` 超清、`HD` 高清、`SD` 标清、`LD` 流畅；不可用时自动回退 |
| 磁盘最低剩余空间 | `storage.min_free_mb` | `512` MB | 低于阈值阻止开始录制；录制中低于阈值会停止录制并记录，不自动删文件 |
| FFmpeg 路径 | `recording.ffmpeg_path` | 程序内置 FFmpeg | 打包版优先 `_internal\ffmpeg\bin\ffmpeg.exe`；可在设置中点击“检测” |
| 自动封装 | `recording.postprocess_enabled` | `true` | 录制完成后自动无损封装为 MP4/MKV |
| 自动监控默认 | `recording.auto_monitor_default` | `true` | 新增主播默认开启自动监控 |
| 保留原始文件 | `recording.keep_source` | `true` | 自动封装后保留原始录制文件 |
| 自动归档 | `archive.enabled` / `archive.root_dir` / `archive.folder_template` / `archive.name_template` / `archive.delete_source` | 默认关闭、模板 `{anchor}/{date}`、`{date}_{time}_{anchor}_{web_rid}` | 可选的录制完成归档规则；除非明确需要，默认不要开启自动移动/删除源文件 |

> 设置中的路径、间隔、阈值、清晰度、开关均会先校验再保存；不合法值会被拒绝并给出提示。

## 2. 录制目录

- 默认：`<程序目录>\data\recordings\`。
- 修改设置后只影响之后新开始的录制；历史记录中旧文件的位置不会被移动。
- 如录制目录位于移动硬盘/网络盘，请确保程序运行期间路径可用、磁盘剩余空间充足且具有写权限。
- 录制文件是原始 TS 流（不转码）；自动封装输出默认与原始文件同目录（除非另行配置归档）。

## 3. 监控间隔与清晰度

- 监控间隔越短，状态发现越快，但网络请求与 CPU 占用越高；普通使用建议保持默认 120 秒。
- 清晰度选择遵循“目标不可用则回退到可用清晰度”；OD 原画并非所有直播间都提供，默认 UHD 更稳。
- 修改监控间隔后，已启动的监控任务可能仍按旧间隔运行；重新启动监控或重启程序后统一生效。

## 4. Cookie 配置

1. 打开“设置 → 账户与 Cookie”。
2. 将浏览器中已登录抖音的 Cookie 字符串粘贴到输入框并点击“保存”。界面不会回显已保存内容。
3. 程序调用 Windows DPAPI（当前用户范围）加密写入 `data\runtime\douyin_cookie.bin`；仅当前 Windows 用户可解密。
4. Cookie 不会写入 `app.db`、日志、诊断报告或发布包，也不会通过网络发送给除抖音接口外的第三方。
5. 如遇到解析风控，可在设置中点击“清除”，回到匿名访问后重试；Cookie 失效时也可重新粘贴新的 Cookie。
6. 请勿分享 `data\runtime\douyin_cookie.bin` 或截图中的 Cookie 内容。

## 5. 自动封装与源文件

- 自动封装使用 FFmpeg stream copy（不重编码）；输出 MP4，不兼容时回退 MKV。
- 默认 `keep_source=true`，原始 TS 文件保留；请根据自己的磁盘容量决定是否保留（建议保留原文件以便重封装）。
- 自动封装失败不会影响原始录制文件；失败原因可在“自动封装/录制历史”查看并重试。

## 6. 自动归档（可选）

- 自动归档默认关闭；如开启，请确认目标磁盘有足够空间。
- 归档模板支持 `{anchor}`、`{date}`、`{time}`、`{web_rid}` 等占位符；请先在测试目录验证。
- `archive.delete_source` 默认 `false`。在确认归档成功且不再需要原始文件前，不建议开启自动删除源文件；程序不会自动删除历史录制文件。

## 7. 环境变量（高级）

| 变量 | 用途 |
| --- | --- |
| `DLR_DATA_DIR` | 指定**基准目录**，程序在其下创建 `data\`；主要用于自动化验收隔离数据，普通用户无需设置 |
| `DLR_PARSER=mock` | 开发/测试用模拟解析器；普通用户不要设置 |
| `DLR_MOCK_STREAM_URL` | 配合 `DLR_PARSER=mock` 的本地测试流地址；普通用户不要设置 |
| `QT_QPA_PLATFORM=offscreen` | 离屏 UI 测试使用；普通用户不要设置 |

打包版默认以 EXE 所在目录为基准；源码运行默认以当前工作目录为基准。若设置 `DLR_DATA_DIR`，数据会写到该目录下的 `data\`。