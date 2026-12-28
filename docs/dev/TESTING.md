# 测试指南

## 1. 运行全量测试

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONDONTWRITEBYTECODE = "1"
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

或将输出保存到文件：

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider 1> full_tests.log 2> full_tests.err
```

测试默认使用 `DLR_PARSER=mock`，不发起真实抖音网络请求；涉及 FFmpeg 的集成测试使用项目内置 FFmpeg 与本地生成媒体/本地限速 HTTP 流。测试应全部通过且 stderr 无异常；`tests/test_release_metadata.py` 会验证版本元数据一致性。

## 2. 常用定向回归

```powershell
# 录制/监控/自动封装/历史
.\.venv\Scripts\python.exe -m pytest tests/test_recording_service.py tests/test_postprocess_service.py tests/test_recording_library.py -q

# UI 2.0 页面、主题、封面
.\.venv\Scripts\python.exe -m pytest tests/test_ui2_pages.py tests/test_ui_theme.py tests/test_cover_service.py tests/test_ui_ux_v110.py tests/test_ui_v121_layout.py -q

# 应用启动/关闭、备份恢复
.\.venv\Scripts\python.exe -m pytest tests/test_app.py tests/test_backup.py -q

# 版本元数据
.\.venv\Scripts\python.exe -m pytest tests/test_release_metadata.py -q
```

（测试文件名称以 `tests/` 目录实际内容为准。）

## 3. 测试分层与边界

| 层级 | 内容 | 说明 |
| --- | --- | --- |
| 单元测试 | 解析契约、状态机、设置校验、规则、封面缓存、归档模板、日志脱敏、数据库迁移 | 离线；不访问真实抖音 |
| 组件/集成 | RecordingService + 本地流 + 真实 FFmpeg、PostProcessService 封装探测、备份恢复故障注入、应用启动/关闭 | 使用临时数据目录；不得写用户真实 `data\` |
| UI 测试 | 12 视图构造、三态主题状态与持久化、封面/头像分离、空状态、表格列、DPI 令牌 | `QT_QPA_PLATFORM=offscreen`；演示数据仅用于界面断言 |
| 打包验收 | 正式 EXE 版本资源、窗口标题、启动日志、内置 FFmpeg、正常退出、隔离数据副本核心链路 | 必须在正式构建后重新执行，不能沿用候选包结果 |
| 真实外部验证 | 真实授权直播间开播/录制/封面 | 需要授权房间在线；未满足时标记 `BLOCKED`，不得用 Mock 结果冒充 |

## 4. 测试纪律

- 不删除/放宽业务断言来让测试变绿；修复应针对根因。若修改测试预期，必须说明依据并保留前后证据。
- 新增功能需同步补测试；修复缺陷需先写可复现断言（或保留失败日志）。
- 所有失败、重试与诊断日志保留在对应审计/验收目录，不覆盖历史证据。
- 测试不得访问真实用户数据库、Cookie 或生产目录；需要打包程序验收时使用 `DLR_DATA_DIR` 或 `Application(base_dir=...)` 的隔离副本。
- 真实网络探测只读、需授权；不得录制未授权主播。

## 5. 当前已知验证边界

- 真实授权在线直播间封面端到端：**BLOCKED**（授权测试房间验证时均未开播；详见 `docs/releases/v1.2.1/KNOWN-ISSUES.md`）。
- 24 小时长稳、Windows 10、低配 i3/4GB 真机、多显示器：当前版本未重新验证。
- 真实直播录制：历史上 v1.0.0/v1.1.0 已有 62 分钟级闭环证据；v1.2.0/v1.2.1 正式包验收使用 Mock 解析器 + 内置真实 FFmpeg，不代表已重新完成真实主播录制。