"""录制服务：FFmpeg 进程、录制状态机与录制历史持久化。

线程模型：
- 所有 FFmpeg 启动/停止/轮询都在专用管理线程中执行，避免阻塞 GUI。
- 外部（GUI）只投递命令，并通过 Qt 信号接收结果；信号跨线程自动排队。
- 数据库写入只发生在管理线程；``Database`` 内部有锁且允许跨线程连接。

生命周期：
- ``start_recording`` 立即返回，实际启动结果通过信号通知。
- ``stop_recording`` 有界停止：q → terminate → kill，均如实记录。
- ``shutdown`` 停止全部录制并等待管理线程退出；未退出时如实报告。
- 程序启动时把遗留 ``recording`` 记录标记为 ``interrupted``，保留文件与路径。
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
import uuid
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence

from PySide6.QtCore import QObject, Signal

from ..domain.recording import RecordingStatus
from ..infrastructure.db import Database
from ..infrastructure.disk import free_space_mb
from ..infrastructure.ffmpeg import (
    FFmpegProcess,
    FFmpegStopReport,
    build_record_command,
    file_size,
)
from ..infrastructure.orphan import cleanup_orphans
from ..infrastructure.process_registry import ProcessRecord, ProcessRegistry
from ..infrastructure.winproc import KillOnCloseJob, query_process
from .recording_metrics import SegmentMetrics

logger = logging.getLogger(__name__)

CommandBuilder = Callable[[str, str, Path], list[str]]
FreeSpaceProvider = Callable[[Path], Optional[float]]

DEFAULT_POLL_INTERVAL_S = 1.0
DEFAULT_STALL_TIMEOUT_S = 120.0
DEFAULT_STOP_GRACE_S = 5.0
DEFAULT_SHUTDOWN_TIMEOUT_S = 30.0
DEFAULT_RECONNECT_MAX_ATTEMPTS = 5
DEFAULT_RECONNECT_DELAYS_S: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0, 30.0)
DEFAULT_RESOLVE_WORKERS = 2

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class RecordingShutdownReport:
    """录制服务关闭结果。"""

    thread_exited: bool
    remaining_active: int


@dataclass(frozen=True)
class StreamRefresh:
    """一次重新解析的结果，供录制中断后的自动续录使用。

    ``live``：True=确认直播中；False=确认已结束；None=无法确认（网络失败等）。
    """

    live: Optional[bool] = None
    stream_url: Optional[str] = None
    error: str = ""


class _StreamResolvePool:
    """固定数量的守护解析线程，结果通过 Future 交回录制管理线程。

    不使用会在解释器退出时 join 全部 worker 的标准 ThreadPoolExecutor；
    即使第三方解析调用意外失去响应，也不能阻止桌面程序退出。
    """

    def __init__(self, workers: int = DEFAULT_RESOLVE_WORKERS) -> None:
        self._queue: queue.Queue = queue.Queue()
        self._closing = threading.Event()
        self._threads = [
            threading.Thread(
                target=self._run,
                name=f"dlr-stream-resolve-{index + 1}",
                daemon=True,
            )
            for index in range(max(1, workers))
        ]
        for thread in self._threads:
            thread.start()

    def submit(self, resolver: Callable[[str], StreamRefresh], web_rid: str) -> Future:
        if self._closing.is_set():
            raise RuntimeError("续录解析池已关闭")
        future: Future = Future()
        self._queue.put((future, resolver, web_rid))
        return future

    def _run(self) -> None:
        while not self._closing.is_set():
            try:
                item = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                return
            future, resolver, web_rid = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                result = resolver(web_rid)
            except Exception as e:  # noqa: BLE001 - 由管理线程按失败尝试处理
                future.set_exception(e)
            else:
                future.set_result(result)

    def shutdown(self) -> None:
        if self._closing.is_set():
            return
        self._closing.set()
        while True:
            try:
                future, _resolver, _rid = self._queue.get_nowait()
            except queue.Empty:
                break
            future.cancel()
        for _thread in self._threads:
            self._queue.put(None)


@dataclass
class _ActiveRecording:
    room_id: int
    recording_id: int
    file_path: Path
    process: Optional[FFmpegProcess]
    web_rid: str = ""
    display_name: str = ""
    last_size: int = 0
    last_growth_at: float = 0.0
    # 已发起的自动续录次数；等待重试期间 process 为 None。
    attempts: int = 0
    next_retry_at: Optional[float] = None
    # 已确认可用的新流地址（退出码 0 但直播仍在时提前解析得到），下一轮直接使用。
    pending_stream_url: Optional[str] = None
    # 续录新分段已启动但尚未确认写入：首次观察到文件增长后才发恢复事件。
    recovered_pending: bool = False
    # P1-04 指标：仅内存，每秒由 _poll_active 采样，不写库。
    metrics: Optional[SegmentMetrics] = None
    session_bytes: int = 0
    session_segments: int = 0
    # 每个会话最多一个在途续录解析；future 只能由管理线程读取和处理。
    resolve_future: Optional[Future] = None
    resolve_kind: str = ""
    resolve_exit_code: Optional[int] = None
    # 进程已停止但历史终态暂未写入：保留 active 并周期重试，不能提前发布完成。
    finalize_pending: bool = False
    finalize_exit_code: Optional[int] = None
    finalize_requested: bool = False
    finalize_error: str = ""
    finalize_status: str = ""
    finalize_size: int = 0
    next_finalize_retry_at: float = 0.0


def _safe_component(text: str, limit: int = 40) -> str:
    cleaned = _INVALID_FILENAME_CHARS.sub("_", text or "").strip(" .")
    return (cleaned or "room")[:limit]


class RecordingService(QObject):
    """录制任务管理服务。"""

    # room_id, snapshot
    recording_started = Signal(int, dict)
    recording_finished = Signal(int, dict)
    # 兼容信号：保留原有的纯文本载荷，避免破坏既有消费者。
    recording_error = Signal(int, str)
    # 结构化错误（phase/category/retryable/message），供通知层准确判断语义。
    recording_error_info = Signal(int, dict)
    # room_id, snapshot（attempt/max_attempts/delay_s/exit_code/error）
    recording_reconnecting = Signal(int, dict)
    # 续录成功、真正恢复写入后发出（room_id, {attempt, file_path}）。
    recording_recovered = Signal(int, dict)

    def __init__(
        self,
        db: Database,
        *,
        output_dir: Path,
        diagnostics_dir: Optional[Path] = None,
        ffmpeg_path: str = "ffmpeg",
        min_free_mb: float = 0.0,
        free_space_provider: FreeSpaceProvider = free_space_mb,
        session_id_provider: Optional[Callable[[int], Optional[int]]] = None,
        command_builder: CommandBuilder = build_record_command,
        stream_resolver: Optional[Callable[[str], StreamRefresh]] = None,
        reconnect_max_attempts: int = DEFAULT_RECONNECT_MAX_ATTEMPTS,
        reconnect_delays_s: Sequence[float] = DEFAULT_RECONNECT_DELAYS_S,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
        stall_timeout_s: float = DEFAULT_STALL_TIMEOUT_S,
        stop_grace_s: float = DEFAULT_STOP_GRACE_S,
        shutdown_timeout_s: float = DEFAULT_SHUTDOWN_TIMEOUT_S,
        resolve_workers: int = DEFAULT_RESOLVE_WORKERS,
        recover_interrupted: bool = True,
        process_registry: Optional[ProcessRegistry] = None,
        cleanup_orphans_on_start: bool = True,
        cover_snapshot_provider: Optional[Callable[[int, int], None]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._cover_snapshot_provider = cover_snapshot_provider
        self._output_dir = Path(output_dir)
        self._diagnostics_dir = (
            Path(diagnostics_dir) if diagnostics_dir is not None else None
        )
        self._ffmpeg_path = ffmpeg_path
        self._min_free_mb = max(0.0, float(min_free_mb))
        self._free_space_provider = free_space_provider
        self._session_id_provider = session_id_provider
        self._command_builder = command_builder
        self._stream_resolver = stream_resolver
        self._reconnect_max_attempts = max(0, int(reconnect_max_attempts))
        self._reconnect_delays_s = tuple(
            max(0.0, float(delay)) for delay in reconnect_delays_s
        ) or (0.0,)
        self._poll_interval_s = max(0.01, poll_interval_s)
        self._stall_timeout_s = max(0.0, stall_timeout_s)
        self._stop_grace_s = max(0.0, stop_grace_s)
        self._shutdown_timeout_s = max(0.1, shutdown_timeout_s)
        self._resolve_pool = _StreamResolvePool(resolve_workers)
        self._registry = process_registry
        # Job Object 让 FFmpeg 在应用被强制结束时随进程句柄关闭而终止；
        # 进程登记表是第二道防线，两者都不改变正常录制流程。
        self._job = KillOnCloseJob() if process_registry is not None else None

        self._output_error = ""
        try:
            self._output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.critical("录制输出目录不可用: %s", e)
            self._output_error = str(e)

        self._queue: queue.Queue = queue.Queue()
        self._active: dict[int, _ActiveRecording] = {}
        self._active_lock = threading.Lock()
        self._shutdown_lock = threading.Lock()
        self._shutdown_report: Optional[RecordingShutdownReport] = None
        # 关闭请求标记：管理线程据此停止发起新的网络解析与续录，尽快处理 shutdown。
        self._shutdown_requested = threading.Event()
        if self._registry is not None and cleanup_orphans_on_start:
            self._cleanup_orphans()
        if recover_interrupted:
            recovered = self.recover_interrupted_recordings()
            if recovered:
                logger.info("已将 %s 条遗留录制记录标记为 interrupted", recovered)

        self._thread = threading.Thread(
            target=self._run,
            name="dlr-recording",
            daemon=True,
        )
        self._thread.start()

    # ---------- 外部接口 ----------
    def start_recording(self, room_id: int, stream_url: Optional[str]) -> None:
        """请求开始录制；结果通过信号返回，不阻塞调用线程。"""
        if self._shutdown_report is not None:
            self._emit_error(
                room_id,
                "录制服务已关闭，无法开始录制",
                phase="start_failed",
                category="other",
                retryable=False,
            )
            return
        self._queue.put(("start", room_id, stream_url))

    def stop_recording(self, room_id: int) -> None:
        """请求停止录制；结果通过信号返回。"""
        self._queue.put(("stop", room_id))

    def is_recording(self, room_id: int) -> bool:
        with self._active_lock:
            return room_id in self._active

    def active_rooms(self) -> list[int]:
        with self._active_lock:
            return sorted(self._active)

    def metrics_snapshot(self, room_id: int) -> Optional[dict]:
        """返回房间实时录制指标的只读拷贝；未录制时返回 None。

        供 UI 以 1 Hz 主动拉取，不新增逐房间信号；锁持有时间 O(1)。
        """
        with self._active_lock:
            active = self._active.get(room_id)
        if active is None or active.metrics is None:
            return None
        now = time.monotonic()
        reconnecting = active.process is None or active.resolve_future is not None
        snapshot = active.metrics.snapshot(
            now,
            room_id=room_id,
            status="reconnecting" if reconnecting else "recording",
            session_bytes=(
                active.session_bytes
                + (0 if reconnecting else active.metrics.last_size)
            ),
            session_segments=active.session_segments,
            attempts=active.attempts,
            max_attempts=self._reconnect_max_attempts,
        )
        payload = snapshot.as_dict()
        payload["file_path"] = str(active.file_path)
        return payload

    @property
    def output_dir(self) -> Path:
        return self._output_dir

    @property
    def min_free_mb(self) -> float:
        return self._min_free_mb

    def set_ffmpeg_path(self, path: str) -> None:
        """修改 FFmpeg 路径；仅影响之后启动的录制。"""
        text = (path or "").strip()
        if not text:
            raise ValueError("FFmpeg 路径不能为空")
        self._ffmpeg_path = text
        logger.info("FFmpeg 路径已更新: %s", text)

    def set_output_dir(self, path: Path) -> None:
        """修改录制目录；仅影响之后启动的录制，不移动已有文件。"""
        target = Path(path)
        target.mkdir(parents=True, exist_ok=True)
        self._output_dir = target
        self._output_error = ""
        logger.info("录制目录已更新: %s", target)

    def set_min_free_mb(self, value: float) -> None:
        self._min_free_mb = max(0.0, float(value))
        logger.info("磁盘最低剩余空间已更新: %.0f MB", self._min_free_mb)

    def _disk_below_threshold(self) -> Optional[float]:
        """返回低于阈值的剩余空间；阈值关闭或无法读取时返回 None。"""
        if self._min_free_mb <= 0:
            return None
        free = self._free_space_provider(self._output_dir)
        if free is None or free >= self._min_free_mb:
            return None
        return free

    def list_history(
        self,
        room_id: Optional[int] = None,
        limit: int = 200,
    ) -> list[dict]:
        """返回录制历史（最近优先），附带最新后处理状态，供界面只读展示。"""
        rows = self._db.list_recordings(room_id=room_id, limit=limit)
        return self._db.attach_postprocess_to_recordings(rows)

    def recover_interrupted_recordings(self) -> int:
        """把遗留 recording 记录标记为 interrupted，并按磁盘实际大小回填。"""
        rows = self._db.list_recordings(
            status=RecordingStatus.RECORDING.value, limit=10000
        )
        recovered = 0
        for row in rows:
            path = row.get("file_path")
            size = file_size(Path(path)) if path else 0
            try:
                if self._db.interrupt_recording(int(row["id"]), size):
                    recovered += 1
            except Exception:  # noqa: BLE001 - 单条恢复失败不应阻断启动
                logger.exception("恢复遗留录制记录失败 id=%s", row.get("id"))
        return recovered

    def _cleanup_orphans(self) -> None:
        """启动时清理上次异常退出遗留的 FFmpeg 进程。"""
        try:
            report = cleanup_orphans(self._registry)
        except Exception:  # noqa: BLE001 - 清理失败不应阻断启动
            logger.exception("检查遗留 FFmpeg 进程失败，已跳过清理")
            return
        if report.checked == 0:
            return
        logger.warning(
            "遗留 FFmpeg 检查: 登记=%s 已终止=%s 跳过=%s 未终止=%s",
            report.checked,
            len(report.terminated),
            report.skipped,
            len(report.failed),
        )
        for record in report.terminated:
            size = file_size(Path(record.file_path)) if record.file_path else 0
            try:
                self._db.interrupt_recording(record.recording_id, size)
            except Exception:  # noqa: BLE001 - 单条记录失败不影响其他记录
                logger.exception(
                    "标记遗留录制记录失败 recording_id=%s", record.recording_id
                )

    def _register_process(self, active: "_ActiveRecording") -> None:
        """把刚启动的 FFmpeg 写入进程登记表。"""
        if self._registry is None or active.process is None:
            return
        pid = active.process.pid
        if not pid:
            return
        identity = query_process(pid)
        record = ProcessRecord(
            pid=pid,
            create_time=identity.create_time if identity is not None else 0,
            exe_path=identity.exe_path if identity is not None else self._ffmpeg_path,
            recording_id=active.recording_id,
            room_id=active.room_id,
            file_path=str(active.file_path),
            started_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        try:
            self._registry.add(record)
        except Exception:  # noqa: BLE001 - 登记失败不影响录制
            logger.exception("写入 FFmpeg 进程登记表失败 pid=%s", pid)

    def _unregister_process(self, recording_id: int) -> None:
        if self._registry is None:
            return
        try:
            self._registry.remove(recording_id=recording_id)
        except Exception:  # noqa: BLE001
            logger.exception("移除 FFmpeg 进程登记失败 recording_id=%s", recording_id)

    def shutdown(self) -> RecordingShutdownReport:
        """停止全部录制并等待管理线程退出（幂等）。"""
        with self._shutdown_lock:
            if self._shutdown_report is not None:
                return self._shutdown_report
            started = time.monotonic()
            # 先置位再入队：管理线程在轮询中可提前放弃网络解析，缩短关闭等待。
            self._shutdown_requested.set()
            self._resolve_pool.shutdown()
            self._queue.put(("shutdown",))
            self._thread.join(self._shutdown_timeout_s)
            exited = not self._thread.is_alive()
            with self._active_lock:
                remaining = len(self._active)
            elapsed = time.monotonic() - started
            if not exited:
                logger.critical(
                    "录制管理线程未在 %.1fs 内退出，remaining_active=%s",
                    self._shutdown_timeout_s,
                    remaining,
                )
            else:
                logger.info(
                    "录制服务已停止：remaining_active=%s 耗时=%.2fs",
                    remaining,
                    elapsed,
                )
            self._shutdown_report = RecordingShutdownReport(
                thread_exited=exited, remaining_active=remaining
            )
            # 关闭 Job 句柄：极端情况下仍有子进程存活时，系统会一并终止。
            if self._job is not None:
                self._job.close()
            return self._shutdown_report

    # ---------- 管理线程 ----------
    def _run(self) -> None:
        try:
            while True:
                try:
                    command = self._queue.get(timeout=self._poll_interval_s)
                except queue.Empty:
                    if self._shutdown_requested.is_set():
                        # 关闭已请求：不再轮询，立即回到队列处理 shutdown 命令。
                        continue
                    try:
                        self._poll_active()
                    except Exception:  # noqa: BLE001 - 轮询异常不得终止管理线程
                        logger.exception("录制轮询失败")
                    continue
                kind = command[0]
                try:
                    if kind == "start":
                        self._handle_start(command[1], command[2])
                    elif kind == "stop":
                        self._handle_stop(command[1])
                    elif kind == "poll":
                        self._poll_active()
                    elif kind == "shutdown":
                        self._stop_all()
                        break
                except Exception as e:  # noqa: BLE001 - 单条命令失败不终止管理线程
                    logger.exception("录制命令执行失败: %s", kind)
                    room_id = command[1] if len(command) > 1 else 0
                    self._emit_error(
                        int(room_id),
                        str(e),
                        phase="runtime_failed",
                        category="other",
                        retryable=False,
                    )
        finally:
            # 兜底：线程退出前不得留下仍在写的 FFmpeg 进程。
            self._stop_all()

    def _handle_start(self, room_id: int, stream_url: Optional[str]) -> None:
        if self._output_error:
            self._emit_error(
                room_id,
                f"录制输出目录不可用: {self._output_error}",
                phase="start_failed",
                category="output_dir",
                retryable=False,
            )
            return
        free = self._disk_below_threshold()
        if free is not None:
            self._emit_error(
                room_id,
                f"磁盘剩余空间不足：可用 {free:.0f} MB，"
                f"最低要求 {self._min_free_mb:.0f} MB，已阻止开始录制",
                phase="start_failed",
                category="disk",
                retryable=False,
            )
            return
        with self._active_lock:
            if room_id in self._active:
                duplicate = True
            else:
                duplicate = False
        if duplicate:
            self._emit_error(
                room_id,
                "该房间已在录制中",
                phase="start_failed",
                category="duplicate",
                retryable=False,
            )
            return
        if not stream_url:
            self._emit_error(
                room_id,
                "尚未解析到直播流地址，无法开始录制",
                phase="start_failed",
                category="network",
                retryable=True,
            )
            return

        room = self._db.get_room(room_id)
        if room is None:
            self._emit_error(
                room_id,
                f"房间不存在: {room_id}",
                phase="start_failed",
                category="other",
                retryable=False,
            )
            return

        output_path = self._allocate_output_path(room.web_rid, room.display_name)
        session_id: Optional[int] = None
        if self._session_id_provider is not None:
            try:
                session_id = self._session_id_provider(room_id)
            except Exception:  # noqa: BLE001 - 关联失败不应阻止录制
                logger.warning(
                    "获取监控 Session 失败 room_id=%s", room_id, exc_info=True
                )
        try:
            recording_id = self._db.start_recording(
                room_id, str(output_path), session_id=session_id
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("创建录制记录失败 room_id=%s", room_id)
            self._emit_error(
                room_id,
                f"创建录制记录失败: {e}",
                phase="start_failed",
                category="database",
                retryable=False,
            )
            return

        self._notify_cover_snapshot(recording_id, room_id)
        command = self._command_builder(
            self._ffmpeg_path, stream_url, output_path
        )
        process = FFmpegProcess(
            command,
            stop_grace_s=self._stop_grace_s,
            job=self._job,
            diagnostics_dir=self._diagnostics_dir,
        )
        try:
            process.start()
        except OSError as e:
            logger.error("FFmpeg 启动失败 room_id=%s: %s", room_id, e)
            self._db.finish_recording(
                recording_id, RecordingStatus.FAILED.value, 0
            )
            self._emit_error(
                room_id,
                f"FFmpeg 启动失败: {e}",
                phase="start_failed",
                category="process",
                retryable=False,
            )
            return

        active = _ActiveRecording(
            room_id=room_id,
            recording_id=recording_id,
            file_path=output_path,
            process=process,
            web_rid=room.web_rid,
            display_name=room.display_name,
            last_size=0,
            last_growth_at=time.monotonic(),
            metrics=SegmentMetrics(now=time.monotonic()),
        )
        with self._active_lock:
            self._active[room_id] = active
        self._register_process(active)
        logger.info(
            "开始录制 room_id=%s recording_id=%s file=%s",
            room_id,
            recording_id,
            output_path,
        )
        self.recording_started.emit(
            room_id,
            {
                "recording_id": recording_id,
                "room_id": room_id,
                "file_path": str(output_path),
                "status": RecordingStatus.RECORDING.value,
                "file_size": 0,
                "error": "",
            },
        )

    @staticmethod
    def _unconfirmed_exit_error(report: FFmpegStopReport) -> str:
        """停止后仍无法确认进程退出时，不得把录制标记为成功。"""
        return "" if report.exited else "FFmpeg 未能确认退出，进程可能仍在写入"

    def _handle_stop(self, room_id: int) -> None:
        with self._active_lock:
            active = self._active.get(room_id)
        if active is None:
            logger.debug("停止录制请求被忽略：房间未在录制 room_id=%s", room_id)
            return
        if active.resolve_future is not None:
            active.resolve_future.cancel()
            active.resolve_future = None
            if active.resolve_kind == "reconnect":
                # 退避后的解析发生在两个分段之间，当前没有打开的录制记录。
                self._end_without_segment(
                    active,
                    "已手动停止（等待自动续录期间）",
                    failed=True,
                    user_requested=True,
                )
                return
            # clean_exit 确认期间原分段仍未收尾，必须继续走进程停止与
            # _close_segment，不能直接删除活动会话而留下 recording 记录。
        if active.process is None:
            # 正在等待自动续录：没有打开的录制分段，直接结束会话。
            self._end_without_segment(
                active,
                "已手动停止（等待自动续录期间）",
                failed=True,
                user_requested=True,
            )
            return
        report = active.process.stop()
        self._finalize(
            active,
            exit_code=report.exit_code,
            requested=True,
            error=self._unconfirmed_exit_error(report),
        )

    def _poll_active(self) -> None:
        with self._active_lock:
            actives = list(self._active.values())
        now = time.monotonic()
        low_space = self._disk_below_threshold()
        for active in actives:
            if self._shutdown_requested.is_set():
                # 关闭已请求：放弃后续房间的网络解析与续录，交由 shutdown 停止进程。
                logger.info(
                    "关闭已请求，停止后续续录处理 remaining=%s", len(actives)
                )
                break
            if active.finalize_pending:
                self._retry_pending_finalize(active, now)
                continue
            if active.resolve_future is not None:
                self._poll_stream_resolve(active)
                continue
            if active.process is None:
                self._poll_reconnect(active, now)
                continue
            exit_code = active.process.poll()
            if exit_code is not None:
                self._handle_exit(active, exit_code)
                continue
            if low_space is not None:
                logger.error(
                    "磁盘剩余空间不足（可用 %.0f MB），停止录制 room_id=%s",
                    low_space,
                    active.room_id,
                )
                report = active.process.stop()
                self._finalize(
                    active,
                    exit_code=report.exit_code,
                    requested=True,
                    error=(
                        f"磁盘剩余空间不足（可用 {low_space:.0f} MB）"
                        + (
                            ""
                            if report.exited
                            else "；FFmpeg 未能确认退出，进程可能仍在写入"
                        )
                    ),
                )
                continue
            size = file_size(active.file_path)
            if active.metrics is not None:
                active.metrics.observe(now, size)
            if size > active.last_size:
                active.last_size = size
                active.last_growth_at = now
                if active.recovered_pending:
                    # 只有在续录分段真正开始写入后才宣布恢复，避免"进程已起但无输出"的误报。
                    active.recovered_pending = False
                    self.recording_recovered.emit(
                        active.room_id,
                        {
                            "room_id": active.room_id,
                            "attempt": active.attempts,
                            "file_path": str(active.file_path),
                        },
                    )
                    logger.info(
                        "录制已恢复 room_id=%s attempt=%s file=%s",
                        active.room_id,
                        active.attempts,
                        active.file_path,
                    )
            elif (
                self._stall_timeout_s > 0
                and now - active.last_growth_at >= self._stall_timeout_s
            ):
                logger.error(
                    "录制输出长时间未增长，停止录制 room_id=%s file=%s",
                    active.room_id,
                    active.file_path,
                )
                report = active.process.stop()
                stalled = "输出文件长时间未增长"
                if not report.exited:
                    # 无法确认进程退出时不得续录，否则同一路径可能被两个进程写入。
                    self._finalize(
                        active,
                        exit_code=report.exit_code,
                        requested=True,
                        error=stalled + "；FFmpeg 未能确认退出，进程可能仍在写入",
                    )
                elif self._has_retry_budget(active):
                    # 长时间无数据多为网络中断：结束该分段并重新解析续录，
                    # 避免一次网络故障导致整场直播录制中止。
                    self._begin_reconnect(
                        active, report.exit_code, reason=stalled + "，正在自动续录"
                    )
                else:
                    self._finalize(
                        active,
                        exit_code=report.exit_code,
                        requested=True,
                        error=stalled,
                    )

    # ---------- 自动续录 ----------
    def _notify_cover_snapshot(self, recording_id: int, room_id: int) -> None:
        """异步通知封面快照器；任何异常都不得影响录制启动。"""
        provider = self._cover_snapshot_provider
        if provider is None:
            return
        try:
            provider(int(recording_id), int(room_id))
        except Exception:  # noqa: BLE001
            logger.warning(
                "请求历史封面快照失败 recording_id=%s room_id=%s",
                recording_id,
                room_id,
                exc_info=True,
            )

    def _has_retry_budget(self, active: _ActiveRecording) -> bool:
        return (
            self._stream_resolver is not None
            and self._reconnect_max_attempts > 0
            and active.attempts < self._reconnect_max_attempts
        )

    def _can_retry(self, active: _ActiveRecording, exit_code: Optional[int]) -> bool:
        """仅对非零异常退出且仍有重试预算的分段尝试续录。

        退出码 0 视为直播自然结束，不在此处续录；但退出码 0 也可能来自网络
        中断造成的提前 EOF，因此由 ``_clean_exit_outcome`` 重新解析后决定。
        """
        return self._has_retry_budget(active) and exit_code not in (0, None)

    def _retry_delay(self, attempt: int) -> float:
        index = min(max(1, attempt), len(self._reconnect_delays_s)) - 1
        return self._reconnect_delays_s[index]

    def _handle_exit(self, active: _ActiveRecording, exit_code: int) -> None:
        if exit_code == 0 and self._has_retry_budget(active):
            # 先异步确认直播是否仍在进行；future 完成后再执行原状态决策。
            self._begin_stream_resolve(active, kind="clean_exit", exit_code=0)
            return
        if self._can_retry(active, exit_code):
            self._begin_reconnect(active, exit_code)
            return
        error = ""
        if (
            self._stream_resolver is not None
            and self._reconnect_max_attempts > 0
            and exit_code != 0
            and active.attempts > 0
        ):
            error = (
                f"FFmpeg 退出码 {exit_code}，"
                f"自动续录失败（已尝试 {active.attempts} 次）"
            )
        self._finalize(active, exit_code=exit_code, requested=False, error=error)

    def _finish_clean_exit(self, active: _ActiveRecording, exit_code: int) -> None:
        """处理异步直播确认结果；语义与原同步决策保持一致。"""
        refresh = self._take_resolve_result(active)
        if refresh is None:
            return
        if refresh.live is True and refresh.stream_url:
            logger.warning(
                "FFmpeg 正常退出但直播仍在进行，按网络中断续录 room_id=%s",
                active.room_id,
            )
            active.pending_stream_url = refresh.stream_url
            self._begin_reconnect(active, exit_code)
            return
        if refresh.live is not False:
            logger.warning(
                "FFmpeg 正常退出但无法确认直播状态，按网络异常重试 room_id=%s",
                active.room_id,
            )
            self._begin_reconnect(
                active, exit_code, reason="无法确认直播状态（网络异常），正在自动续录"
            )
            return
        self._finalize(active, exit_code=exit_code, requested=False)

    def _begin_reconnect(
        self, active: _ActiveRecording, exit_code: Optional[int], *, reason: str = ""
    ) -> None:
        """结束当前分段并安排在退避后重新解析、续录。"""
        logger.warning(
            "录制异常退出，准备自动续录 room_id=%s exit=%s attempts=%s/%s",
            active.room_id,
            exit_code,
            active.attempts + 1,
            self._reconnect_max_attempts,
        )
        message = reason or f"FFmpeg 退出码 {exit_code}，正在自动续录"
        self._close_segment(
            active,
            exit_code=exit_code,
            requested=False,
            error=message,
            will_retry=True,
        )
        active.process = None
        active.attempts += 1
        delay = self._retry_delay(active.attempts)
        active.next_retry_at = time.monotonic() + delay
        self.recording_reconnecting.emit(
            active.room_id,
            {
                "room_id": active.room_id,
                "attempt": active.attempts,
                "max_attempts": self._reconnect_max_attempts,
                "delay_s": delay,
                "exit_code": exit_code,
                "error": reason or f"FFmpeg 退出码 {exit_code}",
            },
        )

    def _poll_reconnect(self, active: _ActiveRecording, now: float) -> None:
        if active.next_retry_at is None or now < active.next_retry_at:
            return
        active.next_retry_at = None

        room = self._db.get_room(active.room_id)
        if room is None:
            self._end_without_segment(
                active, "房间已删除，停止自动续录", failed=True, category="other"
            )
            return
        low_space = self._disk_below_threshold()
        if low_space is not None:
            self._end_without_segment(
                active,
                f"磁盘剩余空间不足（可用 {low_space:.0f} MB），停止自动续录",
                failed=True,
                category="disk",
            )
            return

        if active.pending_stream_url:
            # 退出码 0 的提前结束已确认直播仍在，直接使用刚解析到的地址。
            stream_url = active.pending_stream_url
            active.pending_stream_url = None
            self._start_segment(active, room, stream_url)
            return

        self._begin_stream_resolve(active, kind="reconnect")

    def _begin_stream_resolve(
        self, active: _ActiveRecording, *, kind: str, exit_code: Optional[int] = None
    ) -> None:
        assert self._stream_resolver is not None
        if self._shutdown_requested.is_set():
            return
        try:
            future = self._resolve_pool.submit(
                self._stream_resolver, active.web_rid
            )
        except RuntimeError as e:
            future = Future()
            future.set_exception(e)
        active.resolve_future = future
        active.resolve_kind = kind
        active.resolve_exit_code = exit_code

    def _poll_stream_resolve(self, active: _ActiveRecording) -> None:
        future = active.resolve_future
        if future is None or not future.done():
            return
        if self._active.get(active.room_id) is not active:
            return
        if active.resolve_kind == "clean_exit":
            self._finish_clean_exit(
                active, active.resolve_exit_code or 0
            )
        else:
            self._finish_reconnect_resolve(active)

    def _take_resolve_result(self, active: _ActiveRecording) -> Optional[StreamRefresh]:
        future = active.resolve_future
        active.resolve_future = None
        active.resolve_kind = ""
        active.resolve_exit_code = None
        if future is None:
            return None
        if future.cancelled():
            return StreamRefresh(live=None, error="续录解析已取消")
        try:
            result = future.result()
        except Exception as e:  # noqa: BLE001 - 解析异常按一次失败尝试处理
            logger.warning(
                "自动续录重新解析失败 room_id=%s: %s", active.room_id, e
            )
            return StreamRefresh(live=None, error=str(e))
        return result

    def _finish_reconnect_resolve(self, active: _ActiveRecording) -> None:
        refresh = self._take_resolve_result(active)
        if refresh is None:
            return
        if refresh.live is False:
            logger.info(
                "重新解析确认直播已结束，停止自动续录 room_id=%s", active.room_id
            )
            self._end_without_segment(
                active, "直播已结束，未继续录制", failed=False
            )
            return
        if refresh.live is not True or not refresh.stream_url:
            self._after_failed_attempt(
                active, refresh.error or "重新解析未获得可用直播流地址"
            )
            return
        # 解析在后台执行期间房间可能被删除，磁盘状态也可能变化。
        room = self._db.get_room(active.room_id)
        if room is None:
            self._end_without_segment(
                active, "房间已删除，停止自动续录", failed=True, category="other"
            )
            return
        low_space = self._disk_below_threshold()
        if low_space is not None:
            self._end_without_segment(
                active,
                f"磁盘剩余空间不足（可用 {low_space:.0f} MB），停止自动续录",
                failed=True,
                category="disk",
            )
            return
        self._start_segment(active, room, refresh.stream_url)

    def _start_segment(self, active: _ActiveRecording, room, stream_url: str) -> None:
        """为续录创建新的输出文件与录制记录，并启动 FFmpeg。"""
        output_path = self._allocate_output_path(room.web_rid, room.display_name)
        session_id: Optional[int] = None
        if self._session_id_provider is not None:
            try:
                session_id = self._session_id_provider(active.room_id)
            except Exception:  # noqa: BLE001 - 关联失败不应阻止续录
                logger.warning(
                    "获取监控 Session 失败 room_id=%s", active.room_id, exc_info=True
                )
        try:
            recording_id = self._db.start_recording(
                active.room_id, str(output_path), session_id=session_id
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("创建续录记录失败 room_id=%s", active.room_id)
            self._after_failed_attempt(active, f"创建录制记录失败: {e}")
            return

        self._notify_cover_snapshot(recording_id, active.room_id)
        try:
            command = self._command_builder(self._ffmpeg_path, stream_url, output_path)
            process = FFmpegProcess(
                command,
                stop_grace_s=self._stop_grace_s,
                job=self._job,
                diagnostics_dir=self._diagnostics_dir,
            )
            process.start()
        except (OSError, ValueError) as e:
            logger.error("续录 FFmpeg 启动失败 room_id=%s: %s", active.room_id, e)
            try:
                self._db.finish_recording(
                    recording_id, RecordingStatus.FAILED.value, 0
                )
            except Exception:  # noqa: BLE001
                logger.exception("更新续录失败记录失败 recording_id=%s", recording_id)
            self._after_failed_attempt(active, f"FFmpeg 启动失败: {e}")
            return

        active.recording_id = recording_id
        active.file_path = output_path
        active.process = process
        active.web_rid = room.web_rid
        active.display_name = room.display_name
        active.last_size = 0
        active.last_growth_at = time.monotonic()
        if active.metrics is None:
            active.metrics = SegmentMetrics(now=time.monotonic())
        else:
            active.metrics.reset_segment(time.monotonic())
        active.recovered_pending = True
        self._register_process(active)
        logger.info(
            "自动续录已启动 room_id=%s attempt=%s recording_id=%s file=%s",
            active.room_id,
            active.attempts,
            recording_id,
            output_path,
        )
        self.recording_started.emit(
            active.room_id,
            {
                "recording_id": recording_id,
                "room_id": active.room_id,
                "file_path": str(output_path),
                "status": RecordingStatus.RECORDING.value,
                "file_size": 0,
                "error": "",
                "resumed": True,
                "attempt": active.attempts,
            },
        )

    def _after_failed_attempt(self, active: _ActiveRecording, reason: str) -> None:
        if active.attempts >= self._reconnect_max_attempts:
            logger.error(
                "自动续录失败，停止录制 room_id=%s attempts=%s reason=%s",
                active.room_id,
                active.attempts,
                reason,
            )
            self._end_without_segment(
                active,
                f"自动续录失败：{reason}（已尝试 {active.attempts} 次）",
                failed=True,
                category="network",
            )
            return
        active.attempts += 1
        delay = self._retry_delay(active.attempts)
        active.next_retry_at = time.monotonic() + delay
        logger.warning(
            "自动续录尝试失败，将重试 room_id=%s attempts=%s/%s reason=%s",
            active.room_id,
            active.attempts,
            self._reconnect_max_attempts,
            reason,
        )
        self.recording_reconnecting.emit(
            active.room_id,
            {
                "room_id": active.room_id,
                "attempt": active.attempts,
                "max_attempts": self._reconnect_max_attempts,
                "delay_s": delay,
                "exit_code": None,
                "error": reason,
            },
        )

    def _end_without_segment(
        self,
        active: _ActiveRecording,
        message: str,
        *,
        failed: bool,
        category: str = "other",
        user_requested: bool = False,
    ) -> None:
        """结束没有打开分段的录制会话（重试等待中放弃或手动停止）。"""
        if not self._drop_active(active):
            return
        status = RecordingStatus.FAILED if failed else RecordingStatus.COMPLETED
        if failed:
            logger.error("录制会话结束 room_id=%s: %s", active.room_id, message)
            if not user_requested:
                self._emit_error(
                    active.room_id,
                    message,
                    phase="session_failed",
                    category=category,
                    retryable=False,
                )
        else:
            logger.info("录制会话结束 room_id=%s: %s", active.room_id, message)
        self.recording_finished.emit(
            active.room_id,
            {
                # 会话级事件：没有分段产出，不携带分段字段。
                "scope": "session",
                "recording_id": None,
                "room_id": active.room_id,
                "file_path": "",
                "status": status.value,
                "file_size": None,
                "error": message if failed else "",
                "requested": user_requested,
            },
        )

    def _drop_active(self, active: _ActiveRecording) -> bool:
        with self._active_lock:
            if self._active.get(active.room_id) is not active:
                return False
            self._active.pop(active.room_id, None)
            return True

    def _retry_pending_finalize(self, active: _ActiveRecording, now: float) -> None:
        if now < active.next_finalize_retry_at:
            return
        self._complete_finalize(
            active,
            exit_code=active.finalize_exit_code,
            requested=active.finalize_requested,
            error=active.finalize_error,
            status_value=active.finalize_status,
            size=active.finalize_size,
            remove_active=True,
        )

    def _close_segment(
        self,
        active: _ActiveRecording,
        *,
        exit_code: Optional[int],
        requested: bool,
        error: str = "",
        will_retry: bool = False,
        remove_active: bool = False,
    ) -> None:
        """结束一个录制分段：更新数据库并发出 recording_finished。

        最终收尾时 ``remove_active=True``。活动会话必须保留到数据库终态写入
        和进程登记清理之后，避免 ``is_recording()`` 已为 False、历史记录却仍
        是 recording 的可观察竞态。自动续录分段不传该参数，会话继续保留。
        """
        size = file_size(active.file_path)
        active.session_bytes += max(0, size)
        active.session_segments += 1
        status = RecordingStatus.COMPLETED
        if error:
            status = RecordingStatus.FAILED
        elif exit_code not in (0, None):
            status = RecordingStatus.FAILED
            error = f"FFmpeg 退出码 {exit_code}"
        elif size <= 0:
            status = RecordingStatus.FAILED
            error = "输出文件为空"

        if status == RecordingStatus.FAILED:
            logger.error(
                "录制失败 room_id=%s recording_id=%s file=%s exit=%s reason=%s",
                active.room_id,
                active.recording_id,
                active.file_path,
                exit_code,
                error or "未知原因",
            )
            if active.process is not None:
                tail = active.process.stderr_tail()
                if tail:
                    logger.warning(
                        "FFmpeg 诊断输出 room_id=%s:\n%s", active.room_id, tail
                    )
        else:
            logger.info(
                "录制完成 room_id=%s recording_id=%s file=%s size=%s requested=%s",
                active.room_id,
                active.recording_id,
                active.file_path,
                size,
                requested,
            )

        self._complete_finalize(
            active,
            exit_code=exit_code,
            requested=requested,
            error=error,
            status_value=status.value,
            size=size,
            will_retry=will_retry,
            remove_active=remove_active,
        )

    def _complete_finalize(
        self,
        active: _ActiveRecording,
        *,
        exit_code: Optional[int],
        requested: bool,
        error: str,
        status_value: str,
        size: int,
        will_retry: bool = False,
        remove_active: bool,
        emit_snapshot: bool = True,
    ) -> None:
        """提交历史终态；失败时保留 active，等待下一轮重试。"""
        try:
            updated = self._db.finish_recording(
                active.recording_id, status_value, size
            )
            if not updated:
                logger.warning(
                    "录制记录已不是 recording，跳过更新 recording_id=%s",
                    active.recording_id,
                )
        except Exception as e:  # noqa: BLE001 - 保留会话并允许后续重试
            logger.exception("更新录制记录失败 recording_id=%s", active.recording_id)
            if remove_active and not active.finalize_pending:
                self._emit_error(
                    active.room_id,
                    f"更新录制记录失败，将在后台重试: {e}",
                    phase="db_failed",
                    category="database",
                    retryable=True,
                )
            if remove_active:
                active.finalize_pending = True
                active.finalize_exit_code = exit_code
                active.finalize_requested = requested
                active.finalize_error = error
                active.finalize_status = status_value
                active.finalize_size = size
                active.next_finalize_retry_at = time.monotonic() + 2.0
            return

        active.finalize_pending = False
        self._unregister_process(active.recording_id)
        if active.process is not None:
            active.process.close_streams()
        if remove_active:
            # 必须先提交终态并清理登记，再发布“不再活动”的状态。
            self._drop_active(active)
        if not emit_snapshot:
            return
        self.recording_finished.emit(
            active.room_id,
            {
                # 分段级事件：file_path/file_size 为该分段的真实值。
                "scope": "segment",
                "recording_id": active.recording_id,
                "room_id": active.room_id,
                "file_path": str(active.file_path),
                "status": status_value,
                "file_size": size,
                "error": error,
                "requested": requested,
                "will_retry": will_retry,
            },
        )

    def _finalize(
        self,
        active: _ActiveRecording,
        *,
        exit_code: Optional[int],
        requested: bool,
        error: str = "",
    ) -> None:
        with self._active_lock:
            if self._active.get(active.room_id) is not active:
                return
        self._close_segment(
            active,
            exit_code=exit_code,
            requested=requested,
            error=error,
            remove_active=True,
        )

    def _stop_all(self) -> None:
        with self._active_lock:
            actives = list(self._active.values())
        if not actives:
            return
        started = time.monotonic()
        logger.info("开始停止全部录制 room_count=%s", len(actives))
        for active in actives:
            room_started = time.monotonic()
            if active.finalize_pending:
                # 进程已停止；关闭时再尝试一次终态写入。若数据库仍不可用，
                # 不无限阻塞退出，遗留 recording 由下次启动恢复。
                self._complete_finalize(
                    active,
                    exit_code=active.finalize_exit_code,
                    requested=True,
                    error=active.finalize_error,
                    status_value=active.finalize_status,
                    size=active.finalize_size,
                    remove_active=True,
                )
                if active.finalize_pending:
                    logger.error(
                        "关闭时录制终态仍未写入，等待启动恢复 room_id=%s recording_id=%s",
                        active.room_id,
                        active.recording_id,
                    )
                    self._drop_active(active)
                continue
            if active.process is None:
                # 关闭时取消等待中的续录，不伪造新的录制分段。
                if active.resolve_future is not None:
                    active.resolve_future.cancel()
                    active.resolve_future = None
                self._drop_active(active)
                logger.info(
                    "已取消等待续录 room_id=%s 耗时=%.2fs",
                    active.room_id,
                    time.monotonic() - room_started,
                )
                continue
            report = active.process.stop()
            self._finalize(
                active,
                exit_code=report.exit_code,
                requested=True,
                error=self._unconfirmed_exit_error(report),
            )
            if active.finalize_pending:
                logger.error(
                    "关闭时录制历史暂不能提交，已停止进程；等待启动恢复 "
                    "room_id=%s recording_id=%s",
                    active.room_id,
                    active.recording_id,
                )
                self._drop_active(active)
            logger.info(
                "停止录制完成 room_id=%s graceful=%s terminated=%s killed=%s "
                "exited=%s 耗时=%.2fs",
                active.room_id,
                report.graceful,
                report.terminated,
                report.killed,
                report.exited,
                time.monotonic() - room_started,
            )
        logger.info(
            "全部录制已停止 room_count=%s 耗时=%.2fs",
            len(actives),
            time.monotonic() - started,
        )

    def _allocate_output_path(self, web_rid: str, display_name: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique = uuid.uuid4().hex[:6]
        name = (
            f"{_safe_component(display_name or web_rid)}_"
            f"{_safe_component(web_rid)}_{stamp}_{unique}.ts"
        )
        return self._output_dir / name

    def _emit_error(
        self,
        room_id: int,
        message: str,
        *,
        phase: str = "runtime_failed",
        category: str = "other",
        retryable: bool = False,
    ) -> None:
        logger.warning(
            "录制错误 room_id=%s phase=%s category=%s: %s",
            room_id,
            phase,
            category,
            message,
        )
        payload = {
            "room_id": room_id,
            "phase": phase,
            "category": category,
            "retryable": retryable,
            "message": message,
        }
        # 先发兼容信号，再发结构化信号；两者都只做内存派发，不阻塞录制线程。
        self.recording_error.emit(room_id, message)
        self.recording_error_info.emit(room_id, payload)
