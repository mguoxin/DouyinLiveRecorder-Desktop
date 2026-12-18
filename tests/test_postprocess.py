"""录制后处理（无损转封装）专项测试。

核心媒体用例使用项目内置 FFmpeg 与真实生成的音视频文件，不使用假媒体或假日志。
"""
from __future__ import annotations

import ctypes
import hashlib
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

import pytest

import dlrecorder.application.postprocess_service as pp_module
from dlrecorder.application.postprocess_service import (
    PostProcessService,
    select_container,
)
from dlrecorder.application.settings_service import SettingsService
from dlrecorder.infrastructure.config import AppConfig
from dlrecorder.infrastructure.db import Database
from dlrecorder.infrastructure.ffmpeg import find_local_ffmpeg
from dlrecorder.infrastructure.media_probe import (
    MediaMetadata,
    MediaProber,
    parse_ffmpeg_info,
)


def _ffmpeg_or_skip() -> str:
    path = find_local_ffmpeg()
    if path == "ffmpeg":
        pytest.skip("未安装项目内置 FFmpeg")
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _wait_until(predicate, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


@pytest.fixture(scope="module")
def ffmpeg_path() -> str:
    return _ffmpeg_or_skip()


@pytest.fixture(scope="module")
def sample_ts(tmp_path_factory, ffmpeg_path: str) -> Path:
    """真实 H.264 + AAC 的 MPEG-TS，与直播录制输出格式一致。"""
    path = tmp_path_factory.mktemp("pp_media") / "sample.ts"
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
            "4",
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


@pytest.fixture(scope="module")
def sample_incompatible_mkv(tmp_path_factory, ffmpeg_path: str) -> Path:
    """VP8 + Vorbis 的 MKV：编码不兼容 MP4，应自动选择 MKV 容器而非重编码。"""
    path = tmp_path_factory.mktemp("pp_media") / "incompatible.mkv"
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
            "testsrc=size=160x120:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440",
            "-t",
            "3",
            "-c:v",
            "libvpx",
            "-deadline",
            "realtime",
            "-cpu-used",
            "8",
            "-b:v",
            "150k",
            "-c:a",
            "libvorbis",
            "-f",
            "matroska",
            str(path),
        ],
        capture_output=True,
        timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    assert path.stat().st_size > 0
    return path


@pytest.fixture
def db(tmp_path) -> Database:
    database = Database(tmp_path / "data" / "app.db")
    yield database
    database.close()


def _make_recording(db: Database, source: Path, name: str = "测试主播") -> int:
    room_id = db.add_room(f"rid-{name}-{time.time_ns()}", name)
    rid = db.start_recording(room_id, str(source))
    assert db.finish_recording(rid, "completed", source.stat().st_size if source.exists() else 0)
    return rid


def _make_service(
    db: Database,
    tmp_path: Path,
    ffmpeg_path: str,
    **kwargs,
) -> PostProcessService:
    options = {
        "timeout_s": 60.0,
        "probe_timeout_s": 20.0,
        "shutdown_timeout_s": 8.0,
    }
    options.update(kwargs)
    return PostProcessService(
        db,
        ffmpeg_path=ffmpeg_path,
        diagnostics_dir=tmp_path / "logs",
        **options,
    )


def _copy_source(sample_ts: Path, target_dir: Path, name: str = "recording.ts") -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / name
    shutil.copyfile(sample_ts, target)
    return target


# ---------------------------------------------------------------------------
# 1. 正常录制文件成功转封装
# ---------------------------------------------------------------------------
def test_real_remux_ts_to_mp4_preserves_source_and_recording_status(
    db, tmp_path, ffmpeg_path, sample_ts
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        assert service.enqueue(rid, trigger="auto") is True
        assert service.wait_until_idle(60.0)
        job = service.latest_job(rid)
        assert job is not None
        assert job["status"] == "completed", job.get("error")
        assert job["container"] == "mp4"
        assert job["exit_code"] == 0
        output = Path(job["output_path"])
        assert output.is_file() and output.suffix == ".mp4"
        assert output.stat().st_size > 0
        assert job["output_size"] == output.stat().st_size
        assert job["video_codec"] == "h264"
        assert job["audio_codec"] == "aac"
        assert job["log_path"] and Path(job["log_path"]).is_file()
        log_text = Path(job["log_path"]).read_text(encoding="utf-8", errors="replace")
        assert "-c copy" in log_text
        assert str(source) in log_text
        assert "-c:v" not in job["command"] and "-c:a" not in job["command"]
        assert job["command"].count("-c copy") == 1
        assert list(source.parent.glob("*.part-*")) == []

        output_meta = MediaProber(ffmpeg_path=ffmpeg_path).probe(output)
        assert output_meta.video_codec == "h264"
        assert output_meta.audio_codec == "aac"
        assert output_meta.duration_s and output_meta.duration_s > 3.0

        # 原始文件始终保留且内容未变
        assert source.is_file()
        assert _sha256(source) == original_hash
        # 录制状态保持 completed，后处理不覆盖录制状态
        recording = db.get_recording(rid)
        assert recording["status"] == "completed"
        # 历史记录附带最新后处理状态
        rows = db.attach_postprocess_to_recordings(db.list_recordings(limit=10))
        assert rows[0]["postprocess_status"] == "completed"
        assert rows[0]["postprocess_output_path"] == str(output)
        overview = db.list_latest_postprocess_jobs(limit=10)
        assert overview[0]["status"] == "completed"
        assert overview[0]["recording_status"] == "completed"
        assert overview[0]["display_name_snapshot"]
    finally:
        service.shutdown()
        service.shutdown()


# ---------------------------------------------------------------------------
# 2. FFmpeg 不存在或启动失败
# ---------------------------------------------------------------------------
def test_missing_ffmpeg_fails_without_touching_source(
    db, tmp_path, sample_ts
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    missing = tmp_path / "not-a-real-ffmpeg.exe"
    service = _make_service(db, tmp_path, str(missing))
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(25.0)
        job = service.latest_job(rid)
        assert job["status"] == "failed"
        assert "FFmpeg 可执行文件不存在" in (job["error"] or "")
        assert source.is_file() and _sha256(source) == original_hash
        assert db.get_recording(rid)["status"] == "completed"
        assert job["exit_code"] is None
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 3. 输入文件不存在
# ---------------------------------------------------------------------------
def test_missing_input_file_fails_with_clear_error(db, tmp_path, ffmpeg_path):
    missing = tmp_path / "recordings" / "gone.ts"
    rid = _make_recording(db, missing)
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(25.0)
        job = service.latest_job(rid)
        assert job["status"] == "failed"
        assert "原始录制文件不存在" in (job["error"] or "")
        assert db.get_recording(rid)["status"] == "completed"
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 4. 输入文件被占用
# ---------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="独占文件锁用例仅适用于 Windows")
def test_locked_input_file_fails_and_preserves_source(
    db, tmp_path, ffmpeg_path, sample_ts
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    invalid = wintypes.HANDLE(-1).value
    handle = kernel32.CreateFileW(
        str(source),
        0x80000000,  # GENERIC_READ
        0,  # 不共享：模拟被其他进程独占占用
        None,
        3,  # OPEN_EXISTING
        0x80,  # FILE_ATTRIBUTE_NORMAL
        None,
    )
    assert handle not in (0, invalid), "无法创建独占文件锁"
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(25.0)
        job = service.latest_job(rid)
        assert job["status"] == "failed"
        assert (job["error"] or "").strip()
        assert "无法读取输入媒体" in (job["error"] or "")
        assert db.get_recording(rid)["status"] == "completed"
    finally:
        kernel32.CloseHandle(handle)
        service.shutdown()
    assert source.is_file() and _sha256(source) == original_hash


# ---------------------------------------------------------------------------
# 5. 输入文件不完整 / 损坏
# ---------------------------------------------------------------------------
def test_incomplete_or_corrupt_input_fails_cleanly(db, tmp_path, ffmpeg_path):
    source = tmp_path / "recordings" / "broken.ts"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"\x47\x40\x00\x10" * 64 + b"\x00\xff" * 128)
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(25.0)
        job = service.latest_job(rid)
        assert job["status"] == "failed"
        error = job["error"] or ""
        assert "无法读取输入媒体" in error or "未检测到可用" in error
        assert source.is_file() and _sha256(source) == original_hash
        assert db.get_recording(rid)["status"] == "completed"
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 6. 编码与目标容器不兼容时回退 MKV（不重编码）
# ---------------------------------------------------------------------------
def test_incompatible_codecs_fall_back_to_mkv_stream_copy(
    db, tmp_path, ffmpeg_path, sample_incompatible_mkv
):
    assert select_container(
        MediaMetadata(video_codec="vp8", audio_codec="vorbis")
    ) == ("mkv", "matroska", ".mkv")
    assert select_container(
        MediaMetadata(video_codec="h264", audio_codec="aac")
    ) == ("mp4", "mp4", ".mp4")

    # 故意使用错误扩展名 .ts，验证依据实际探测到的媒体流而非扩展名选择容器。
    source = tmp_path / "recordings" / "incompatible.ts"
    source.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(sample_incompatible_mkv, source)
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(db, tmp_path, ffmpeg_path, timeout_s=120.0)
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(120.0)
        job = service.latest_job(rid)
        assert job["status"] == "completed", job.get("error")
        assert job["container"] == "mkv"
        output = Path(job["output_path"])
        assert output.is_file()
        assert output != source
        assert output.suffix == ".mkv"
        assert job["video_codec"] == "vp8"
        assert job["audio_codec"] == "vorbis"
        assert "-c copy" in job["command"]
        meta = MediaProber(ffmpeg_path=ffmpeg_path).probe(output)
        assert meta.video_codec == "vp8"
        assert meta.audio_codec == "vorbis"
        assert source.is_file() and _sha256(source) == original_hash
        assert db.get_recording(rid)["status"] == "completed"
    finally:
        service.shutdown()


def test_already_target_container_is_skipped_without_duplicate(
    db, tmp_path, ffmpeg_path, sample_incompatible_mkv
):
    """源文件已是匹配目标容器且完整性通过：记录跳过结果，不制造重复文件。"""
    source = tmp_path / "recordings" / "already.mkv"
    source.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(sample_incompatible_mkv, source)
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(db, tmp_path, ffmpeg_path, timeout_s=120.0)
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(60.0)
        job = service.latest_job(rid)
        assert job["status"] == "completed", job.get("error")
        assert job["container"] == "mkv"
        assert Path(job["output_path"]) == source
        assert "跳过" in (job["command"] or "")
        assert list(source.parent.glob("already_*.mkv")) == []
        assert list(source.parent.glob("*.part-*")) == []
        assert source.is_file() and _sha256(source) == original_hash
        log_text = Path(job["log_path"]).read_text(encoding="utf-8", errors="replace")
        assert "跳过转封装" in log_text
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 7. FFmpeg 执行中异常退出
# ---------------------------------------------------------------------------
def test_insufficient_disk_space_fails_before_remux_preserving_source(
    db, tmp_path, ffmpeg_path, sample_ts
):
    """磁盘空间不足时提前失败并给出明确告警，保留源文件且不生成半成品。"""
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(
        db, tmp_path, ffmpeg_path, free_space_provider=lambda _path: 1.0
    )
    try:
        assert service.enqueue(rid, trigger="auto") is True
        assert service.wait_until_idle(30.0)
        job = service.latest_job(rid)
        assert job["status"] == "failed"
        assert "磁盘剩余空间不足" in (job["error"] or "")
        assert db.get_recording(rid)["status"] == "completed"
        assert source.is_file() and _sha256(source) == original_hash
        assert list(source.parent.glob("*.part-*")) == []
        assert list(source.parent.glob("*.mp4")) == []
        log_text = Path(job["log_path"]).read_text(encoding="utf-8", errors="replace")
        assert "磁盘剩余空间不足" in log_text
    finally:
        service.shutdown()


def test_ffmpeg_nonzero_exit_records_full_diagnostics(
    db, tmp_path, ffmpeg_path, sample_ts, monkeypatch
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)

    def failing_builder(ffmpeg, src, temporary, *, container_format):
        del ffmpeg, src, temporary, container_format
        return [
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('simulated ffmpeg crash\\n'); sys.exit(7)",
        ]

    monkeypatch.setattr(pp_module, "build_remux_command", failing_builder)
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(25.0)
        job = service.latest_job(rid)
        assert job["status"] == "failed"
        assert job["exit_code"] == 7
        assert "退出码 7" in (job["error"] or "")
        assert "simulated ffmpeg crash" in (job["error"] or "")
        assert "simulated ffmpeg crash" in (job["stderr"] or "")
        log_path = Path(job["log_path"])
        assert log_path.is_file()
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        assert "simulated ffmpeg crash" in log_text
        assert "转封装命令" in log_text
        assert source.is_file() and _sha256(source) == original_hash
        assert db.get_recording(rid)["status"] == "completed"
        rows = db.attach_postprocess_to_recordings(db.list_recordings(limit=5))
        assert rows[0]["status"] == "completed"
        assert rows[0]["postprocess_status"] == "failed"
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 8. 输出文件生成但完整性检查失败
# ---------------------------------------------------------------------------
def test_output_integrity_failure_keeps_source_and_artifact(
    db, tmp_path, ffmpeg_path, sample_ts, monkeypatch
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        monkeypatch.setattr(
            service,
            "_verify_integrity",
            lambda tool, path: (False, "模拟完整性校验失败"),
        )
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(30.0)
        job = service.latest_job(rid)
        assert job["status"] == "failed"
        assert "完整性验证失败" in (job["error"] or "")
        artifact = Path(job["artifact_path"])
        assert artifact.is_file() and artifact.stat().st_size > 0
        assert job["output_path"] is None
        assert not (source.parent / "recording.mp4").exists()
        assert job["output_size"] and job["output_size"] > 0
        assert source.is_file() and _sha256(source) == original_hash
        assert db.get_recording(rid)["status"] == "completed"
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 9. 已有同名输出文件：不覆盖，自动分配新文件名
# ---------------------------------------------------------------------------
def test_existing_output_name_is_not_overwritten(
    db, tmp_path, ffmpeg_path, sample_ts
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    existing = source.with_suffix(".mp4")
    existing.write_bytes(b"pre-existing-user-file")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(30.0)
        job = service.latest_job(rid)
        assert job["status"] == "completed", job.get("error")
        output = Path(job["output_path"])
        assert output != existing
        assert output.name.startswith("recording_")
        assert output.is_file() and output.stat().st_size > 0
        assert existing.read_bytes() == b"pre-existing-user-file"
        assert source.is_file() and _sha256(source) == original_hash
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 10/11. 失败后重新执行 + 成功后重复执行不重复处理
# ---------------------------------------------------------------------------
def test_retry_after_failure_and_skip_after_success(
    db, tmp_path, ffmpeg_path, sample_ts, monkeypatch
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)
    service = _make_service(db, tmp_path, ffmpeg_path)
    original_verify = service._verify_integrity
    try:
        monkeypatch.setattr(
            service,
            "_verify_integrity",
            lambda tool, path: (False, "首次模拟失败"),
        )
        assert service.enqueue(rid) is True
        assert service.wait_until_idle(30.0)
        first = service.latest_job(rid)
        assert first["status"] == "failed"
        assert first["attempt_no"] == 1
        artifact = Path(first["artifact_path"])
        assert artifact.is_file()
        artifact_hash = _sha256(artifact)

        # 恢复真实校验后重新封装：不重新录制，仅处理已完成文件
        monkeypatch.setattr(service, "_verify_integrity", original_verify)
        assert service.retry(rid) is True
        assert service.wait_until_idle(30.0)
        jobs = db.list_postprocess_jobs(recording_id=rid)
        assert len(jobs) == 2
        latest, older = jobs[0], jobs[1]
        assert latest["status"] == "completed", latest.get("error")
        assert latest["attempt_no"] == 2
        assert older["status"] == "failed"
        assert older["attempt_no"] == 1
        assert older["error"] and "首次模拟失败" in older["error"]
        assert artifact.is_file() and _sha256(artifact) == artifact_hash
        output = Path(latest["output_path"])
        assert output.is_file() and output.stat().st_size > 0
        assert source.is_file() and _sha256(source) == original_hash
        assert db.get_recording(rid)["status"] == "completed"

        output_hash = _sha256(output)
        output_mtime = output.stat().st_mtime_ns
        # 已成功封装的任务不应重复处理
        assert service.retry(rid) is False
        assert service.wait_until_idle(5.0)
        assert len(db.list_postprocess_jobs(recording_id=rid)) == 2
        assert _sha256(output) == output_hash
        assert output.stat().st_mtime_ns == output_mtime
        assert list(source.parent.glob("*.part-*")) == [artifact]
    finally:
        service.shutdown()


# ---------------------------------------------------------------------------
# 12/13. 封装期间异常退出 / 重启后恢复后处理状态
# ---------------------------------------------------------------------------
def test_processing_leftover_recovered_after_restart(
    db, tmp_path, ffmpeg_path, sample_ts
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    rid = _make_recording(db, source)
    job_id = db.create_postprocess_job(rid, str(source), trigger="auto")
    db.update_postprocess_job(
        job_id,
        "processing",
        container="mp4",
        command="ffmpeg -c copy ...",
        started_at="2026-12-17T00:00:00Z",
    )
    # 模拟应用在封装期间被强杀：数据库留下 processing 状态
    service = _make_service(db, tmp_path, ffmpeg_path)
    try:
        recovered = service.recover_pending()
        assert recovered == 1
        assert service.wait_until_idle(30.0)
        job = db.get_postprocess_job(job_id)
        assert job["status"] == "completed", job.get("error")
        assert Path(job["output_path"]).is_file()
        assert source.is_file()
        assert db.get_recording(rid)["status"] == "completed"
    finally:
        service.shutdown()


def test_shutdown_during_processing_resumes_on_restart(
    db, tmp_path, ffmpeg_path, sample_ts, monkeypatch
):
    source = _copy_source(sample_ts, tmp_path / "recordings")
    original_hash = _sha256(source)
    rid = _make_recording(db, source)

    def slow_builder(ffmpeg, src, temporary, *, container_format):
        del ffmpeg, src, temporary, container_format
        return [sys.executable, "-c", "import time; time.sleep(60)"]

    monkeypatch.setattr(pp_module, "build_remux_command", slow_builder)
    service = _make_service(db, tmp_path, ffmpeg_path, shutdown_timeout_s=8.0)
    assert service.enqueue(rid, trigger="auto") is True
    assert _wait_until(
        lambda: (service.latest_job(rid) or {}).get("status") == "processing",
        timeout=10.0,
    )
    assert service.shutdown() is True
    job = db.get_postprocess_job(service.latest_job(rid)["id"])
    assert job["status"] == "pending"
    assert "应用退出时后处理被中断" in (job["error"] or "")
    assert source.is_file() and _sha256(source) == original_hash

    # 重启：恢复 pending 任务并真实完成封装
    monkeypatch.undo()
    restarted = _make_service(db, tmp_path, ffmpeg_path)
    try:
        assert restarted.recover_pending() == 1
        assert restarted.wait_until_idle(30.0)
        final_job = db.get_postprocess_job(job["id"])
        assert final_job["status"] == "completed", final_job.get("error")
        assert Path(final_job["output_path"]).is_file()
        assert source.is_file() and _sha256(source) == original_hash
        rows = db.attach_postprocess_to_recordings(db.list_recordings(limit=5))
        assert rows[0]["status"] == "completed"
        assert rows[0]["postprocess_status"] == "completed"
    finally:
        restarted.shutdown()


# ---------------------------------------------------------------------------
# 14. 多个录制任务结束时并发后处理
# ---------------------------------------------------------------------------
def test_concurrent_finishes_are_processed_safely(
    db, tmp_path, ffmpeg_path, sample_ts
):
    recordings_dir = tmp_path / "recordings"
    sources: list[Path] = []
    rids: list[int] = []
    hashes: dict[Path, str] = {}
    for index in range(3):
        source = _copy_source(sample_ts, recordings_dir, f"room{index}.ts")
        sources.append(source)
        hashes[source] = _sha256(source)
        rids.append(_make_recording(db, source, f"主播{index}"))
    service = _make_service(db, tmp_path, ffmpeg_path, timeout_s=120.0)
    try:
        results: list[bool] = []
        lock = threading.Lock()

        def enqueue(rid: int) -> None:
            ok = service.enqueue(rid, trigger="auto")
            with lock:
                results.append(ok)

        threads = [
            threading.Thread(target=enqueue, args=(rid,)) for rid in rids
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        assert sorted(results) == [True, True, True]
        assert service.wait_until_idle(120.0)
        outputs: set[Path] = set()
        for rid in rids:
            job = service.latest_job(rid)
            assert job["status"] == "completed", job.get("error")
            output = Path(job["output_path"])
            assert output.is_file() and output.stat().st_size > 0
            outputs.add(output)
            assert db.get_recording(rid)["status"] == "completed"
        assert len(outputs) == 3
        for source in sources:
            assert source.is_file() and _sha256(source) == hashes[source]
    finally:
        service.shutdown()

    # 同时多次入队同一录制，只允许产生一个任务
    source = sources[0]
    dup_rid = _make_recording(db, source, "重复入队")
    service2 = _make_service(db, tmp_path, ffmpeg_path, timeout_s=120.0)
    try:
        outcomes: list[bool] = []
        threads = [
            threading.Thread(
                target=lambda r=dup_rid: outcomes.append(service2.enqueue(r))
            )
            for _ in range(5)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        assert sum(1 for value in outcomes if value) == 1
        assert service2.wait_until_idle(120.0)
        assert len(db.list_postprocess_jobs(recording_id=dup_rid)) == 1
        assert service2.latest_job(dup_rid)["status"] == "completed"
    finally:
        service2.shutdown()


# ---------------------------------------------------------------------------
# UI：历史 / 总览 / 任务页区分状态与操作按钮
# ---------------------------------------------------------------------------
def _record_rows(db: Database) -> list[dict]:
    return db.attach_postprocess_to_recordings(db.list_recordings(limit=20))


def test_history_page_distinguishes_postprocess_states(db, tmp_path, qt_app):
    from dlrecorder.presentation.pages import HistoryPage

    source = tmp_path / "recordings" / "a.ts"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"fake-for-ui-only")
    rid_failed = _make_recording(db, source, "失败主播")
    db._get_conn().execute(
        "UPDATE recordings SET started_at=?, ended_at=? WHERE id=?",
        ("2026-12-18T10:00:00Z", "2026-12-18T10:30:05Z", rid_failed),
    )
    db._get_conn().commit()
    job1 = db.create_postprocess_job(rid_failed, str(source), trigger="auto")
    db.update_postprocess_job(
        job1,
        "failed",
        error="FFmpeg 转封装失败（退出码 1）: Invalid data found",
        exit_code=1,
        container="mp4",
        artifact_path=str(source.with_name("a.part-1.mp4")),
    )
    rid_processing = _make_recording(db, source, "封装中主播")
    job2 = db.create_postprocess_job(rid_processing, str(source), trigger="auto")
    db.update_postprocess_job(job2, "processing", container="mp4")

    page = HistoryPage()
    try:
        rows = _record_rows(db)
        page.set_records(rows)
        assert page.table.columnCount() == 9
        failed_row = next(
            index for index, row in enumerate(rows) if row["id"] == rid_failed
        )
        assert page.table.item(failed_row, 5).text() == "已完成"
        assert page.table.item(failed_row, 8).text() == "录制已完成，格式封装失败"
        assert page.table.item(failed_row, 4).text() == "30 分 05 秒"
        assert page.table.item(failed_row, 7).text() == "a.ts"
        processing_row = next(
            index for index, row in enumerate(rows) if row["id"] == rid_processing
        )
        assert page.table.item(processing_row, 5).text() == "已完成"
        assert page.table.item(processing_row, 8).text() == "正在封装"

        page.table.selectRow(failed_row)
        page._update_post_actions()
        assert page.btn_detail.isEnabled() is True
        assert page.btn_open_source.isEnabled() is True
        assert page.btn_open_output.isEnabled() is False
        assert page.btn_open_folder.isEnabled() is True
        assert page.btn_retry.isEnabled() is True
        assert page.selection_info.isHidden() is False
        assert "失败原因" in page.selection_info.text()

        page.table.selectRow(processing_row)
        page._update_post_actions()
        assert page.btn_retry.isEnabled() is False
    finally:
        page.deleteLater()


def test_overview_and_tasks_show_distinct_postprocess_labels(
    db, tmp_path, qt_app
):
    from dlrecorder.presentation.overview_page import OverviewPage
    from dlrecorder.presentation.pages import TasksPage

    source = tmp_path / "recordings" / "b.ts"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"fake-for-ui-only")
    rid_failed = _make_recording(db, source, "失败主播")
    db.update_postprocess_job(
        db.create_postprocess_job(rid_failed, str(source)),
        "failed",
        error="封装失败原因",
        container="mp4",
    )
    rid_done = _make_recording(db, source, "完成主播")
    output = tmp_path / "recordings" / "b.mp4"
    output.write_bytes(b"output")
    db.update_postprocess_job(
        db.create_postprocess_job(rid_done, str(source)),
        "completed",
        output_path=str(output),
        container="mp4",
    )
    rows = _record_rows(db)

    overview = OverviewPage()
    try:
        overview.set_recent(rows)
        labels = [
            label.text()
            for label in overview.findChildren(type(overview.status_title))
        ]
        assert any("录制已完成，格式封装失败" in text for text in labels)
        assert any("录制完成 · 封装完成" in text for text in labels)
    finally:
        overview.deleteLater()

    tasks = TasksPage()
    try:
        tasks.set_postprocess_rows(
            [
                {
                    "recording_id": rid_failed,
                    "title": "失败主播 · #1",
                    "status_text": "录制已完成，格式封装失败",
                    "tone": "danger",
                    "container": "mp4",
                    "output_path": "—",
                    "error": "封装失败原因",
                    "has_job": True,
                    "source_path": str(source),
                    "can_retry": True,
                },
                {
                    "recording_id": rid_done,
                    "title": "完成主播 · #2",
                    "status_text": "封装完成",
                    "tone": "success",
                    "container": "mp4",
                    "output_path": str(output),
                    "error": "—",
                    "has_job": True,
                    "source_path": str(source),
                    "can_retry": False,
                },
            ]
        )
        assert tasks.post_table.item(0, 1).text() == "录制已完成，格式封装失败"
        assert tasks.post_table.item(1, 1).text() == "封装完成"
        tasks.post_table.selectRow(0)
        tasks._update_post_actions()
        assert tasks.btn_post_detail.isEnabled() is True
        assert tasks.btn_post_retry.isEnabled() is True
        tasks.post_table.selectRow(1)
        tasks._update_post_actions()
        assert tasks.btn_post_retry.isEnabled() is False
    finally:
        tasks.deleteLater()


def test_settings_postprocess_toggle_roundtrip(tmp_path, qt_app):
    from dlrecorder.presentation.widgets import SettingsPanel

    db = Database(tmp_path / "data" / "app.db")
    config = AppConfig.from_base_dir(tmp_path)
    try:
        service = SettingsService(db, config)
        panel = SettingsPanel(service, service.load())
        assert panel.chk_postprocess_enabled.isChecked() is True
        assert panel.chk_auto_monitor_default.isChecked() is True
        assert panel.chk_keep_source.isChecked() is True
        panel.chk_postprocess_enabled.setChecked(False)
        panel.chk_keep_source.setChecked(False)
        saved = panel.save()
        assert saved is not None
        assert saved.postprocess_enabled is False
        assert saved.keep_source is False
        assert db.get_setting("recording.postprocess_enabled", "") == "0"
        assert db.get_setting("recording.keep_source", "") == "0"
        reloaded = service.load()
        assert reloaded.postprocess_enabled is False
        assert reloaded.keep_source is False
        # 显式关闭后再次加载不得被默认值重新开启
        panel2 = SettingsPanel(service, reloaded)
        assert panel2.chk_postprocess_enabled.isChecked() is False
        assert panel2.chk_keep_source.isChecked() is False
        panel2.deleteLater()
        panel.deleteLater()
    finally:
        db.close()
