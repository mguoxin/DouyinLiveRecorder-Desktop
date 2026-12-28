# FFmpeg 生命周期与管理

## 1. 定位与版本

- 项目内置 FFmpeg 9.0.2（LGPL-3.0-or-later 共享库构建，非 GPL）：`tools\ffmpeg\bin\ffmpeg.exe` 及同目录 DLL（`avcodec-63.dll`、`avformat-63.dll`、`avutil-61.dll`、`avfilter-12.dll`、`avdevice-63.dll`、`swresample-7.dll`、`swscale-10.dll`）。
- `infrastructure/ffmpeg.py::find_local_ffmpeg()` 查找顺序：
  1. 打包版：`<exe目录>\ffmpeg\bin\ffmpeg.exe`，其次 `<exe目录>\_internal\ffmpeg\bin\ffmpeg.exe`；
  2. 源码版：`<项目根>\tools\ffmpeg\bin\ffmpeg.exe`；
  3. 回退 PATH 命令名 `ffmpeg`。
- 设置 `recording.ffmpeg_path` 可覆盖默认路径；“检测”执行 `ffmpeg -version` 验证可执行文件与版本信息。打包界面/日志/验收应确认实际使用包内 `_internal\ffmpeg\bin\ffmpeg.exe`。

## 2. 录制命令构建

`build_record_command()` 生成默认录制命令：

- `-hide_banner -loglevel warning -y`；
- 仅 HTTP(S) 输入启用网络参数：`-rw_timeout`（默认 15s）、浏览器 UA、`-protocol_whitelist`、`-thread_queue_size` 等；
- 不转码，直接封装为 MPEG-TS（`-c copy` 等价流复制）；
- 刻意不使用 `-reconnect_streamed`/`-reconnect_at_eof`：实测直播结束（EOF）后会反复重连不退出；异常退出的重新解析与续录由 `RecordingService` 负责。

自动封装使用 `-c copy` stream copy 输出 MP4（不兼容回退 MKV），不重编码；原始文件默认保留。

## 3. 启动与进程跟踪

- 使用 `subprocess` 以 `CREATE_NO_WINDOW` 启动，不弹出控制台窗口；stdin 管道保持打开用于发送 `q`。
- 启动后登记进程身份 `(PID, 进程创建时间, 可执行路径)` 到 `data\runtime\ffmpeg_processes.json`；退出时注销。
- Windows Job Object（`KillOnCloseJob`）将子进程绑定到应用 Job：应用被强制结束时子进程随句柄关闭而终止。
- stderr 由独立排空线程持续读取，避免管道反压；写入 `data\logs\` 下有界诊断日志（默认 256KB 轮转 `.1`），写入前对 Cookie/Token/签名/完整流 URL 脱敏。

## 4. 停止顺序与有界等待

`FFmpegProcess.stop()` 按以下顺序执行并如实记录：

1. 向 stdin 发送 `q`，等待优雅退出（默认 grace 5 秒）；
2. 未退出则 `terminate()`，再等待（默认 grace 5 秒）；
3. 仍未退出则 `kill()`，再等待（默认 kill grace 2 秒）；
4. 返回 `FFmpegStopReport(exit_code, graceful, terminated, killed, exited, waited_s)`；无法确认退出时不得记为完成。

应用关闭时 `RecordingService.shutdown()` 有界等待录制线程收尾并停止 FFmpeg，再完成后处理/封面线程关闭；退出过程中窗口短暂无响应属正常。

## 5. 异常恢复与孤儿清理

- 应用启动时读取进程登记表，只终止 PID、创建时间、可执行路径全部匹配的遗留 FFmpeg；身份不符/信息缺失则跳过并保留记录，避免 PID 重用误杀。
- 录制中断后按策略重新解析续录（最多 5 次，退避 2/5/10/20/30 秒），不无限重连；无法确认退出时不在同一输出路径重启。
- 启动恢复会把遗留 `recording` 记录标记 `interrupted` 并按实际文件大小回填；不会自动改为 `completed`。

## 6. 许可与分发

- FFmpeg 为 LGPL 共享库构建：发布包保留 `ffmpeg\LICENSE`、`ffmpeg\README.txt`、`LICENSES\`、`SOURCE-MANIFEST.csv` 与 `FFMPEG-SOURCE-OFFER.txt`；不得改为 GPL 静态构建或删除许可材料。
- 升级 FFmpeg 时必须重新核对版本、组件清单、源码归档/校验和与 LGPL 义务，并记录在发布说明中。