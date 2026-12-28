"""发布元数据一致性：源码版本、包版本、Windows 资源与包内版本文件。"""
from __future__ import annotations

import tomllib
from pathlib import Path

import dlrecorder


ROOT = Path(__file__).resolve().parents[1]


def test_release_version_metadata_is_consistent():
    version = dlrecorder.__version__
    assert version == "1.2.0"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == version
    assert (ROOT / "VERSION.txt").read_text(encoding="utf-8").strip() == version
    version_info = (ROOT / "build" / "version_info.txt").read_text(encoding="utf-8")
    assert 'StringStruct("ProductVersion", "1.2.0")' in version_info
    assert 'StringStruct("FileVersion", "1.2.0.0")' in version_info
    assert "filevers=(1, 2, 0, 0)" in version_info
    assert "prodvers=(1, 2, 0, 0)" in version_info