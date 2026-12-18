"""录制完成后的无损转封装服务。

职责与不变式：
- 只处理录制状态已经为 ``completed`` 的记录，绝不修改原生录制文件。
- 仅使用 FFmpeg ``-c copy`` 流复制转封装，不重新编码、不降低画质音质。
- 原始文件始终保留；输出写入独立文件，先写临时产物并校验，通过后原子改名。
- 后处理状态独立记录在 ``postprocess_jobs``，录制状态仍以 ``recordings.status``
  为准；封装失败不会把已完成的录制改成失败。
- 每次重新封装新增一条任务记录，保留历次错误与结果；已成功的任务不会重复处理。
- 失败时保留源文件与失败产物，并记录完整命令、退出码、日志与错误信息。
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

from ..infrastructure.db import Database
from ..infrastructure.disk import free_space_mb
from ..infrastructure.media_probe import MediaMetadata, parse_ffmpeg_info

logger = logging.getLogger(__name__)
FreeSpaceProvider = Callable[[Path], Optional[float]]

POSTPROCESS_PENDING = "pending"
POSTPROCESS_PROCESSING = "processing"
POSTPROCESS_COMPLETED = "completed"
POSTPROCESS_FAILED = "failed"
_ACTIVE_STATES = (POSTPROCESS_PENDING, POSTPROCESS_PROCESSING)

# 可安全封入 MP4 的常见编码；其余编码回退到 MKV，始终不重编码。
MP4_VIDEO_CODECS = frozenset(
    {"h264", "hevc", "mpeg4", "mpeg2video", "av1", "vp9"}
)
MP4_AUDIO_CODECS = frozenset({"aac", "mp3", "ac3", "eac3", "alac"})

DEFAULT_TIMEOUT_S = 6 * 3600.0
DEFAULT_PROBE_TIMEOUT_S = 60.0
DEFAULT_SHUTDOWN_TIMEOUT_S = 10.0
_MAX_ERROR_LEN = 1000
_MAX_STDERR_STORE = 8000
_CREATE_NO_WINDOW = (
    getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _truncate(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[-limit:]


def _last_line(text: str) -> str:
    for line in reversed((text or "").splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped[:300]
    return ""


def select_container(metadata: MediaMetadata) -> Optional[tuple[str, str, str]]:
    """根据实际编码选择目标容器，返回 ``(容器名, ffmpeg格式, 后缀)``。"""
    video = (metadata.video_codec or "").strip().lower() or None
    audio = (metadata.audio_codec or "").strip().lower() or None
    if video is None and audio is None:
        return None
    video_ok = video is None or video in MP4_VIDEO_CODECS
    audio_ok = audio is None or audio in MP4_AUDIO_CODECS
    if video_ok and audio_ok:
        return "mp4", "mp4", ".mp4"
    return "mkv", "matroska", ".mkv"


def build_remux_command(
    ffmpeg: str,
    source: Path,
    temporary: Path,
    *,
    container_format: str,
) -> list[str]:
    """构造纯流复制转封装命令（不包含任何编码参数）。"""
    command = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "warning",
        "-fflags",
        "+genpts",
        "-i",
        str(source),
        "-map",
        "0:v?",
        "-map",
        "0:a?",
        "-c",
        "copy",
        "-sn",
        "-dn",
        "-max_muxing_queue_size",
        "2048",
        "-avoid_negative_ts",
        "make_zero",
    ]
    if container_format == "mp4":
        command.extend(["-movflags", "+faststart"])
    command.extend(["-f", container_format, str(temporary)])
    return command


@dataclass
class _MediaInfo:
    metadata: MediaMetadata
    text: str
    exit_code: Optional[int]


class _PostProcessError(RuntimeError):
    """携带可记录诊断信息的后处理失败。"""

    def __init__(
        self,
        message: str,
        *,
        exit_code: Optional[int] = None,
        stderr: str = "",
    ) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.stderr = stderr


class PostProcessService(QObject):
    """录制后处理队列执行器；单后台线程顺序执行，避免并发写入冲突。"""

    # recording_id, 最新任务快照（含 status/error/output_path/container 等）
    postprocess_updated = Signal(int, dict)

    def __init__(
        self,
        db: Database,
        *,
        ffmpeg_path: str = "ffmpeg",
        diagnostics_dir: Optional[Path] = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        probe_timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
        shutdown_timeout_s: float = DEFAULT_SHUTDOWN_TIMEOUT_S,
        free_space_provider: FreeSpaceProvider = free_space_mb,
        on_event: Optional[Callable[[int, dict], None]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._ffmpeg_path = (ffmpeg_path or "").strip()
        self._free_space_provider = free_space_provider
        self._diagnostics_dir = (
            Path(diagnostics_dir) if diagnostics_dir is not None else None
        )
        self._timeout_s = max(1.0, float(timeout_s))
        self._probe_timeout_s = max(1.0, float(probe_timeout_s))
        self._shutdown_timeout_s = max(0.1, float(shutdown_timeout_s))
        self._on_event = on_event

        self._condition = threading.Condition()
        self._queue: deque[tuple[int, int]] = deque()
        self._queued: set[int] = set()
        self._active: set[int] = set()
        self._stop = threading.Event()
        self._shutdown_done = False
        self._shutdown_lock = threading.Lock()
        self._proc_lock = threading.Lock()
        self._current_process: Optional[subprocess.Popen] = None
        self._thread = threading.Thread(
            target=self._run, name="dlr-postprocess", daemon=True
        )
        self._thread.start()

    # ---------- 外部接口 ----------
    @property
    def ffmpeg_path(self) -> str:
        return self._ffmpeg_path

    def set_ffmpeg_path(self, path: str) -> None:
        text = (path or "").strip()
        if not text:
            raise ValueError("FFmpeg 路径不能为空")
        self._ffmpeg_path = text
        logger.info("后处理 FFmpeg 路径已更新: %s", text)

    def enqueue(self, recording_id: int, *, trigger: str = "auto") -> bool:
        """为已完成的录制加入封装队列；重复、进行中或已完成均不重复执行。"""
        rid = int(recording_id)
        if self._stop.is_set():
            return False
        row = self._db.get_recording(rid)
        if row is None:
            logger.warning("后处理跳过：录制记录不存在 recording_id=%s", rid)
            return False
        if row.get("status") != "completed":
            logger.info(
                "后处理跳过：录制尚未完成 recording_id=%s status=%s",
                rid,
                row.get("status"),
            )
            return False
        with self._condition:
            if rid in self._queued or rid in self._active:
                logger.info("后处理跳过：任务已排队或正在执行 recording_id=%s", rid)
                return False
            latest = self._db.get_latest_postprocess_job(rid)
            if latest is not None:
                if latest["status"] in _ACTIVE_STATES:
                    logger.info(
                        "后处理跳过：已有进行中任务 recording_id=%s job_id=%s",
                        rid,
                        latest["id"],
                    )
                    return False
                if latest["status"] == POSTPROCESS_COMPLETED:
                    output = latest.get("output_path")
                    if output and Path(output).is_file():
                        logger.info(
                            "后处理跳过：已封装完成且输出存在 recording_id=%s output=%s",
                            rid,
                            output,
                        )
                        return False
            source_path = str(row.get("file_path") or "")
            job_id = self._db.create_postprocess_job(
                rid, source_path, trigger=trigger
            )
            self._queued.add(rid)
            self._queue.append((rid, job_id))
            self._condition.notify_all()
        logger.info(
            "后处理任务已入队 recording_id=%s job_id=%s trigger=%s source=%s",
            rid,
            job_id,
            trigger,
            source_path,
        )
        self._emit(rid, job_id)
        return True

    def retry(self, recording_id: int) -> bool:
        """对已完成录制手动重新封装；不重启录制、不下载直播流。"""
        return self.enqueue(recording_id, trigger="manual")

    def recover_pending(self) -> int:
        """启动恢复：异常退出的 processing 重置为 pending 并重新排入队列。"""
        reset = self._db.reset_processing_postprocess_jobs()
        if reset:
            logger.warning(
                "后处理恢复：%s 条中断任务已重置为待处理", reset
            )
        jobs = self._db.list_postprocess_jobs(
            statuses=[POSTPROCESS_PENDING], limit=1000
        )
        count = 0
        for job in sorted(jobs, key=lambda item: int(item["id"])):
            rid = int(job["recording_id"])
            job_id = int(job["id"])
            with self._condition:
                if rid in self._queued or rid in self._active:
                    continue
                if self._stop.is_set():
                    break
                self._queued.add(rid)
                self._queue.append((rid, job_id))
                self._condition.notify_all()
            count += 1
        if count:
            logger.info("后处理恢复：重新入队 %s 条未完成任务", count)
        return count

    def list_jobs(self, recording_id: int, limit: int = 50) -> list[dict]:
        """返回某条录制的全部后处理尝试（最新优先）。"""
        return self._db.list_postprocess_jobs(
            recording_id=int(recording_id), limit=limit
        )

    def latest_job(self, recording_id: int) -> Optional[dict]:
        return self._db.get_latest_postprocess_job(int(recording_id))

    def latest_overview(self, limit: int = 100) -> list[dict]:
        """返回最近的后处理任务概览（用于任务页与总览展示）。"""
        return self._db.list_latest_postprocess_jobs(limit=limit)

    def wait_until_idle(self, timeout: float = 30.0) -> bool:
        """等待队列清空；返回是否在超时前空闲。"""
        with self._condition:
            return self._condition.wait_for(
                lambda: not self._queue and not self._active,
                timeout=max(0.0, timeout),
            )

    def shutdown(self, timeout: Optional[float] = None) -> bool:
        """停止接收新任务并终止当前 FFmpeg；进行中的任务留待重启恢复。"""
        with self._shutdown_lock:
            if self._shutdown_done:
                return not self._thread.is_alive()
            self._shutdown_done = True
            self._stop.set()
            with self._condition:
                self._condition.notify_all()
            with self._proc_lock:
                proc = self._current_process
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    logger.debug("终止后处理 FFmpeg 失败", exc_info=True)
                deadline = time.monotonic() + 2.0
                while proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        logger.debug("强杀后处理 FFmpeg 失败", exc_info=True)
            wait_s = self._shutdown_timeout_s if timeout is None else max(0.0, timeout)
            self._thread.join(wait_s)
            exited = not self._thread.is_alive()
            if not exited:
                logger.critical("后处理线程未在 %.1fs 内退出", wait_s)
            else:
                logger.info("后处理服务已停止")
            return exited

    # ---------- 工作线程 ----------
    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._queue and not self._stop.is_set():
                    self._condition.wait(timeout=0.5)
                if self._stop.is_set() and not self._queue:
                    return
                if self._stop.is_set():
                    # 尚在队列中的任务保持 pending，等待下次启动恢复。
                    return
                rid, job_id = self._queue.popleft()
                self._queued.discard(rid)
                self._active.add(rid)
            try:
                self._process(rid, job_id)
            except Exception as e:  # noqa: BLE001 - 单任务异常不得终止工作线程
                logger.exception(
                    "后处理任务异常 recording_id=%s job_id=%s", rid, job_id
                )
                self._fail_job(
                    rid,
                    job_id,
                    f"后处理内部错误: {e}",
                )
            finally:
                with self._condition:
                    self._active.discard(rid)
                    self._condition.notify_all()

    def _process(self, recording_id: int, job_id: int) -> None:
        job = self._db.get_postprocess_job(job_id)
        if job is None:
            logger.warning("后处理任务不存在 job_id=%s", job_id)
            return
        recording = self._db.get_recording(recording_id)
        if recording is None:
            self._fail_job(recording_id, job_id, "录制记录不存在，无法封装")
            return
        if recording.get("status") != "completed":
            self._fail_job(
                recording_id,
                job_id,
                f"录制状态为 {recording.get('status')}，仅已完成录制可封装",
            )
            return

        source_path = str(recording.get("file_path") or job.get("source_path") or "")
        source = Path(source_path) if source_path else None
        log_path = self._log_path(recording_id, job_id)
        started_at = _now_iso()
        self._db.update_postprocess_job(
            job_id,
            POSTPROCESS_PROCESSING,
            source_path=source_path,
            started_at=started_at,
            finished_at=None,
            error=None,
            exit_code=None,
            stderr=None,
            artifact_path=None,
            output_path=None,
            log_path=str(log_path) if log_path is not None else None,
        )
        self._emit(recording_id, job_id)

        tool = self._resolve_ffmpeg()
        if not tool:
            self._fail_job(
                recording_id,
                job_id,
                f"FFmpeg 可执行文件不存在或无法启动: {self._ffmpeg_path or '未配置'}",
                log_path=log_path,
            )
            return
        if source is None or not source_path:
            self._fail_job(
                recording_id,
                job_id,
                "录制记录缺少原始文件路径",
                log_path=log_path,
            )
            return
        if not source.is_file():
            self._fail_job(
                recording_id,
                job_id,
                f"原始录制文件不存在: {source}",
                log_path=log_path,
            )
            return
        try:
            source_size = source.stat().st_size
        except OSError as e:
            self._fail_job(
                recording_id,
                job_id,
                f"读取原始录制文件失败: {e}",
                log_path=log_path,
            )
            return
        if source_size <= 0:
            self._fail_job(
                recording_id,
                job_id,
                f"原始录制文件为空（0 字节）: {source}",
                source_size=source_size,
                log_path=log_path,
            )
            return

        self._write_log_header(
            log_path,
            recording_id=recording_id,
            job_id=job_id,
            source=source,
            source_size=source_size,
        )
        try:
            info = self._probe_media(tool, source)
        except _PostProcessError as e:
            self._append_log(log_path, f"\n--- 输入探测失败 ---\n{e.stderr or e}\n")
            self._fail_job(
                recording_id,
                job_id,
                f"无法读取输入媒体: {e}",
                exit_code=e.exit_code,
                stderr=e.stderr,
                source_size=source_size,
                log_path=log_path,
            )
            return
        meta = info.metadata
        self._append_log(log_path, f"\n--- 输入媒体信息 ---\n{info.text}\n")

        if info.exit_code not in (0, 1) or "Error opening input" in info.text:
            detail = _last_line(info.text) or f"退出码 {info.exit_code}"
            self._fail_job(
                recording_id,
                job_id,
                f"无法读取输入媒体（文件不存在、被占用或已损坏）: {detail}",
                exit_code=info.exit_code,
                stderr=_truncate(info.text, _MAX_STDERR_STORE),
                source_size=source_size,
                source_duration_s=meta.duration_s,
                log_path=log_path,
            )
            return
        selection = select_container(meta)
        if selection is None:
            self._fail_job(
                recording_id,
                job_id,
                "输入文件未检测到可用的音视频流（文件可能不完整或已损坏）",
                exit_code=info.exit_code,
                stderr=_truncate(info.text, _MAX_STDERR_STORE),
                source_size=source_size,
                source_duration_s=meta.duration_s,
                log_path=log_path,
            )
            return
        if self._stop.is_set():
            self._pause_on_stop(
                recording_id,
                job_id,
                source_size=source_size,
                source_duration_s=meta.duration_s,
                video_codec=meta.video_codec,
                audio_codec=meta.audio_codec,
                log_path=log_path,
            )
            return
        container, container_format, suffix = selection
        # 源文件已是合适目标容器且完整性校验通过：安全跳过，不制造重复文件。
        if source.suffix.lower() == suffix:
            integrity = self._verify_integrity(tool, source)
            if integrity[0]:
                skip_message = (
                    f"(跳过转封装：源文件已是 {container.upper()} 容器，"
                    "完整性校验通过，不生成重复文件)"
                )
                finished_at = _now_iso()
                self._db.update_postprocess_job(
                    job_id,
                    POSTPROCESS_COMPLETED,
                    output_path=str(source),
                    artifact_path=None,
                    container=container,
                    exit_code=0,
                    command=skip_message,
                    error=None,
                    stderr="",
                    log_path=str(log_path) if log_path is not None else None,
                    source_size=source_size,
                    output_size=source_size,
                    source_duration_s=meta.duration_s,
                    output_duration_s=meta.duration_s,
                    video_codec=meta.video_codec,
                    audio_codec=meta.audio_codec,
                    finished_at=finished_at,
                )
                self._append_log(
                    log_path,
                    f"\n--- 跳过转封装 ---\n{skip_message}\n",
                )
                logger.info(
                    "后处理跳过：源文件已是目标容器且校验通过 recording_id=%s "
                    "job_id=%s container=%s source=%s",
                    recording_id,
                    job_id,
                    container,
                    source,
                )
                self._emit(recording_id, job_id)
                return
        target = self._allocate_target(source, suffix)
        temporary = self._allocate_temporary(target, job_id)
        try:
            available_mb = self._free_space_provider(target.parent)
        except Exception:  # noqa: BLE001 - 读取空间失败时由 FFmpeg/写入错误兜底
            logger.warning("读取后处理目标磁盘剩余空间失败", exc_info=True)
            available_mb = None
        if available_mb is not None:
            required_mb = max(8.0, source_size * 1.10 / (1024 * 1024))
            if available_mb < required_mb:
                message = (
                    f"磁盘剩余空间不足：封装需要约 {required_mb:.1f} MB，"
                    f"可用 {float(available_mb):.1f} MB（目标目录: {target.parent}）"
                )
                self._append_log(log_path, f"\n--- 封装前检查失败 ---\n{message}\n")
                self._fail_job(
                    recording_id,
                    job_id,
                    message,
                    source_size=source_size,
                    source_duration_s=meta.duration_s,
                    video_codec=meta.video_codec,
                    audio_codec=meta.audio_codec,
                    container=container,
                    log_path=log_path,
                )
                return
        command = build_remux_command(
            tool, source, temporary, container_format=container_format
        )
        self._db.update_postprocess_job(
            job_id,
            POSTPROCESS_PROCESSING,
            container=container,
            command=subprocess.list2cmdline(command),
            source_size=source_size,
            source_duration_s=meta.duration_s,
            video_codec=meta.video_codec,
            audio_codec=meta.audio_codec,
            log_path=str(log_path) if log_path is not None else None,
        )
        self._append_log(
            log_path,
            "\n--- 转封装命令 ---\n"
            + subprocess.list2cmdline(command)
            + f"\n源容器: {source.suffix or '未知'} -> 目标容器: {container}\n"
            + f"源编码: 视频={meta.video_codec or '无'} 音频={meta.audio_codec or '无'}"
            + f"，时长={meta.duration_s}\n\n",
        )
        logger.info(
            "后处理开始 recording_id=%s job_id=%s 容器=%s 原始文件=%s 输出=%s",
            recording_id,
            job_id,
            container,
            source,
            target,
        )

        exit_code: Optional[int] = None
        timed_out = False
        try:
            exit_code, timed_out = self._run_remux(command, log_path)
        except _PostProcessError as e:
            self._append_log(log_path, f"\n--- FFmpeg 启动失败 ---\n{e}\n")
            self._fail_job(
                recording_id,
                job_id,
                str(e),
                exit_code=e.exit_code,
                stderr=e.stderr,
                artifact_path=self._artifact(temporary),
                source_size=source_size,
                source_duration_s=meta.duration_s,
                video_codec=meta.video_codec,
                audio_codec=meta.audio_codec,
                container=container,
                log_path=log_path,
            )
            return

        log_text = self._read_log(log_path)
        stderr_tail = _truncate(log_text, _MAX_STDERR_STORE)
        if self._stop.is_set():
            # 应用关闭导致中断：保持任务为 pending，重启后继续，不记为失败。
            self._pause_on_stop(
                recording_id,
                job_id,
                exit_code=exit_code,
                stderr=stderr_tail,
                artifact_path=self._artifact(temporary),
                container=container,
                source_size=source_size,
                source_duration_s=meta.duration_s,
                video_codec=meta.video_codec,
                audio_codec=meta.audio_codec,
                log_path=log_path,
            )
            return

        common_fail = dict(
            exit_code=exit_code,
            stderr=stderr_tail,
            artifact_path=self._artifact(temporary),
            source_size=source_size,
            source_duration_s=meta.duration_s,
            video_codec=meta.video_codec,
            audio_codec=meta.audio_codec,
            container=container,
            log_path=log_path,
        )
        if timed_out:
            self._fail_job(
                recording_id,
                job_id,
                f"FFmpeg 转封装超时（{self._timeout_s:.0f} 秒）",
                **common_fail,
            )
            return
        if exit_code != 0:
            detail = _last_line(log_text)
            message = f"FFmpeg 转封装失败（退出码 {exit_code}）"
            if detail:
                message += f": {detail}"
            self._fail_job(recording_id, job_id, message, **common_fail)
            return
        if not temporary.is_file():
            self._fail_job(
                recording_id,
                job_id,
                "FFmpeg 退出码为 0 但未生成输出文件",
                **common_fail,
            )
            return
        try:
            output_size = temporary.stat().st_size
        except OSError as e:
            self._fail_job(
                recording_id,
                job_id,
                f"无法读取输出文件: {e}",
                **common_fail,
            )
            return
        if output_size <= 0:
            self._fail_job(
                recording_id,
                job_id,
                "FFmpeg 生成的输出文件为空（0 字节）",
                output_size=output_size,
                **common_fail,
            )
            return

        try:
            output_meta, verify_text = self._verify_output(
                tool, source_meta=meta, temporary=temporary
            )
        except _PostProcessError as e:
            self._append_log(log_path, f"\n--- 输出验证失败 ---\n{e.stderr or e}\n")
            self._fail_job(
                recording_id,
                job_id,
                f"输出文件完整性验证失败: {e}",
                output_size=output_size,
                **common_fail,
            )
            return
        self._append_log(log_path, f"\n--- 输出验证通过 ---\n{verify_text}\n")

        # 目标文件若在封装期间被占用/出现同名文件，重新分配避免覆盖。
        if target.exists() or target == source:
            target = self._allocate_target(source, suffix)
        try:
            os.replace(temporary, target)
        except OSError as e:
            self._fail_job(
                recording_id,
                job_id,
                f"保存输出文件失败: {e}",
                output_size=output_size,
                **common_fail,
            )
            return
        finished_at = _now_iso()
        self._db.update_postprocess_job(
            job_id,
            POSTPROCESS_COMPLETED,
            output_path=str(target),
            artifact_path=None,
            container=container,
            exit_code=exit_code,
            error=None,
            stderr=stderr_tail,
            log_path=str(log_path) if log_path is not None else None,
            source_size=source_size,
            output_size=output_size,
            source_duration_s=meta.duration_s,
            output_duration_s=output_meta.duration_s,
            video_codec=output_meta.video_codec,
            audio_codec=output_meta.audio_codec,
            finished_at=finished_at,
        )
        logger.info(
            "后处理完成 recording_id=%s job_id=%s 容器=%s 输出=%s "
            "源大小=%s 输出大小=%s 源时长=%s 输出时长=%s 耗时字段=%s",
            recording_id,
            job_id,
            container,
            target,
            source_size,
            output_size,
            meta.duration_s,
            output_meta.duration_s,
            finished_at,
        )
        self._emit(recording_id, job_id)

    # ---------- 内部辅助 ----------
    def _resolve_ffmpeg(self) -> str:
        text = (self._ffmpeg_path or "").strip()
        if not text:
            return ""
        candidate = Path(text)
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            return ""
        found = shutil.which(text)
        return found or ""

    def _log_path(self, recording_id: int, job_id: int) -> Optional[Path]:
        directory = self._diagnostics_dir
        if directory is None:
            directory = Path(tempfile.gettempdir()) / "dlr_postprocess_logs"
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning("无法创建后处理日志目录: %s", directory, exc_info=True)
            return None
        return directory / f"postprocess_{recording_id}_{job_id}.log"

    @staticmethod
    def _write_log_header(
        log_path: Optional[Path],
        *,
        recording_id: int,
        job_id: int,
        source: Path,
        source_size: int,
    ) -> None:
        if log_path is None:
            return
        try:
            with open(log_path, "w", encoding="utf-8", errors="replace") as handle:
                handle.write(
                    f"recording_id={recording_id} job_id={job_id}\n"
                    f"source={source}\nsource_size={source_size}\n"
                    f"created_at={_now_iso()}\n"
                )
        except OSError:
            logger.warning("无法写入后处理日志: %s", log_path, exc_info=True)

    @staticmethod
    def _append_log(log_path: Optional[Path], text: str) -> None:
        if log_path is None:
            return
        try:
            with open(log_path, "a", encoding="utf-8", errors="replace") as handle:
                handle.write(text)
        except OSError:
            logger.debug("追加后处理日志失败", exc_info=True)

    @staticmethod
    def _read_log(log_path: Optional[Path]) -> str:
        if log_path is None:
            return ""
        try:
            return log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    @staticmethod
    def _artifact(path: Path) -> Optional[str]:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            return None
        return None

    def _probe_media(self, tool: str, path: Path) -> _MediaInfo:
        command = [tool, "-hide_banner", "-nostdin", "-i", str(path)]
        try:
            completed = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self._probe_timeout_s,
                creationflags=_CREATE_NO_WINDOW,
                check=False,
            )
        except FileNotFoundError as e:
            raise _PostProcessError(f"FFmpeg 可执行文件不存在: {tool}") from e
        except subprocess.TimeoutExpired as e:
            raise _PostProcessError(
                f"读取媒体信息超时（{self._probe_timeout_s:.0f} 秒）"
            ) from e
        except OSError as e:
            raise _PostProcessError(f"启动 FFmpeg 失败: {e}") from e
        text = (completed.stderr or b"").decode("utf-8", "replace")
        metadata = parse_ffmpeg_info(text)
        return _MediaInfo(metadata=metadata, text=text, exit_code=completed.returncode)

    def _run_remux(
        self, command: list[str], log_path: Optional[Path]
    ) -> tuple[int, bool]:
        timed_out = False
        log_handle = None
        if log_path is not None:
            try:
                log_handle = open(log_path, "a", encoding="utf-8", errors="replace")
            except OSError:
                logger.warning("无法打开后处理日志: %s", log_path, exc_info=True)
        try:
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle if log_handle is not None else subprocess.DEVNULL,
                    stderr=subprocess.STDOUT,
                    creationflags=_CREATE_NO_WINDOW,
                )
            except FileNotFoundError as e:
                raise _PostProcessError(f"FFmpeg 可执行文件不存在: {command[0]}") from e
            except OSError as e:
                raise _PostProcessError(f"启动 FFmpeg 失败: {e}") from e
            with self._proc_lock:
                self._current_process = process
            if self._stop.is_set():
                try:
                    process.terminate()
                except OSError:
                    logger.debug("终止后处理 FFmpeg 失败", exc_info=True)
            try:
                try:
                    exit_code = process.wait(timeout=self._timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    process.kill()
                    try:
                        exit_code = process.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        exit_code = -9
            finally:
                with self._proc_lock:
                    if self._current_process is process:
                        self._current_process = None
            return int(exit_code if exit_code is not None else -1), timed_out
        finally:
            if log_handle is not None:
                try:
                    log_handle.close()
                except OSError:
                    pass

    def _verify_output(
        self,
        tool: str,
        *,
        source_meta: MediaMetadata,
        temporary: Path,
    ) -> tuple[MediaMetadata, str]:
        info = self._probe_media(tool, temporary)
        output_meta = info.metadata
        if output_meta.video_codec is None and output_meta.audio_codec is None:
            raise _PostProcessError(
                "输出文件无法被识别为有效媒体",
                exit_code=info.exit_code,
                stderr=_truncate(info.text, _MAX_STDERR_STORE),
            )
        source_video = (source_meta.video_codec or "").lower() or None
        output_video = (output_meta.video_codec or "").lower() or None
        if source_video != output_video:
            raise _PostProcessError(
                f"视频编码不一致: 源 {source_video or '无'}，输出 {output_video or '无'}"
            )
        source_audio = (source_meta.audio_codec or "").lower() or None
        output_audio = (output_meta.audio_codec or "").lower() or None
        if source_audio != output_audio:
            raise _PostProcessError(
                f"音频编码不一致: 源 {source_audio or '无'}，输出 {output_audio or '无'}"
            )
        source_duration = source_meta.duration_s
        output_duration = output_meta.duration_s
        if source_duration is not None and source_duration > 0.5:
            if output_duration is None:
                raise _PostProcessError("输出文件缺少时长信息")
            tolerance = max(1.5, source_duration * 0.05)
            if abs(output_duration - source_duration) > tolerance:
                raise _PostProcessError(
                    f"输出时长与源文件不一致: 源 {source_duration:.2f}s，"
                    f"输出 {output_duration:.2f}s"
                )
        integrity = self._verify_integrity(tool, temporary)
        if not integrity[0]:
            raise _PostProcessError(f"媒体流读取校验失败: {integrity[1]}")
        return output_meta, info.text

    def _verify_integrity(self, tool: str, path: Path) -> tuple[bool, str]:
        """用 FFmpeg 解复用整份输出文件（不编码、不写盘）。"""
        command = [
            tool,
            "-hide_banner",
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(path),
            "-map",
            "0",
            "-c",
            "copy",
            "-f",
            "null",
            "-",
        ]
        try:
            completed = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self._timeout_s,
                creationflags=_CREATE_NO_WINDOW,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, "读取校验超时"
        except OSError as e:
            return False, f"无法启动校验进程: {e}"
        text = (completed.stderr or b"").decode("utf-8", "replace")
        if completed.returncode != 0:
            return False, _last_line(text) or f"退出码 {completed.returncode}"
        return True, text

    def _allocate_target(self, source: Path, suffix: str) -> Path:
        base = source.with_suffix(suffix)
        stem = source.stem or source.name
        candidate = base
        index = 0
        while candidate == source or candidate.exists():
            index += 1
            candidate = source.with_name(f"{stem}_{index}{suffix}")
            if index > 10000:
                raise RuntimeError("无法分配唯一的输出文件名")
        return candidate

    @staticmethod
    def _allocate_temporary(target: Path, job_id: int) -> Path:
        candidate = target.with_name(f"{target.stem}.part-{job_id}{target.suffix}")
        if candidate.exists():
            candidate = target.with_name(
                f"{target.stem}.part-{job_id}-{int(time.time())}{target.suffix}"
            )
        return candidate

    def _pause_on_stop(
        self,
        recording_id: int,
        job_id: int,
        *,
        exit_code: Optional[int] = None,
        stderr: str = "",
        artifact_path: Optional[str] = None,
        container: Optional[str] = None,
        source_size: Optional[int] = None,
        source_duration_s: Optional[float] = None,
        video_codec: Optional[str] = None,
        audio_codec: Optional[str] = None,
        log_path: Optional[Path] = None,
    ) -> None:
        """应用关闭中断时保留为 pending，下次启动继续，不计为失败。"""
        fields: dict[str, Any] = {
            "error": "应用退出时后处理被中断，将在下次启动后继续",
            "exit_code": exit_code,
            "stderr": _truncate(stderr, _MAX_STDERR_STORE),
            "artifact_path": artifact_path,
            "finished_at": None,
        }
        if container is not None:
            fields["container"] = container
        if source_size is not None:
            fields["source_size"] = source_size
        if source_duration_s is not None:
            fields["source_duration_s"] = source_duration_s
        if video_codec is not None:
            fields["video_codec"] = video_codec
        if audio_codec is not None:
            fields["audio_codec"] = audio_codec
        if log_path is not None:
            fields["log_path"] = str(log_path)
        self._db.update_postprocess_job(job_id, POSTPROCESS_PENDING, **fields)
        self._emit(recording_id, job_id)
        logger.warning(
            "后处理因应用退出中断，保留为待恢复任务 recording_id=%s job_id=%s 产物=%s",
            recording_id,
            job_id,
            artifact_path,
        )

    def _fail_job(
        self,
        recording_id: int,
        job_id: int,
        message: str,
        *,
        exit_code: Optional[int] = None,
        stderr: str = "",
        artifact_path: Optional[str] = None,
        source_size: Optional[int] = None,
        output_size: Optional[int] = None,
        source_duration_s: Optional[float] = None,
        video_codec: Optional[str] = None,
        audio_codec: Optional[str] = None,
        container: Optional[str] = None,
        log_path: Optional[Path] = None,
    ) -> None:
        text = (message or "后处理失败")[:_MAX_ERROR_LEN]
        job = self._db.get_postprocess_job(job_id)
        fields: dict[str, Any] = {
            "error": text,
            "exit_code": exit_code,
            "stderr": _truncate(stderr, _MAX_STDERR_STORE),
            "artifact_path": artifact_path,
            "finished_at": _now_iso(),
        }
        if source_size is not None:
            fields["source_size"] = source_size
        if output_size is not None:
            fields["output_size"] = output_size
        if source_duration_s is not None:
            fields["source_duration_s"] = source_duration_s
        if video_codec is not None:
            fields["video_codec"] = video_codec
        if audio_codec is not None:
            fields["audio_codec"] = audio_codec
        if container is not None:
            fields["container"] = container
        if log_path is not None:
            fields["log_path"] = str(log_path)
        self._db.update_postprocess_job(job_id, POSTPROCESS_FAILED, **fields)
        detail = _last_line(stderr)
        logger.error(
            "后处理失败 recording_id=%s job_id=%s exit=%s error=%s%s",
            recording_id,
            job_id,
            exit_code,
            text,
            f" detail={detail}" if detail else "",
        )
        self._emit(recording_id, job_id)

    def _emit(self, recording_id: int, job_id: int) -> None:
        job = self._db.get_postprocess_job(job_id)
        if job is None:
            return
        payload = dict(job)
        payload["recording_id"] = recording_id
        if self._on_event is not None:
            try:
                self._on_event(recording_id, payload)
            except Exception:  # noqa: BLE001 - 回调失败不影响后处理结果
                logger.exception("后处理事件回调失败 recording_id=%s", recording_id)
        try:
            self.postprocess_updated.emit(recording_id, payload)
        except RuntimeError:
            logger.debug("后处理信号发送失败 recording_id=%s", recording_id)
