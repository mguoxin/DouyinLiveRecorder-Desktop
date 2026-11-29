"""迁移包（数据迁移）安全性与恢复演练测试。"""
from __future__ import annotations

import json
import sqlite3
import threading
import zipfile
from pathlib import Path

import pytest

from dlrecorder.infrastructure import backup as backup_module
from dlrecorder.infrastructure.backup import export_migration_package, verify_sqlite
from dlrecorder.infrastructure.db import Database


@pytest.fixture
def populated(tmp_path: Path):
    data_dir = tmp_path / "data"
    db = Database(data_dir / "app.db")
    room_id = db.add_room("mig-rid", "迁移主播", "anchor-mig")
    recordings_dir = data_dir / "recordings"
    recordings_dir.mkdir(parents=True, exist_ok=True)
    clip = recordings_dir / "clip.ts"
    clip.write_bytes(b"\x47" + b"\x00" * 187)
    recording_id = db.start_recording(room_id, str(clip))
    db.finish_recording(recording_id, "completed", clip.stat().st_size)
    db.create_tag("精选", "#ff0000")
    thumbnails = data_dir / "thumbnails"
    thumbnails.mkdir(parents=True, exist_ok=True)
    (thumbnails / f"{recording_id}.jpg").write_bytes(b"jpeg-data")
    # 不应进入迁移包的内容
    runtime = data_dir / "runtime"
    runtime.mkdir()
    (runtime / "douyin_cookie.bin").write_bytes(b"cookie-secret")
    (runtime / "ffmpeg_processes.json").write_text("{}", encoding="utf-8")
    logs = data_dir / "logs"
    logs.mkdir()
    (logs / "app.log").write_text("log line", encoding="utf-8")
    env = type("Env", (), {})()
    env.db = db
    env.data_dir = data_dir
    env.recording_id = recording_id
    try:
        yield env
    finally:
        db.close()


def _manifest(archive: zipfile.ZipFile) -> dict:
    return json.loads(archive.read("manifest.json").decode("utf-8"))


def test_package_contains_only_database_thumbnails_and_manifest(populated, tmp_path):
    dest = tmp_path / "migration.zip"
    export_migration_package(
        populated.db, populated.data_dir, dest, app_version="1.1.0"
    )

    with zipfile.ZipFile(dest) as archive:
        names = set(archive.namelist())
        assert names == {
            "app.db",
            "manifest.json",
            f"thumbnails/{populated.recording_id}.jpg",
        }
        joined = "\n".join(names).lower()
        assert "cookie" not in joined
        assert "runtime" not in joined
        assert "logs" not in joined
        assert "recordings" not in joined

        manifest = _manifest(archive)
        assert manifest["format"] == "dlr-migration-package"
        assert manifest["database"]["rooms"] == 1
        assert manifest["database"]["recordings"] == 1
        assert manifest["thumbnails"]["count"] == 1
        assert manifest["thumbnails"]["bytes"] == len(b"jpeg-data")


def test_manifest_matches_database_copy(populated, tmp_path):
    dest = tmp_path / "migration.zip"
    export_migration_package(populated.db, populated.data_dir, dest)
    extracted = tmp_path / "extracted"
    with zipfile.ZipFile(dest) as archive:
        archive.extractall(extracted)
        manifest = _manifest(archive)

    ok, message = verify_sqlite(extracted / "app.db")
    assert ok, message
    conn = sqlite3.connect(str(extracted / "app.db"))
    try:
        rooms = conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
        recordings = conn.execute("SELECT COUNT(*) FROM recordings").fetchone()[0]
        tags = conn.execute("SELECT name FROM tags").fetchall()
        web_rid = conn.execute("SELECT web_rid FROM rooms").fetchone()[0]
        status = conn.execute("SELECT status FROM recordings").fetchone()[0]
    finally:
        conn.close()
    assert rooms == manifest["database"]["rooms"] == 1
    assert recordings == manifest["database"]["recordings"] == 1
    assert tags == [("精选",)]
    assert web_rid == "mig-rid"
    assert status == "completed"


def test_package_export_is_consistent_under_concurrent_writes(populated, tmp_path):
    dest = tmp_path / "migration.zip"
    stop = threading.Event()
    errors: list[Exception] = []

    def writer() -> None:
        try:
            counter = 0
            while not stop.is_set() and counter < 50:
                counter += 1
                populated.db.add_room(f"rid-concurrent-{counter}", "并发")
        except Exception as exc:  # noqa: BLE001 - 测试线程记录错误
            errors.append(exc)

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    try:
        export_migration_package(populated.db, populated.data_dir, dest)
    finally:
        stop.set()
        thread.join(timeout=10)

    assert not errors
    with zipfile.ZipFile(dest) as archive:
        assert archive.testzip() is None
        manifest = _manifest(archive)
        archive.extract("app.db", tmp_path / "snapshot")
    ok, message = verify_sqlite(tmp_path / "snapshot" / "app.db")
    assert ok, message
    conn = sqlite3.connect(str(tmp_path / "snapshot" / "app.db"))
    try:
        rooms = conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
    finally:
        conn.close()
    # 清单计数必须与快照数据库一致（不会因并发写入而错位）。
    assert rooms == manifest["database"]["rooms"]


def test_export_failure_leaves_no_partial_file(populated, tmp_path, monkeypatch):
    dest = tmp_path / "migration.zip"

    def broken_write(self, filename, arcname=None, compress_type=None, compresslevel=None):
        raise OSError("模拟磁盘写入失败")

    monkeypatch.setattr(zipfile.ZipFile, "write", broken_write)
    with pytest.raises(OSError):
        export_migration_package(populated.db, populated.data_dir, dest)

    assert not dest.exists()
    assert not list(tmp_path.glob("*.part"))


def test_export_directory_unwritable_reports_error(populated, tmp_path, monkeypatch):
    dest = tmp_path / "migration.zip"
    real_replace = backup_module.os.replace

    def deny_replace(src, dst, *args, **kwargs):
        if Path(dst) == dest:
            raise PermissionError("模拟目标不可写")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(backup_module.os, "replace", deny_replace)
    with pytest.raises(OSError):
        export_migration_package(populated.db, populated.data_dir, dest)
    assert not dest.exists()
    assert not list(tmp_path.glob("*.part"))
