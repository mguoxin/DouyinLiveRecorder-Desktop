"""基础配置管理（环境变量 + 默认值，不写注册表）。"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


def resolve_base_dir(
    environ: dict[str, str] | None = None,
) -> tuple[Path, str]:
    """返回基础目录及其来源，供启动日志与设置界面明示。

    优先级保持向后兼容：``DLR_DATA_DIR`` > 打包 exe 所在目录 > 当前工作目录。
    """
    env = os.environ if environ is None else environ
    override = (env.get("DLR_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser(), "环境变量 DLR_DATA_DIR"
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent, "程序所在目录"
    return Path.cwd(), "当前工作目录"


@dataclass
class AppConfig:
    data_dir: Path
    db_path: Path
    log_dir: Path
    recordings_dir: Path
    monitor_interval_s: float = 120.0  # 候选默认值，待测试确定
    state_expire_threshold_s: float = 600.0
    max_stream_url_len: int = 0  # 不持久化流地址
    base_dir: Path | None = None
    base_dir_source: str = ""

    @classmethod
    def from_base_dir(cls, base_dir: Path, *, source: str = "") -> "AppConfig":
        data_dir = Path(base_dir) / "data"
        return cls(
            data_dir=data_dir,
            db_path=data_dir / "app.db",
            log_dir=data_dir / "logs",
            recordings_dir=data_dir / "recordings",
            base_dir=Path(base_dir),
            base_dir_source=source,
        )
