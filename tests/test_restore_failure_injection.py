"""数据库恢复失败注入测试（FU-002 专项）。

覆盖损坏库、备份损坏、写入异常、临时文件残留、数据库被占用等失败路径，
确认：原库/现场不丢失、不产生空库、恢复失败可留痕、成功后可正常打开。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from dlrecorder.infrastructure import backup as backup_module
from dlrecorder.infrastructure.backup import (
    RESTORE_REQUEST_NAME,
    apply_pending_restore,
    prepare_restore,
    verify_sqlite,
)
from dlrecorder.infrastructure.db import Database


def _room_ids(db_path: Path) -> list[str]:
    db = Database(db_path)
    try:
        return [room.web_rid for room in db.list_rooms()]
    finally:
        db.close()


def _make_backup(tmp_path: Path, names: list[str], *, backup_name: str) -> Path:
    # 每个备份使用独立源库，避免后一次备份把前一次的主播一起带上。
    data_dir = tmp_path / f"source_{Path(backup_name).stem}"
    db = Database(data_dir / "app.db")
    try:
        for name in names:
            db.add_room(name, f"主播-{name}")
        return db.backup_to(tmp_path / backup_name)
    finally:
        db.close()


def _garbage_db(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "app.db"
    path.write_bytes(b"not a sqlite database at all")
    return path


def test_corrupt_db_with_wal_and_shm_keeps_all_sidecars(tmp_path):
    data_dir = tmp_path / "data"
    db_path = _garbage_db(data_dir)
    wal = Path(str(db_path) + "-wal")
    shm = Path(str(db_path) + "-shm")
    wal.write_bytes(b"fake-wal-bytes")
    shm.write_bytes(b"fake-shm-bytes")
    backup = _make_backup(tmp_path, ["wal-room"], backup_name="valid.db")

    prepare_restore(backup, data_dir)
    result = apply_pending_restore(data_dir)

    assert result is not None and result.applied is True
    assert result.corrupt_copy is not None
    corrupt = result.corrupt_copy
    assert corrupt.read_bytes() == b"not a sqlite database at all"
    assert Path(str(corrupt) + "-wal").read_bytes() == b"fake-wal-bytes"
    assert Path(str(corrupt) + "-shm").read_bytes() == b"fake-shm-bytes"
    assert _room_ids(db_path) == ["wal-room"]


def test_restore_uses_requested_backup_among_multiple(tmp_path):
    data_dir = tmp_path / "data"
    db = Database(data_dir / "app.db")
    db.add_room("current", "当前")
    db.close()
    older = _make_backup(tmp_path, ["older"], backup_name="older.db")
    newer = _make_backup(tmp_path, ["newer-one", "newer-two"], backup_name="newer.db")

    prepare_restore(older, data_dir)
    result = apply_pending_restore(data_dir)

    assert result is not None and result.applied is True
    assert _room_ids(data_dir / "app.db") == ["older"]
    # 未被选中的备份保持原样，仍可校验。
    assert _room_ids(newer) == ["newer-one", "newer-two"]
    ok, message = verify_sqlite(older)
    assert ok, message


def test_backup_corrupted_after_registration_fails_safely(tmp_path, caplog):
    data_dir = tmp_path / "data"
    db = Database(data_dir / "app.db")
    db.add_room("keep-me", "保留")
    db.close()
    backup = _make_backup(tmp_path, ["from-backup"], backup_name="valid.db")
    prepare_restore(backup, data_dir)
    backup.write_bytes(b"corrupted later")

    result = apply_pending_restore(data_dir)

    assert result is not None and result.applied is False
    assert "恢复失败" in result.message
    assert _room_ids(data_dir / "app.db") == ["keep-me"]
    assert (data_dir / "restore_request.failed.json").is_file()
    assert not (data_dir / RESTORE_REQUEST_NAME).exists()
    assert not (data_dir / "app.db.restore.tmp").exists()
    assert any("恢复" in record.message for record in caplog.records)


def test_all_backups_corrupt_are_rejected_before_any_write(tmp_path):
    data_dir = tmp_path / "data"
    db = Database(data_dir / "app.db")
    db.add_room("untouched", "未动")
    db.close()
    first = tmp_path / "bad1.db"
    second = tmp_path / "bad2.db"
    first.write_bytes(b"bad-one")
    second.write_bytes(b"bad-two")

    for candidate in (first, second):
        with pytest.raises(ValueError):
            prepare_restore(candidate, data_dir)

    assert not (data_dir / RESTORE_REQUEST_NAME).exists()
    assert _room_ids(data_dir / "app.db") == ["untouched"]


def test_exception_while_copying_backup_keeps_current_db(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    db = Database(data_dir / "app.db")
    db.add_room("still-here", "仍在")
    db.close()
    backup = _make_backup(tmp_path, ["from-backup"], backup_name="valid.db")
    prepare_restore(backup, data_dir)

    calls = {"count": 0}
    real_copy = backup_module._copy_database

    def flaky_copy(src, dest):
        calls["count"] += 1
        if calls["count"] >= 2:
            raise OSError("模拟复制中断")
        return real_copy(src, dest)

    monkeypatch.setattr(backup_module, "_copy_database", flaky_copy)
    result = apply_pending_restore(data_dir)

    assert result is not None and result.applied is False
    assert _room_ids(data_dir / "app.db") == ["still-here"]
    assert (data_dir / "backups").is_dir()
    assert list((data_dir / "backups").glob("pre-restore-*.db"))
    assert not (data_dir / "app.db.restore.tmp").exists()


def test_restore_fails_cleanly_when_database_is_locked(tmp_path):
    data_dir = tmp_path / "data"
    db = Database(data_dir / "app.db")
    db.add_room("locked-room", "占用")
    db.close()
    backup = _make_backup(tmp_path, ["from-backup"], backup_name="valid.db")
    prepare_restore(backup, data_dir)

    # 切换到回滚日志并以排他事务占用数据库，模拟其他进程长期写锁。
    lock_conn = sqlite3.connect(str(data_dir / "app.db"), timeout=1)
    try:
        lock_conn.execute("PRAGMA journal_mode=DELETE")
        lock_conn.execute("BEGIN EXCLUSIVE")
        lock_conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES ('lock','1','x')"
        )
        result = apply_pending_restore(data_dir)
    finally:
        lock_conn.rollback()
        lock_conn.close()

    assert result is not None
    # 被占用时不允许替换数据库；无论成功与否都不能丢失用户数据。
    if result.applied:
        assert _room_ids(data_dir / "app.db") == ["from-backup"]
    else:
        assert _room_ids(data_dir / "app.db") == ["locked-room"]
        assert (data_dir / "restore_request.failed.json").is_file()
        # 正常库被占用不得被误判为损坏库而隔离。
        assert not list(data_dir.glob("app.db.corrupt-*"))


def test_copy_verification_failure_replays_quarantined_database(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    db_path = _garbage_db(data_dir)
    backup = _make_backup(tmp_path, ["from-backup"], backup_name="valid.db")
    prepare_restore(backup, data_dir)

    real_verify = backup_module.verify_sqlite

    def verify_with_failure(path):
        if Path(path).name.endswith(".restore.tmp"):
            return False, "模拟恢复后校验失败"
        return real_verify(path)

    monkeypatch.setattr(backup_module, "verify_sqlite", verify_with_failure)
    result = apply_pending_restore(data_dir)

    assert result is not None and result.applied is False
    assert result.corrupt_copy is None
    assert db_path.read_bytes() == b"not a sqlite database at all"
    assert not list(data_dir.glob("app.db.corrupt-*"))
    assert (data_dir / "restore_request.failed.json").is_file()


def test_stale_restore_temp_and_missing_db_recover(tmp_path):
    """模拟上次恢复在隔离后中断：无主库、遗留临时文件，再次启动应完成恢复。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    backup = _make_backup(tmp_path, ["from-backup"], backup_name="valid.db")
    stale_corrupt = data_dir / "app.db.corrupt-20260101_000000"
    stale_corrupt.write_bytes(b"old corrupt bytes")
    (data_dir / "app.db.restore.tmp").write_bytes(b"partial copy")
    (data_dir / RESTORE_REQUEST_NAME).write_text(
        json.dumps({"backup_path": str(backup.absolute())}), encoding="utf-8"
    )

    result = apply_pending_restore(data_dir)

    assert result is not None and result.applied is True
    assert _room_ids(data_dir / "app.db") == ["from-backup"]
    assert stale_corrupt.read_bytes() == b"old corrupt bytes"
    assert not (data_dir / "app.db.restore.tmp").exists()
    assert not (data_dir / RESTORE_REQUEST_NAME).exists()


def test_restore_request_records_absolute_backup_path(tmp_path):
    data_dir = tmp_path / "data"
    backup = _make_backup(tmp_path, ["abs"], backup_name="valid.db")
    request = prepare_restore(backup, data_dir)
    payload = json.loads(request.read_text(encoding="utf-8"))
    assert Path(payload["backup_path"]).is_absolute()


def test_prepare_restore_reports_unwritable_data_dir(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    backup = _make_backup(tmp_path, ["x"], backup_name="valid.db")
    real_replace = backup_module.os.replace

    def deny_request_write(src, dst, *args, **kwargs):
        if Path(dst).name == RESTORE_REQUEST_NAME:
            raise PermissionError("模拟目录不可写")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(backup_module.os, "replace", deny_request_write)
    with pytest.raises(OSError):
        prepare_restore(backup, data_dir)
    assert not (data_dir / RESTORE_REQUEST_NAME).exists()


def test_replace_failure_keeps_current_database(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    db = Database(data_dir / "app.db")
    db.add_room("keep", "保留")
    db.close()
    backup = _make_backup(tmp_path, ["from-backup"], backup_name="valid.db")
    prepare_restore(backup, data_dir)
    real_replace = backup_module.os.replace

    def deny_db_replace(src, dst, *args, **kwargs):
        if Path(dst).name == "app.db":
            raise PermissionError("模拟替换数据库失败")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(backup_module.os, "replace", deny_db_replace)
    result = apply_pending_restore(data_dir)

    assert result is not None and result.applied is False
    assert _room_ids(data_dir / "app.db") == ["keep"]
    assert (data_dir / "restore_request.failed.json").is_file()
    assert not (data_dir / "app.db.restore.tmp").exists()
