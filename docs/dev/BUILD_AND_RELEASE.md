# 构建、发布与回滚流程

## 1. 版本元数据同步（正式定版必查）

正式版本号必须同时更新并保持一致：

1. `src\dlrecorder\__init__.py` 的 `__version__`（窗口标题、关于页、启动日志来源）。
2. `pyproject.toml` 的 `[project].version`（PEP 440）。
3. `VERSION.txt`（发布包根目录可见版本信息）。
4. `build\version_info.txt`：`filevers`/`prodvers`、`FileVersion`（四段数字，如 `1.2.1.0`）、`ProductVersion`（显示版本，如 `1.2.1`）。
5. `README.md` 徽章/下载入口、`CHANGELOG.md`、`docs\releases\v1.2.1\V1.2.1-RELEASE-NOTES.md`。
6. Git 提交、Tag `v1.2.1`、GitHub Release 标题与附件、发布报告。

> 不要通过修改已构建 EXE 的字符串来“改版本”；必须用正式源码重新构建。`tests/test_release_metadata.py` 会检查源码、pyproject、VERSION 与版本资源一致。

## 2. 构建前检查

```powershell
git status --short --branch
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -c "import PyInstaller; print(PyInstaller.__version__)"
```

- 工作区中仅应包含本次要提交的修改；不得把 `data/`、Cookie、个人路径、测试数据、审计临时文件带入发布包。
- 确认 `tools\ffmpeg\bin\ffmpeg.exe` 与 DLL 存在且版本正确。

## 3. 执行构建

```powershell
.\build\build.ps1
```

脚本行为：

- 调用 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean build\pyinstaller.spec`。
- 产物：`dist\DouyinLiveRecorder\DouyinLiveRecorder.exe` + `_internal\`（含 `_internal\ffmpeg\bin\ffmpeg.exe` 与 DLL）。
- 复制到发布根目录：`LICENSE`、`THIRD_PARTY_NOTICES.txt`、`SOURCE-MANIFEST.csv`、`FFMPEG-SOURCE-OFFER.txt`、`README.md`、`CHANGELOG.md`、`VERSION.txt`、`LICENSES\`、`docs\user\`、`docs\screenshots\release-1.2.1\`、`docs\releases\v1.2.1\KNOWN-ISSUES.md`（截图与已知问题目录均由脚本按 `VERSION.txt` 自动匹配版本）。
- 不包含：`.venv`、源码仓库测试目录、数据库、日志、Cookie、录制文件、个人配置、`_audit` 历史材料。

## 4. 构建产物检查

构建完成后至少验证：

1. `dist\DouyinLiveRecorder\DouyinLiveRecorder.exe` 文件版本信息：`FileVersion=1.2.1.0`、`ProductVersion=1.2.1`。
2. 包内 `VERSION.txt` 为 `1.2.1`；`README.md`/许可材料/第三方声明存在；`_internal\ffmpeg\bin\ffmpeg.exe` 存在。
3. 不存在 `data/`、`app.db`、`douyin_cookie.bin`、`*.log` 或用户名个人路径（扫描文件名与内容）。
4. 实际启动 EXE（隐藏/隔离数据目录），验证启动日志 `版本=1.2.1`、窗口标题 `抖音直播录制工具 v1.2.1`、FFmpeg 路径指向包内，正常关闭无残留进程。
5. 在隔离数据副本上执行核心链路验收（添加主播→自动监控/录制→自动封装→历史→主题→封面不可达降级→重启）。
6. 计算 ZIP 与 EXE 的 SHA-256，写入 `SHA256SUMS.txt`，并在发布报告记录。

## 5. 生成发布 ZIP 与校验文件

发布目录建议位于仓库外的发布归档区，例如 `<项目归档>\02-Releases\Stable\v1.2.1\`（保留历史候选与正式版，不覆盖旧版本）：

```text
DouyinLiveRecorder-v1.2.1-win64.zip     顶层唯一目录 DouyinLiveRecorder/，包含完整 onedir 程序
SHA256SUMS.txt                            ZIP 与核心 EXE 的 SHA-256
SOURCE-COMMIT.txt                        源码分支/提交与标签
RELEASE_NOTES.md                         发布说明
```

ZIP 内不得包含 `data/`；压缩前确认目录结构与候选包一致（顶层 `DouyinLiveRecorder/`）。计算哈希：

```powershell
Get-FileHash .\DouyinLiveRecorder-v1.2.1-win64.zip -Algorithm SHA256
Get-FileHash .\DouyinLiveRecorder\DouyinLiveRecorder.exe -Algorithm SHA256
```

## 6. Git 与 GitHub 发布

1. 在发布分支（如 `develop/v1.2`）分阶段提交：版本元数据/构建配置、文档与仓库治理、最终测试与发布证据。
2. 推送分支（不得 force push；不得覆盖已有标签；不得删除历史候选与审计证据）。
3. 创建并推送 `v1.2.1` Tag，指向实际构建来源提交；确认标签与提交对应。
4. 创建 GitHub Release（正式稳定版，非 Pre-release），上传 ZIP、`SHA256SUMS.txt`、`RELEASE_NOTES.md`；Release Notes 必须包含已知问题（含真实在线封面验证 BLOCKED）与 ZIP SHA-256。
5. 核对远端 Release 附件大小/下载可访问性、标签、README、仓库描述/Topics、默认分支。
6. 生成 `V1.2.1_RELEASE_REPORT.md` 并随发布归档。

## 7. 回滚方案

- **源码回滚**：使用 `git revert <commit>` 生成回滚提交，不重写历史、不强推；数据库无 Schema 变化（v1.2.1 保持 v5），回退程序不涉及数据迁移。
- **发布物回滚**：保留旧正式版与历史候选 ZIP 不删除；如需撤回 Release，改为 Draft/编辑说明，不覆盖 `v1.2.1` 或历史 `v1.2.0` Tag（除非经所有者明确批准并记录证据）。
- **用户数据回滚**：升级前备份整个 `data\`（含 `app.db`、录制目录、`covers\recordings`）；回退程序前先正常退出并备份当前 `data\`；不得通过删除用户数据解决启动问题。
- 生产目录替换不属于常规 GitHub 发布步骤，必须单独获得明确批准并保留备份/回滚条件。