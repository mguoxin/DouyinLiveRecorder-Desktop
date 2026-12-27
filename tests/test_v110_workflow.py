"""v1.1.0 核心业务流程回归测试。

覆盖：添加主播自动监控、暂停/恢复与重启恢复、下播二次确认、
重复事件幂等、手动录制不受自动开关影响、自动无损封装全链路、
源文件安全、归档删除闸、数据库与配置迁移兼容、多主播独立运行。

说明：监控解析使用 Mock 解析器（自动化模拟），媒体生成/封装使用项目内置
真实 FFmpeg；不连接真实抖音直播流（该部分在审计报告中标记为 NOT TESTED）。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from dlrecorder.application.app import Application
from dlrecorder.application.settings_service import SettingsService
from dlrecorder.douyin.parser import MockParser, ParseDetail
from dlrecorder.domain.states import ParseResult
from dlrecorder.infrastructure.config import AppConfig
from dlrecorder.infrastructure.db import Database
from dlrecorder.infrastructure.ffmpeg import find_local_ffmpeg
from dlrecorder.infrastructure.media_probe import MediaProber

RECORD_STUB = r"""
import sys
path, mode = sys.argv[1], sys.argv[2]
with open(path, "wb") as f:
    f.write(b"x" * 4096)
    f.flush()
if mode == "stdin":
    sys.stdin.readline()
"""

COPY_STUB = r"""
import sys
src, out, mode = sys.argv[1], sys.argv[2], sys.argv[3]
with open(src, "rb") as sf, open(out, "wb") as df:
    df.write(sf.read())
    df.flush()
if mode == "stdin":
    sys.stdin.readline()
"""


def _wait_for(predicate, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    assert predicate()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidate(web_rid: str, name: str):
    return SimpleNamespace(
        is_monitorable=True,
        web_rid=web_rid,
        sec_uid="",
        nickname=name,
        live_state_text="模拟主播",
        room_id=None,
    )


def _stub_builder(tmp_path: Path):
    stub = tmp_path / "record_stub.py"
    stub.write_text(RECORD_STUB, encoding="utf-8")

    def builder(ffmpeg_path, stream_url, output_path):
        return [sys.executable, str(stub), str(output_path), "stdin"]

    return builder


def _prefs(db: Database, room_id: int) -> dict:
    pref = db.get_room_preference(room_id)
    assert pref is not None
    return pref


@pytest.fixture(scope="module")
def ffmpeg_path() -> str:
    path = find_local_ffmpeg()
    if path == "ffmpeg":
        pytest.skip("未安装项目内置 FFmpeg")
    return path


@pytest.fixture(scope="module")
def sample_ts(tmp_path_factory, ffmpeg_path: str) -> Path:
    path = tmp_path_factory.mktemp("v110_media") / "sample.ts"
    completed = subprocess.run(
        [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x240:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000",
            "-t",
            "2",
            "-c:v",
            "libopenh264",
            "-c:a",
            "aac",
            "-f",
            "mpegts",
            str(path),
        ],
        capture_output=True,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    assert path.stat().st_size > 0
    return path


def test_add_room_ui_entry_auto_monitors_and_restart_resumes(tmp_path, qt_app):
    """UI 添加主播入口：保存→入队→自动监控，重启后自动恢复监控。"""
    application = Application(base_dir=tmp_path)
    try:
        application.parser.set_response("auto-add-1", ParseResult.SUCCESS, 4)
        application.main_window._apply_entry_candidate(
            _candidate("auto-add-1", "自动监控主播"), "自动监控主播"
        )
        room_id = application.service.get_rooms()[0].id
        _wait_for(lambda: application.service.is_monitoring(room_id))
        pref = _prefs(application.db, room_id)
        assert pref["auto_monitor"] == 1
        assert pref["auto_record"] == 1
        assert pref["monitor_paused"] == 0
        # 主播列表两项独立开关列均展示为“是”
        table = application.main_window.room_list
        row = table._room_rows[room_id]
        assert table.item(row, 7).text() == "是"
        assert table.item(row, 8).text() == "是"
        sessions = application.db._get_conn().execute(
            "SELECT status FROM monitor_sessions WHERE room_id=?", (room_id,)
        ).fetchall()
        assert any(s["status"] == "running" for s in sessions)
    finally:
        application.shutdown()

    restarted = Application(base_dir=tmp_path)
    try:
        room_id = restarted.service.get_rooms()[0].id
        restarted.parser.set_response("auto-add-1", ParseResult.SUCCESS, 4)
        restarted.service.set_monitor_interval(0.1)
        _wait_for(lambda: restarted.service.is_monitoring(room_id))
        _wait_for(
            lambda: restarted.service.get_room(room_id).state.last_confirmed_room_state
            == "OFFLINE_CONFIRMED"
        )
        # 重启恢复监控后，UI 列表必须同步显示真实监控状态与自动监控开关。
        table2 = restarted.main_window.room_list
        row2 = table2._room_rows[room_id]
        _wait_for(lambda: table2.item(row2, 5).text() == "是")
        assert table2.item(row2, 7).text() == "是"
    finally:
        restarted.shutdown()


def test_pause_resume_monitoring_persistence(tmp_path, qt_app):
    """暂停监控持久化，重启不自动恢复；手动恢复后重启再次自动恢复。"""
    first = Application(base_dir=tmp_path)
    try:
        first.parser.set_response("pause-1", ParseResult.SUCCESS, 4)
        first.main_window._apply_entry_candidate(_candidate("pause-1", "暂停测试"), "暂停测试")
        room_id = first.service.get_rooms()[0].id
        _wait_for(lambda: first.service.is_monitoring(room_id))
        first.main_window.room_list.selectRow(
            first.main_window.room_list._room_rows[room_id]
        )
        first.main_window._on_stop_monitor()
        _wait_for(lambda: not first.service.is_monitoring(room_id))
        pref = _prefs(first.db, room_id)
        assert pref["auto_monitor"] == 1
        assert pref["monitor_paused"] == 1
    finally:
        first.shutdown()

    second = Application(base_dir=tmp_path)
    try:
        room_id = second.service.get_rooms()[0].id
        # 暂停状态必须被尊重：启动后不应自动监控。
        for _ in range(15):
            QApplication.processEvents()
            time.sleep(0.02)
        assert second.service.is_monitoring(room_id) is False
        second.parser.set_response("pause-1", ParseResult.SUCCESS, 4)
        second.main_window.room_list.selectRow(
            second.main_window.room_list._room_rows[room_id]
        )
        second.main_window._on_start_monitor()
        _wait_for(lambda: second.service.is_monitoring(room_id))
        assert _prefs(second.db, room_id)["monitor_paused"] == 0
    finally:
        second.shutdown()


def test_network_error_and_single_offline_do_not_stop_recording(tmp_path, qt_app):
    """接口异常不计入下播；单次下播确认不停止；连续确认下播后自动停止。"""
    application = Application(
        base_dir=tmp_path,
        recording_options={
            "command_builder": _stub_builder(tmp_path),
            "poll_interval_s": 0.04,
            "stall_timeout_s": 0,
            "stop_grace_s": 2.0,
        },
    )
    started: list[dict] = []
    finished: list[dict] = []
    application.recording.recording_started.connect(
        lambda rid, snap: started.append(snap)
    )
    application.recording.recording_finished.connect(
        lambda rid, snap: finished.append(snap)
    )
    calls = {"mode": "live"}

    def scripted(web_rid: str):
        mode = calls["mode"]
        if mode == "live":
            return ParseDetail(
                ParseResult.SUCCESS, 2, "https://example.invalid/live.flv"
            )
        if mode == "network_error":
            return ParseDetail(ParseResult.NETWORK_ERROR)
        if mode == "offline_once":
            calls["mode"] = "live"
            return ParseDetail(ParseResult.SUCCESS, 4)
        return ParseDetail(ParseResult.SUCCESS, 4)

    application.parser.fetch_and_parse_detail = scripted
    try:
        application.service.set_monitor_interval(0.12)
        application.main_window._apply_entry_candidate(
            _candidate("offline-1", "下播测试"), "下播测试"
        )
        room_id = application.service.get_rooms()[0].id
        _wait_for(lambda: bool(started))
        assert application.recording.is_recording(room_id)

        # 接口/网络异常：不得判定下播，录制保持进行。
        calls["mode"] = "network_error"
        for _ in range(4):
            QApplication.processEvents()
            time.sleep(0.12)
        assert application.recording.is_recording(room_id)
        assert started.__len__() == 1

        # 单次离线后立刻恢复直播：不得停止录制，也不得重复开启录制。
        calls["mode"] = "offline_once"
        for _ in range(5):
            QApplication.processEvents()
            time.sleep(0.12)
        assert application.recording.is_recording(room_id)
        assert len(started) == 1

        # 持续确认下播：连续两次后自动停止录制。
        calls["mode"] = "offline"
        _wait_for(
            lambda: bool(finished) and not application.recording.is_recording(room_id),
            timeout=8.0,
        )
        _wait_for(lambda: application.service.get_room(room_id).state.last_confirmed_room_state == "OFFLINE_CONFIRMED")
        assert started[0]["recording_id"] is not None
        assert any(record["status"] == "completed" for record in finished)
        record = application.db.get_recording(started[0]["recording_id"])
        assert record["status"] == "completed"
        assert Path(record["file_path"]).is_file()
    finally:
        application.shutdown()


def test_duplicate_live_events_are_idempotent(tmp_path, qt_app):
    """重复开播事件与重复监控回调不得创建多个录制任务。"""
    application = Application(
        base_dir=tmp_path,
        recording_options={
            "command_builder": _stub_builder(tmp_path),
            "poll_interval_s": 0.04,
            "stall_timeout_s": 0,
            "stop_grace_s": 2.0,
        },
    )
    started: list[dict] = []
    application.recording.recording_started.connect(
        lambda rid, snap: started.append(snap)
    )
    application.parser.set_response(
        "dup-1",
        ParseResult.SUCCESS,
        2,
        stream_url="https://example.invalid/live.flv",
    )
    try:
        application.service.set_monitor_interval(0.1)
        application.main_window._apply_entry_candidate(
            _candidate("dup-1", "幂等测试"), "幂等测试"
        )
        room_id = application.service.get_rooms()[0].id
        _wait_for(lambda: bool(started))
        snapshot = {
            "last_confirmed_room_state": "LIVE",
            "last_stream_url": "https://example.invalid/live.flv",
        }
        for _ in range(8):
            application._on_room_state_updated(room_id, snapshot)
        # 重复启动监控也不得产生第二个监控任务或第二个录制。
        application.service.start_monitor(room_id)
        for _ in range(10):
            QApplication.processEvents()
            time.sleep(0.05)
        assert len(started) == 1
        rows = application.db._get_conn().execute(
            "SELECT * FROM recordings WHERE room_id=?", (room_id,)
        ).fetchall()
        assert len(rows) == 1
        assert application.recording.is_recording(room_id)
    finally:
        application.shutdown()


def test_auto_record_off_still_allows_manual_recording(tmp_path, qt_app):
    """自动录制关闭时不自动启动，但用户手动录制正常工作。"""
    seed = Database(tmp_path / "data" / "app.db")
    seed.set_setting("recording.auto_start", "0")
    seed.close()
    application = Application(
        base_dir=tmp_path,
        recording_options={
            "command_builder": _stub_builder(tmp_path),
            "poll_interval_s": 0.04,
            "stall_timeout_s": 0,
            "stop_grace_s": 2.0,
        },
    )
    started: list[dict] = []
    finished: list[dict] = []
    application.recording.recording_started.connect(
        lambda rid, snap: started.append(snap)
    )
    application.recording.recording_finished.connect(
        lambda rid, snap: finished.append(snap)
    )
    application.parser.set_response(
        "manual-1",
        ParseResult.SUCCESS,
        2,
        stream_url="https://example.invalid/live.flv",
    )
    try:
        application.service.set_monitor_interval(0.12)
        application.main_window._apply_entry_candidate(
            _candidate("manual-1", "手动测试"), "手动测试"
        )
        room_id = application.service.get_rooms()[0].id
        _wait_for(
            lambda: application.service.get_room(room_id).state.last_confirmed_room_state
            == "LIVE"
        )
        for _ in range(6):
            QApplication.processEvents()
            time.sleep(0.08)
        assert started == []
        assert application._auto_record is False

        table = application.main_window.room_list
        table.selectRow(table._room_rows[room_id])
        application.main_window._on_toggle_record()
        _wait_for(lambda: bool(started))
        assert application.recording.is_recording(room_id)
        assert started[0]["recording_id"] is not None
        _wait_for(lambda: table.recording_source(room_id) == "manual")
        assert table.recording_source(room_id) == "manual"

        application.parser.set_response("manual-1", ParseResult.SUCCESS, 4)
        _wait_for(lambda: bool(finished), timeout=8.0)
        assert any(record["status"] == "completed" for record in finished)
        _wait_for(lambda: not table.recording_source(room_id))
        assert not table.recording_source(room_id)
    finally:
        application.shutdown()


def test_full_workflow_auto_postprocess_preserves_source(
    tmp_path, qt_app, ffmpeg_path, sample_ts
):
    """添加→监控→直播→自动录制→下播自动停止→保存源→自动封装→校验→历史。"""
    stub = tmp_path / "copy_stub.py"
    stub.write_text(COPY_STUB, encoding="utf-8")

    def builder(ffmpeg_path_arg, stream_url, output_path):
        return [
            sys.executable,
            str(stub),
            str(sample_ts),
            str(output_path),
            "stdin",
        ]

    application = Application(
        base_dir=tmp_path,
        recording_options={
            "command_builder": builder,
            "poll_interval_s": 0.04,
            "stall_timeout_s": 0,
            "stop_grace_s": 2.0,
        },
    )
    started: list[dict] = []
    application.recording.recording_started.connect(
        lambda rid, snap: started.append(snap)
    )
    application.parser.set_response(
        "chain-1",
        ParseResult.SUCCESS,
        2,
        stream_url="https://example.invalid/live.flv",
    )
    assert application._current_settings.postprocess_enabled is True
    assert application._current_settings.keep_source is True
    try:
        application.service.set_monitor_interval(0.12)
        application.main_window._apply_entry_candidate(
            _candidate("chain-1", "全链路主播"), "全链路主播"
        )
        room_id = application.service.get_rooms()[0].id
        _wait_for(lambda: bool(started))
        recording_id = int(started[0]["recording_id"])
        source_path = Path(started[0]["file_path"])
        table = application.main_window.room_list
        _wait_for(lambda: table.recording_source(room_id) == "auto")
        assert table.recording_source(room_id) == "auto"
        _wait_for(lambda: source_path.is_file())
        source_hash_before = _sha256(source_path)

        application.parser.set_response("chain-1", ParseResult.SUCCESS, 4)
        _wait_for(
            lambda: application.db.get_recording(recording_id) is not None
            and application.db.get_recording(recording_id)["status"] == "completed",
            timeout=10.0,
        )
        # 录制完成后默认自动进入后处理（无需用户点击）。
        _wait_for(
            lambda: (
                (job := application.postprocess.latest_job(recording_id)) is not None
                and job["status"] in ("completed", "failed")
            ),
            timeout=40.0,
        )
        job = application.postprocess.latest_job(recording_id)
        assert job["status"] == "completed", job.get("error")
        output_path = Path(job["output_path"])
        assert output_path.is_file()
        assert output_path != source_path
        assert output_path.suffix == ".mp4"
        # 原始文件完整保留且 SHA-256 未变化。
        assert source_path.is_file()
        assert _sha256(source_path) == source_hash_before
        assert application.db.get_recording(recording_id)["status"] == "completed"
        attached = application.db.attach_postprocess_to_recordings(
            [application.db.get_recording(recording_id)]
        )[0]
        assert attached["postprocess_status"] == "completed"
        assert Path(attached["postprocess_output_path"]) == output_path
        meta = MediaProber(ffmpeg_path=ffmpeg_path).probe(output_path)
        assert meta.video_codec == "h264"
        assert meta.audio_codec == "aac"
        assert "-c copy" in (job["command"] or "")
    finally:
        application.shutdown()


def test_postprocess_explicit_off_does_not_enqueue(tmp_path, qt_app, monkeypatch):
    """已有用户显式关闭自动封装：升级后保持关闭，后台不自动入队。"""
    seed = Database(tmp_path / "data" / "app.db")
    seed.set_setting("recording.postprocess_enabled", "0")
    seed.add_room("off-pp", "关闭封装")
    seed.close()
    application = Application(base_dir=tmp_path)
    enqueued: list[tuple] = []
    try:
        settings = SettingsService(application.db, AppConfig.from_base_dir(tmp_path)).load()
        assert settings.postprocess_enabled is False
        assert application._current_settings.postprocess_enabled is False
        monkeypatch.setattr(
            application.postprocess,
            "enqueue",
            lambda *args, **kwargs: enqueued.append((args, kwargs)),
        )
        monkeypatch.setattr(application.media, "enqueue", lambda *args, **kwargs: None)
        application._on_recording_finished(
            1,
            {
                "scope": "segment",
                "recording_id": 99,
                "room_id": 1,
                "status": "completed",
                "will_retry": False,
                "file_path": "x.ts",
                "file_size": 10,
                "error": "",
            },
        )
        assert enqueued == []
    finally:
        application.shutdown()


def test_database_migration_preserves_rooms_history_and_preferences(tmp_path):
    """旧库缺少 room_preferences 时无损回填；已有偏好和历史不得丢失。"""
    db = Database(tmp_path / "data" / "app.db")
    try:
        enabled_id = db.add_room("legacy-on", "旧启用")
        disabled_id = db.add_room("legacy-off", "旧停用")
        db.set_room_enabled(disabled_id, False)
        rec_id = db.start_recording(enabled_id, "C:/recordings/old.ts")
        db.finish_recording(rec_id, "completed", 1234)
        db._get_conn().execute("DROP TABLE room_preferences")
        db._get_conn().commit()
    finally:
        db.close()

    migrated = Database(tmp_path / "data" / "app.db")
    try:
        rooms = {room.web_rid: room for room in migrated.list_rooms()}
        assert set(rooms) == {"legacy-on", "legacy-off"}
        assert rooms["legacy-on"].auto_monitor is True
        assert rooms["legacy-off"].auto_monitor is False
        assert migrated.get_recording(rec_id)["status"] == "completed"
        assert migrated.get_recording(rec_id)["file_size"] == 1234
        # 用户后续显式偏好必须保留，不被再次回填覆盖。
        migrated.set_room_preference(enabled_id, auto_record=False)
    finally:
        migrated.close()

    reopened = Database(tmp_path / "data" / "app.db")
    try:
        pref = reopened.get_room_preference(enabled_id)
        assert pref is not None
        assert pref["auto_monitor"] == 1
        assert pref["auto_record"] == 0
        assert reopened.get_recording(rec_id)["status"] == "completed"
    finally:
        reopened.close()


def test_multiple_rooms_record_independently(tmp_path, qt_app):
    """多主播独立监控与录制；单个主播下播停止不影响其他主播。"""
    application = Application(
        base_dir=tmp_path,
        recording_options={
            "command_builder": _stub_builder(tmp_path),
            "poll_interval_s": 0.04,
            "stall_timeout_s": 0,
            "stop_grace_s": 2.0,
        },
    )
    started: list[dict] = []
    finished: list[dict] = []
    application.recording.recording_started.connect(
        lambda rid, snap: started.append(snap)
    )
    application.recording.recording_finished.connect(
        lambda rid, snap: finished.append(snap)
    )
    try:
        application.service.set_monitor_interval(0.12)
        for index in (1, 2, 3):
            rid = f"multi-{index}"
            application.parser.set_response(
                rid,
                ParseResult.SUCCESS,
                2,
                stream_url="https://example.invalid/live.flv",
            )
            application.main_window._apply_entry_candidate(
                _candidate(rid, f"并发主播{index}"), f"并发主播{index}"
            )
        _wait_for(lambda: len(started) == 3, timeout=10.0)
        paths = {Path(item["file_path"]) for item in started}
        assert len(paths) == 3
        rooms = application.service.get_rooms()
        assert len(rooms) == 3
        for room in rooms:
            assert application.recording.is_recording(room.id)

        # 仅让 multi-2 下播：其录制停止，其余两位继续。
        offline_room = next(r for r in rooms if r.web_rid == "multi-2")
        application.parser.set_response("multi-2", ParseResult.SUCCESS, 4)
        # recording_finished 由录制线程发射、经 Qt 队列投递到主线程；
        # 必须等“活动状态释放 + 完成信号已投递”两者都成立后再断言，
        # 否则会在信号尚未入队处理时误报失败（测试同步竞态，非产品行为）。
        _wait_for(
            lambda: (
                not application.recording.is_recording(offline_room.id)
                and any(
                    item["room_id"] == offline_room.id
                    and item.get("scope") == "segment"
                    for item in finished
                )
            ),
            timeout=8.0,
        )
        offline_segments = [
            item
            for item in finished
            if item["room_id"] == offline_room.id
            and item.get("scope") == "segment"
        ]
        assert len(offline_segments) == 1, "单个下播事件只能产生一次分段完成记录"
        assert offline_segments[0]["status"] == "completed"
        assert offline_segments[0]["recording_id"] is not None
        assert Path(offline_segments[0]["file_path"]).is_file()
        assert offline_segments[0]["file_size"] and offline_segments[0]["file_size"] > 0
        for room in rooms:
            if room.id != offline_room.id:
                assert application.recording.is_recording(room.id)
    finally:
        application.shutdown()


def test_archive_delete_guard_protects_source(tmp_path, qt_app):
    """默认保留原始文件；关闭保留但后处理进行中时归档也不得删源。"""
    seed = Database(tmp_path / "data" / "app.db")
    room_id = seed.add_room("arch-1", "归档测试")
    rec_id = seed.start_recording(room_id, "C:/recordings/arch.ts")
    seed.finish_recording(rec_id, "completed", 100)
    seed.close()
    application = Application(base_dir=tmp_path)
    try:
        assert application._archive_settings().delete_source is False
        assert application._archive_delete_allowed(rec_id) is False
        job_id = application.db.create_postprocess_job(
            rec_id, "C:/recordings/arch.ts"
        )
        assert job_id is not None
        # 模拟用户关闭 keep_source，但任务仍在处理中
        from dataclasses import replace

        application._current_settings = replace(
            application._current_settings, keep_source=False
        )
        assert application._archive_delete_allowed(rec_id) is False
        application.db.update_postprocess_job(job_id, status="completed")
        assert application._archive_delete_allowed(rec_id) is True
    finally:
        application.shutdown()
