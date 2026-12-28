# 开发环境与依赖

## 1. 环境要求

- Windows 10 / 11 x64（PySide6 GUI 与 DPAPI/Job Object 代码依赖 Windows；自动化测试通过 `QT_QPA_PLATFORM=offscreen` 离屏运行）。
- Python 3.12（本项目验证版本 3.12.16）。
- Git。
- 项目内置 FFmpeg 9.0.2 共享库构建：`tools\ffmpeg\bin\ffmpeg.exe` 与同目录 DLL（`.gitignore` 不跟踪二进制，需从发布包/内部资产目录准备，FFmpeg 版本与校验见 `tools\ffmpeg\README.txt`）。

## 2. 创建虚拟环境与安装

在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -e ".[test,build]"
```

依赖定义见 `pyproject.toml`：

| 依赖 | 用途 |
| --- | --- |
| `PySide6-Essentials>=6.6` | Qt 6 桌面 UI（验证版本 6.12.0） |
| `httpx[http2]>=0.28.1` | 抖音接口 HTTP/2 请求 |
| `pytest>=8`（test extra） | 自动化测试（验证版本 9.2.0） |
| `pyinstaller>=6.22`（build extra） | Windows onedir 构建（验证版本 6.22.3） |

其他第三方许可与组件见仓库根 `THIRD_PARTY_NOTICES.txt`、`LICENSES\`、`SOURCE-MANIFEST.csv`。

## 3. 从源码运行

```powershell
# 推荐使用隔离数据目录，避免污染个人数据
$env:DLR_DATA_DIR = "$env:TEMP\dlr-dev-data"
.\.venv\Scripts\python.exe -m dlrecorder
```

说明：

- 源码运行默认把 `data\` 创建在当前工作目录；建议设置 `DLR_DATA_DIR` 指向临时目录，程序会在其下创建 `data\`。
- `DLR_PARSER=mock` 仅用于开发/自动化验证，不发起真实抖音请求；普通使用不要设置。
- UI 离屏调试：设置 `QT_QPA_PLATFORM=offscreen`。
- Windows 源码运行需要可用桌面会话；无桌面环境可使用离屏模式跑 UI 单元测试。

## 4. 代码风格与提交

- 保持 UI（`presentation/`）与业务（`application/`/`domain/`/`infrastructure/`）边界；不要把网络/FFmpeg 阻塞调用放进 GUI 线程。
- 修改数据库 Schema 必须评估迁移、备份、回滚与故障注入测试；若无必要优先不改 Schema。
- 不提交 `.venv/`、`data/`、`dist/`、`release/`、`tools/ffmpeg/bin/*.exe|dll`、Cookie、日志、真实用户数据、个人路径。
- 提交信息建议：`feat(scope): ...`、`fix(scope): ...`、`docs(scope): ...`、`release: ...`；分阶段小提交便于回滚。
- 日志与诊断必须继续走脱敏逻辑，不打印 Cookie、Token、带签名流地址或代理凭据。

## 5. 关键配置文件

| 文件 | 作用 |
| --- | --- |
| `pyproject.toml` | 包版本、依赖、入口 `dlrecorder`、pytest 配置 |
| `src\dlrecorder\__init__.py` | `__version__`，窗口标题/日志/关于页显示来源 |
| `VERSION.txt` | 发布包内可见的正式版本号 |
| `build\version_info.txt` | PyInstaller Windows EXE 版本资源（FileVersion/ProductVersion） |
| `build\build.ps1` | 构建并复制许可/文档材料到 `dist\DouyinLiveRecorder` |
| `build\pyinstaller.spec` | PyInstaller onedir 打包配置（含内置 FFmpeg 与许可） |
| `.github\workflows\ci.yml` | GitHub Actions Windows Python 3.12 测试工作流 |