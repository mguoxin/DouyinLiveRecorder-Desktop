"""数据库备份与安全恢复。

恢复采用“下次启动时替换”的方式，避免在监控/录制运行期间替换正在使用的数据库：
1. 界面只登记恢复请求，不直接改动当前数据库。
2. 应用启动时、打开数据库之前应用请求。
3. 替换前先为当前数据库创建安全副本并校验；副本校验失败说明当前库已损坏，
   此时把当前库重命名为 `app.db.corrupt-<时间戳>` 保留现场，再继续用备份恢复。
4. 全程不删除录制文件，也不删除旧数据库的安全副本或损坏库现场。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

RESTORE_REQUEST_NAME = "restore_request.json"
REQUIRED_TABLES = {"rooms", "monitor_sessions", "recordings", "settings"}
_COPY_LOCK_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class RestoreResult:
    applied: bool
    message: str
    safety_copy: Optional[Path] = None
    corrupt_copy: Optional[Path] = None


class DatabaseBusyError(RuntimeError):
    """数据库被其他进程占用，不能安全读取或替换。"""


def verify_sqlite(path: Path) -> tuple[bool, str]:
    """校验文件是完整可用的本应用数据库。"""
    path = Path(path)
    if not path.is_file():
        return False, "备份文件不存在"
    try:
        uri = f"{path.absolute().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as e:
        return False, f"无法打开备份文件: {e}"
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        if row is None or row[0] != "ok":
            reason = row[0] if row else "无结果"
            return False, f"备份完整性检查失败: {reason}"
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        missing = REQUIRED_TABLES - tables
        if missing:
            return False, f"备份缺少必要数据表: {', '.join(sorted(missing))}"
    except sqlite3.Error as e:
        return False, f"读取备份文件失败: {e}"
    finally:
        conn.close()
    return True, ""


def request_path(data_dir: Path) -> Path:
    return Path(data_dir) / RESTORE_REQUEST_NAME


def _copy_database(src: Path, dest: Path) -> None:
    """用 SQLite Online Backup API 复制数据库。

    直接复制主库文件会漏掉仍在 WAL 中、已提交但尚未 checkpoint 的数据；
    异常退出后做安全副本时必须包含这部分数据。源库以普通读写方式打开，
    SQLite 会按正常启动流程完成 WAL 恢复；复制不改动源库内容。
    """
    # sqlite3 的 backup() 在源库被其他连接排他锁定时会无限重试，无法设置超时；
    # 先用带 busy_timeout 的只读探测快速失败，避免应用启动被长期卡住。
    probe = sqlite3.connect(str(src), timeout=_COPY_LOCK_TIMEOUT_S)
    try:
        probe.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError as e:
        if "locked" in str(e).lower() or "busy" in str(e).lower():
            raise DatabaseBusyError(
                f"数据库正被其他进程占用，暂时无法读取: {e}"
            ) from e
        # 其他错误（如文件损坏）交由后续复制流程报告，避免误判为“被占用”。
    except sqlite3.DatabaseError:
        pass
    finally:
        probe.close()

    source = sqlite3.connect(str(src))
    try:
        target = sqlite3.connect(str(dest))
        try:
            source.backup(target)
            target.commit()
        finally:
            target.close()
    finally:
        source.close()


def _quarantine_database(db_path: Path, target: Path) -> None:
    """把损坏的数据库及其 WAL/SHM 移到隔离名，保留现场用于追溯。"""
    os.replace(db_path, target)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(db_path) + suffix)
        if not sidecar.exists():
            continue
        try:
            os.replace(sidecar, Path(str(target) + suffix))
        except OSError:
            logger.warning("隔离数据库附属文件失败: %s", sidecar, exc_info=True)


def _restore_quarantined(db_path: Path, target: Path) -> bool:
    """恢复失败时尝试把隔离的损坏库放回原位，避免误生成空数据库。"""
    if db_path.exists() or not target.exists():
        return False
    try:
        os.replace(target, db_path)
    except OSError:
        logger.warning("放回隔离数据库失败: %s", target, exc_info=True)
        return False
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(target) + suffix)
        if sidecar.exists():
            try:
                os.replace(sidecar, Path(str(db_path) + suffix))
            except OSError:
                logger.warning("放回数据库附属文件失败: %s", sidecar, exc_info=True)
    return True


def _settle_sidecar_snapshots(
    corrupt_copy: Path, snapshots: dict[str, Path]
) -> None:
    """把预先复制的 -wal/-shm 归入损坏库现场，避免被 SQLite 删除而丢失。"""
    for suffix, snapshot in list(snapshots.items()):
        target = Path(str(corrupt_copy) + suffix)
        if target.exists():
            # 隔离时已移动成功，快照只是副本。
            try:
                snapshot.unlink()
            except OSError:
                logger.warning("清理附属文件快照失败: %s", snapshot, exc_info=True)
            continue
        try:
            os.replace(snapshot, target)
        except OSError:
            logger.warning("保存附属文件快照失败: %s", snapshot, exc_info=True)


def _cleanup_sidecar_snapshots(snapshots: dict[str, Path]) -> None:
    for snapshot in snapshots.values():
        try:
            if snapshot.exists():
                snapshot.unlink()
        except OSError:
            logger.warning("清理附属文件快照失败: %s", snapshot, exc_info=True)


def prepare_restore(backup_path: Path, data_dir: Path) -> Path:
    """校验备份并登记恢复请求；真正的替换在下次启动时执行。"""
    backup_path = Path(backup_path)
    ok, message = verify_sqlite(backup_path)
    if not ok:
        raise ValueError(message)
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    target = request_path(data_dir)
    tmp = target.with_name(f"{target.name}.tmp")
    payload = {
        "backup_path": str(backup_path.absolute()),
        "requested_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
    }
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, target)
    logger.info("已登记数据库恢复请求: %s", backup_path)
    return target


def apply_pending_restore(data_dir: Path) -> Optional[RestoreResult]:
    """在打开数据库之前应用恢复请求；无请求时返回 None。"""
    data_dir = Path(data_dir)
    target = request_path(data_dir)
    if not target.is_file():
        return None

    db_path = data_dir / "app.db"
    restore_tmp = data_dir / "app.db.restore.tmp"
    safety_copy: Optional[Path] = None
    corrupt_copy: Optional[Path] = None
    sidecar_snapshots: dict[str, Path] = {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        backup_path = Path(payload["backup_path"])
        ok, message = verify_sqlite(backup_path)
        if not ok:
            raise ValueError(message)

        backups_dir = data_dir / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        if db_path.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            # SQLite 打开损坏的主库时会自行删除 -wal/-shm；先复制一份用于留痕，
            # 否则“保留现场”会丢失这两类文件。
            for suffix in ("-wal", "-shm"):
                live = Path(str(db_path) + suffix)
                if not live.exists():
                    continue
                snapshot = backups_dir / f"pre-restore-{stamp}{suffix}"
                try:
                    shutil.copy2(live, snapshot)
                    sidecar_snapshots[suffix] = snapshot
                except OSError:
                    logger.warning("备份数据库附属文件失败: %s", live, exc_info=True)
            candidate = backups_dir / f"pre-restore-{stamp}.db"
            safety_reason = ""
            try:
                _copy_database(db_path, candidate)
                ok_safety, message_safety = verify_sqlite(candidate)
                if not ok_safety:
                    safety_reason = message_safety
            except DatabaseBusyError:
                # 数据库被占用时不能替换，也不能误判为损坏库；直接走失败路径。
                try:
                    if candidate.exists():
                        candidate.unlink()
                except OSError:
                    logger.warning("清理未完成的安全副本失败: %s", candidate, exc_info=True)
                raise
            except Exception as e:  # noqa: BLE001 - 当前库损坏时无法生成安全副本
                safety_reason = str(e)
            if safety_reason:
                # 当前数据库已损坏：保留现场（重命名而非删除），继续用备份恢复。
                corrupt_copy = data_dir / f"app.db.corrupt-{stamp}"
                _quarantine_database(db_path, corrupt_copy)
                _settle_sidecar_snapshots(corrupt_copy, sidecar_snapshots)
                try:
                    if candidate.exists():
                        candidate.unlink()
                except OSError:
                    logger.warning("清理无效安全副本失败: %s", candidate, exc_info=True)
                logger.warning(
                    "当前数据库已损坏（%s），已隔离为 %s，继续从备份恢复",
                    safety_reason,
                    corrupt_copy,
                )
            else:
                safety_copy = candidate
                _cleanup_sidecar_snapshots(sidecar_snapshots)

        # 上次恢复可能留下半成品临时文件；先清理，避免在损坏文件上继续写入。
        if restore_tmp.exists():
            try:
                restore_tmp.unlink()
            except OSError as e:
                raise RuntimeError(f"无法清理上次恢复的临时文件: {e}") from e
        _copy_database(backup_path, restore_tmp)
        ok_copy, message_copy = verify_sqlite(restore_tmp)
        if not ok_copy:
            raise RuntimeError(f"复制后的数据库校验失败: {message_copy}")
        os.replace(restore_tmp, db_path)

        # 旧数据库的 WAL/SHM 与恢复后的主库不匹配，必须删除。
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(db_path) + suffix)
            if not sidecar.exists():
                continue
            try:
                sidecar.unlink()
            except OSError:
                logger.warning("清理旧数据库附属文件失败: %s", sidecar, exc_info=True)

        try:
            target.unlink()
        except OSError:
            logger.warning("删除恢复请求文件失败: %s", target, exc_info=True)
        if corrupt_copy is not None:
            logger.warning(
                "已从备份恢复数据库: %s（原数据库已损坏，现场保留: %s）",
                backup_path,
                corrupt_copy,
            )
            return RestoreResult(
                True,
                f"已从备份恢复数据库（原数据库已损坏，现场保留为 {corrupt_copy.name}）",
                safety_copy,
                corrupt_copy,
            )
        logger.warning(
            "已从备份恢复数据库: %s（当前数据库安全副本: %s）", backup_path, safety_copy
        )
        return RestoreResult(True, "已从备份恢复数据库", safety_copy)
    except Exception as e:  # noqa: BLE001 - 恢复失败必须保留现场并继续启动
        logger.exception("应用数据库恢复请求失败")
        failed = target.with_name(f"{target.stem}.failed{target.suffix}")
        try:
            os.replace(target, failed)
        except OSError:
            logger.warning("无法重命名失败的恢复请求文件", exc_info=True)
        try:
            if restore_tmp.exists():
                restore_tmp.unlink()
        except OSError:
            logger.warning("清理恢复临时文件失败: %s", restore_tmp, exc_info=True)
        if corrupt_copy is not None and _restore_quarantined(db_path, corrupt_copy):
            corrupt_copy = None
        _cleanup_sidecar_snapshots(sidecar_snapshots)
        return RestoreResult(
            False, f"恢复失败，已保留当前数据库: {e}", safety_copy, corrupt_copy
        )


MIGRATION_PACKAGE_FORMAT = "dlr-migration-package"
MIGRATION_MANIFEST_NAME = "manifest.json"


def _database_summary(db_copy: Path) -> dict:
    """读取迁移包内数据库的计数摘要；失败时返回空字典。"""
    summary: dict = {}
    try:
        conn = sqlite3.connect(f"{db_copy.absolute().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return summary
    try:
        for key, sql in (
            ("schema_version", "SELECT MAX(version) FROM schema_version"),
            ("rooms", "SELECT COUNT(*) FROM rooms"),
            ("recordings", "SELECT COUNT(*) FROM recordings"),
        ):
            try:
                row = conn.execute(sql).fetchone()
                summary[key] = int(row[0]) if row and row[0] is not None else 0
            except sqlite3.Error:
                summary[key] = None
    finally:
        conn.close()
    return summary


def export_migration_package(
    database,
    data_dir: Path,
    dest: Path,
    *,
    app_version: str = "",
) -> Path:
    """导出可迁移的用户数据包（数据库一致性副本 + 缩略图 + 清单）。

    - 只包含数据库、缩略图与清单，不包含录制视频、日志、Cookie/令牌。
    - 数据库使用 Online Backup API 生成，校验通过后才写入压缩包。
    - 输出先写 ``.part`` 再原子替换，失败不会留下半成品。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    data_dir = Path(data_dir)
    part = dest.with_name(dest.name + ".part")
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with tempfile.TemporaryDirectory(
            prefix="dlr-migration-", dir=str(dest.parent)
        ) as tmp:
            work = Path(tmp)
            db_copy = work / "app.db"
            database.backup_to(db_copy)
            ok, message = verify_sqlite(db_copy)
            if not ok:
                raise RuntimeError(f"迁移包数据库校验失败: {message}")

            thumbnails_dir = data_dir / "thumbnails"
            thumbnail_entries: list[tuple[Path, str, int]] = []
            if thumbnails_dir.is_dir():
                for path in sorted(thumbnails_dir.rglob("*")):
                    try:
                        if not path.is_file():
                            continue
                        size = path.stat().st_size
                    except OSError:
                        continue
                    arcname = "thumbnails/" + path.relative_to(
                        thumbnails_dir
                    ).as_posix()
                    thumbnail_entries.append((path, arcname, size))

            summary = _database_summary(db_copy)
            manifest = {
                "format": MIGRATION_PACKAGE_FORMAT,
                "format_version": 1,
                "app_version": app_version,
                "created_at": created_at,
                "database": {"file": "app.db", **summary},
                "thumbnails": {
                    "count": len(thumbnail_entries),
                    "bytes": sum(size for _, _, size in thumbnail_entries),
                },
                "includes": ["数据库（主播、录制记录、设置、标签等）", "缩略图"],
                "excludes": ["录制视频", "日志", "Cookie/登录凭据"],
                "restore_hint": (
                    "在目标电脑安装并首次退出后，将包内 app.db 与 thumbnails "
                    "复制到数据目录，或解压后用“恢复备份”选择 app.db 并重启程序。"
                ),
            }
            with zipfile.ZipFile(
                part, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                archive.write(db_copy, "app.db")
                for path, arcname, _size in thumbnail_entries:
                    try:
                        archive.write(path, arcname)
                    except OSError:
                        # 缩略图可能正被重新生成；跳过个别失败不影响整体迁移包。
                        logger.warning("迁移包跳过缩略图: %s", path, exc_info=True)
                archive.writestr(
                    MIGRATION_MANIFEST_NAME,
                    json.dumps(manifest, ensure_ascii=False, indent=2),
                )
            with zipfile.ZipFile(part) as archive:
                if archive.testzip() is not None:
                    raise RuntimeError("迁移包压缩校验失败")
                if "app.db" not in archive.namelist():
                    raise RuntimeError("迁移包缺少数据库文件")
        os.replace(part, dest)
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            logger.warning("清理迁移包临时文件失败: %s", part, exc_info=True)
        raise
    logger.info("已导出迁移包: %s", dest)
    return dest
