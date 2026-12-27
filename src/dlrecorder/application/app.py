"""应用生命周期管理。

负责组装配置、数据库、解析器、监控服务、录制服务与主窗口。
"""
from __future__ import annotations

import http.cookiejar
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from .. import __version__
from ..domain.archive_rules import ArchiveSettings
from ..domain.states import ParseResult
from ..douyin.adapter import DouyinParseAdapter
from ..douyin.engine.parser import EngineDouyinParser
from ..douyin.parser import DouyinParser, MockParser, RealDouyinParser
from .cover_service import CoverService
from ..infrastructure.backup import apply_pending_restore
from ..infrastructure.config import AppConfig, resolve_base_dir
from ..infrastructure.db import Database
from ..infrastructure.http_client import HttpClient, UrllibHttpClient
from ..infrastructure.logging_config import setup_logging
from ..infrastructure.disk import free_space_mb
from ..infrastructure.media_probe import MediaProber
from ..infrastructure.process_registry import ProcessRegistry
from ..infrastructure.proxy import ProxySettings
from ..presentation.main_window import MainWindow
from ..presentation.theme import ThemeManager, install_chinese_translations
from .archive_service import ArchiveService
from .media_probe_service import MediaProbeService
from .monitor_service import MonitorService
from .postprocess_service import PostProcessService
from .recording_service import RecordingService, StreamRefresh
from .rule_engine import RuleActions, RuleEngine
from .settings_service import AppSettings, SettingsService

logger = logging.getLogger(__name__)

AUTO_RECORD_SETTING = "recording.auto_start"
# 连续确认下播次数：单次离线解析或短暂断流不立即停止录制。
OFFLINE_CONFIRM_POLLS = 2
# 自动录制启动失败后的指数退避上限（秒）。
AUTO_RECORD_RETRY_DELAYS = (2.0, 5.0, 10.0, 20.0, 30.0)
# 监控任务监督周期（毫秒）：仅重启未暂停但意外退出的自动监控任务。
MONITOR_SUPERVISOR_INTERVAL_MS = 10_000


def _default_base_dir() -> Path:
    """确定数据目录的基准路径。

    - ``DLR_DATA_DIR`` 显式指定时优先使用（自动化验收/测试用于隔离数据）。
    - 打包运行时使用可执行文件所在目录，避免从不同工作目录启动时在别处
      生成新的空数据库，导致用户看不到自己的房间与历史。
    - 源码运行保持当前工作目录；启动日志与设置界面会明示来源。
    """
    return resolve_base_dir()[0]


def _build_parser(
    *,
    quality: str = "UHD",
    cookie_provider: Optional[Callable[[], Optional[str]]] = None,
    proxy: Optional[ProxySettings] = None,
    http_client: Optional[HttpClient] = None,
) -> DouyinParser:
    """生产默认使用真实解析器；``DLR_PARSER=mock`` 仅用于开发/自动化验证。

    Mock 模式下可用 ``DLR_MOCK_STREAM_URL`` 指定本地媒体或本地测试流，
    用于不访问抖音的端到端录制验证。

    真实模式下主解析与回退解析共享同一个 HTTP 客户端（含 CookieJar）和
    同一份代理快照，避免回退分支意外退回匿名或直连。
    """
    if os.environ.get("DLR_PARSER", "real").strip().lower() == "mock":
        parser = MockParser()
        stream_url = os.environ.get("DLR_MOCK_STREAM_URL", "").strip()
        parser.set_default(ParseResult.SUCCESS, 2, stream_url or None)
        # 本地合成流允许使用文件路径，不做 URL 协议校验；状态契约仍然生效。
        return DouyinParseAdapter(parser, enforce_stream_url=False)
    # 匿名 Cookie 会话（ttwid 等）；用户 Cookie 由 CredentialStore 加密保存，
    # 每次解析时按需读取，不进入日志与配置表。
    # 主链路：上游引擎（web enter + a_bogus）；回退：公开直播页内嵌数据。
    proxy = proxy or ProxySettings.from_env()
    jar = http.cookiejar.CookieJar()
    client = http_client or UrllibHttpClient(proxy=proxy, cookie_jar=jar)
    legacy = RealDouyinParser(
        client, timeout_s=15.0, cookie_provider=cookie_provider
    )
    engine = EngineDouyinParser(
        quality=quality,
        timeout_s=10.0,
        fallback=legacy,
        cookie_provider=cookie_provider,
        http_client=client,
        proxy=proxy,
    )
    # 契约校验与重试/熔断在适配层完成，监控循环只接收分类结果。
    return DouyinParseAdapter(engine)


class Application:
    """应用装配与生命周期。"""

    def __init__(
        self,
        base_dir: Optional[Path] = None,
        *,
        recording_options: Optional[dict[str, Any]] = None,
    ) -> None:
        if base_dir is not None:
            base = Path(base_dir)
            source = "显式指定"
        else:
            base, source = resolve_base_dir()
        self.config = AppConfig.from_base_dir(base, source=source)
        setup_logging(self.config.log_dir)
        logger.info(
            "应用初始化，版本=%s，数据目录=%s（来源=%s）",
            __version__,
            self.config.data_dir,
            self.config.base_dir_source,
        )
        if source == "当前工作目录":
            logger.warning(
                "源码运行未设置 DLR_DATA_DIR，数据目录跟随当前工作目录；"
                "更换工作目录会读取不同数据目录"
            )

        # 恢复请求必须在打开数据库之前应用。
        restore = apply_pending_restore(self.config.data_dir)
        if restore is not None:
            logger.warning(
                "启动恢复结果: %s（安全副本=%s）", restore.message, restore.safety_copy
            )

        if QApplication.instance() is None:
            # 高 DPI：保留小数缩放比例，避免 125%/150% 下界面取整失真。
            QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
                Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
        self.qt_app = QApplication.instance() or QApplication([])
        self.qt_app.setApplicationName("抖音直播录制工具")
        install_chinese_translations(self.qt_app)

        self.db = Database(self.config.db_path)
        interrupted_count = self.db.interrupt_running_sessions()
        if interrupted_count:
            logger.info("已将 %s 个遗留 running Session 标记为 interrupted", interrupted_count)
        # 主题需在创建任何窗口前应用，避免启动时先闪一下默认样式。
        self.theme = ThemeManager(self.qt_app, self.db)
        self.settings = SettingsService(self.db, self.config)
        current = self.settings.load()
        logger.info("FFmpeg 路径: %s", current.ffmpeg_path)
        self.parser = _build_parser(
            quality=current.quality, cookie_provider=self.settings.load_cookie
        )
        logger.info("解析器: %s，清晰度=%s", type(self.parser).__name__, current.quality)
        self._auto_record = self.db.get_setting(AUTO_RECORD_SETTING, "1") == "1"
        self.service = MonitorService(
            self.db,
            self.parser,
            monitor_interval_s=current.monitor_interval_s,
            auto_start_monitors=False,
            default_auto_monitor=current.auto_monitor_default,
            default_auto_record=self._auto_record,
        )
        self.service.load_rooms()

        options = dict(recording_options or {})
        options.setdefault("output_dir", current.recordings_dir)
        # FFmpeg stderr 脱敏后落盘到日志目录，便于排查失败原因且不泄露流签名。
        options.setdefault("diagnostics_dir", self.config.log_dir)
        options.setdefault("ffmpeg_path", current.ffmpeg_path)
        options.setdefault("min_free_mb", float(current.min_free_mb))
        options.setdefault("session_id_provider", self.service.get_session_id)
        options.setdefault("stream_resolver", self._refresh_stream)
        # 进程登记表用于识别并清理异常退出遗留的 FFmpeg 子进程。
        self.process_registry = ProcessRegistry(
            self.config.data_dir / "runtime" / "ffmpeg_processes.json"
        )
        # 直播封面 / 头像缓存与历史封面快照（独立后台线程池，不阻塞监控/录制）。
        self.covers = CoverService(self.config.data_dir)
        options.setdefault("cover_snapshot_provider", self._snapshot_recording_cover)
        self.recording = RecordingService(self.db, **options)
        self._current_settings = current
        self.archive = ArchiveService(
            self.db,
            settings_provider=self._archive_settings,
            delete_source_guard=self._archive_delete_allowed,
        )
        self.archive.recover_pending()
        self.media = MediaProbeService(
            self.db,
            thumbnails_dir=self.config.data_dir / "thumbnails",
            prober_factory=self._build_prober,
        )
        self.media.enqueue_pending()
        self.postprocess = PostProcessService(
            self.db,
            ffmpeg_path=current.ffmpeg_path,
            diagnostics_dir=self.config.log_dir,
            free_space_provider=free_space_mb,
        )
        self.postprocess.recover_pending()
        self._auto_pending: set[int] = set()
        # 用户手动停止过录制的房间：在下一次确认下播或再次手动开始前不再自动启动。
        self._auto_suppressed: set[int] = set()
        # 离线确认计数、自动启动失败退避与监控任务监督状态。
        self._offline_streak: dict[int, int] = {}
        self._auto_failures: dict[int, int] = {}
        self._auto_retry_at: dict[int, float] = {}
        self._supervisor_retry_at: dict[int, float] = {}
        self._supervisor_failures: dict[int, int] = {}
        self._monitor_timer: Optional[QTimer] = None
        # 规则引擎最近一次启动请求的时间，避免异步启动期间重复请求。
        self._rule_requested: dict[tuple[str, int], float] = {}
        self._shutdown_done = False
        self._connect_recording()

        self.main_window = MainWindow(
            self.service,
            self.recording,
            auto_record=self._auto_record,
            settings_service=self.settings,
            database=self.db,
            on_settings_applied=self._apply_settings,
            theme_manager=self.theme,
            log_dir=self.config.log_dir,
            media_service=self.media,
            postprocess_service=self.postprocess,
            cover_service=self.covers,
            data_dir=self.config.data_dir,
        )
        self.main_window.auto_record_toggled.connect(self._set_auto_record)
        self.main_window.recording_stop_requested.connect(
            self._on_manual_stop_requested
        )
        self.rules = RuleEngine(self.db, self._build_rule_actions())
        if self.main_window.automation_page is not None:
            self.rules.rule_run_recorded.connect(
                self.main_window.automation_page.on_run_recorded
            )
        self.rules.start()
        self._start_auto_monitors()
        self._start_monitor_supervisor()
        sync_ui = getattr(self.main_window, "_sync_all_room_monitor_ui", None)
        if callable(sync_ui):
            QTimer.singleShot(200, sync_ui)

    # ------------------------------------------------------------------
    # 自动监控恢复与监督
    # ------------------------------------------------------------------
    def _start_auto_monitors(self) -> None:
        started = 0
        for room_id in self.service.auto_monitor_room_ids():
            try:
                self.service.start_monitor(room_id, persist=False)
                started += 1
            except Exception:  # noqa: BLE001 - 单个主播恢复失败不影响其他主播
                logger.exception("启动自动监控失败 room_id=%s", room_id)
        if started:
            logger.info("已自动恢复 %s 位主播的监控", started)

    def _start_monitor_supervisor(self) -> None:
        timer = QTimer(self.qt_app)
        timer.setInterval(MONITOR_SUPERVISOR_INTERVAL_MS)
        timer.timeout.connect(self._supervise_monitors)
        timer.start()
        self._monitor_timer = timer

    def _supervise_monitors(self) -> None:
        """恢复意外退出且未被用户暂停的自动监控任务（带退避，不无限快速重启）。"""
        if self._shutdown_done:
            return
        now = time.monotonic()
        for room_id in self.service.auto_monitor_room_ids():
            if self.service.is_monitoring(room_id):
                self._supervisor_failures.pop(room_id, None)
                self._supervisor_retry_at.pop(room_id, None)
                continue
            if now < self._supervisor_retry_at.get(room_id, 0.0):
                continue
            failures = self._supervisor_failures.get(room_id, 0) + 1
            self._supervisor_failures[room_id] = failures
            delay = AUTO_RECORD_RETRY_DELAYS[
                min(failures - 1, len(AUTO_RECORD_RETRY_DELAYS) - 1)
            ]
            self._supervisor_retry_at[room_id] = now + max(
                delay, MONITOR_SUPERVISOR_INTERVAL_MS / 1000.0
            )
            try:
                self.service.start_monitor(room_id, persist=False)
                logger.warning(
                    "监控任务意外停止，已自动恢复 room_id=%s 第 %s 次",
                    room_id,
                    failures,
                )
            except Exception:  # noqa: BLE001
                logger.exception("监督恢复监控失败 room_id=%s", room_id)

    def _snapshot_recording_cover(self, recording_id: int, room_id: int) -> None:
        """录制线程在创建 recording 行后调用：仅入队快照任务，不阻塞录制。"""
        self.covers.snapshot_for_recording(recording_id, room_id)

    def _refresh_stream(self, web_rid: str) -> StreamRefresh:
        """重新解析房间，供录制中断后的自动续录使用（在录制线程中同步调用）。"""
        try:
            detail = self.parser.fetch_and_parse_detail(web_rid)
        except Exception as e:  # noqa: BLE001 - 解析失败只影响本轮续录
            logger.exception("自动续录重新解析失败 web_rid=%s", web_rid)
            return StreamRefresh(live=None, error=str(e))
        if detail.result != ParseResult.SUCCESS:
            return StreamRefresh(live=None, error=f"解析失败: {detail.result}")
        if detail.status == 4:
            return StreamRefresh(live=False, error="直播已结束")
        if detail.stream_url:
            return StreamRefresh(live=True, stream_url=detail.stream_url)
        if detail.status == 2:
            return StreamRefresh(live=None, error="直播中但未取得流地址")
        return StreamRefresh(live=None, error="未能确认直播状态")

    def _connect_recording(self) -> None:
        self.service.room_state_updated.connect(self._on_room_state_updated)
        self.service.task_stopped.connect(self._on_task_stopped)
        self.service.room_removed.connect(self._on_room_removed)
        self.recording.recording_started.connect(self._on_recording_started)
        self.recording.recording_finished.connect(self._on_recording_finished)
        self.recording.recording_error.connect(self._on_recording_error)
        if self._auto_record:
            logger.info("自动录制已启用")

    def _on_room_state_updated(self, room_id: int, snapshot: dict) -> None:
        """确认开播自动录制、确认下播自动停止；网络/接口异常不会推进下播判断。"""
        confirmed = snapshot.get("last_confirmed_room_state")
        if confirmed == "OFFLINE_CONFIRMED":
            # 首次离线即解除手动停止抑制（下一次开播可自动录制），
            # 但只有连续多次确认下播才真正停止录制，避免短暂离线误停。
            self._auto_suppressed.discard(room_id)
            self._auto_retry_at.pop(room_id, None)
            self._auto_failures.pop(room_id, None)
            streak = self._offline_streak.get(room_id, 0) + 1
            self._offline_streak[room_id] = streak
            if streak < OFFLINE_CONFIRM_POLLS:
                if self.recording.is_recording(room_id):
                    logger.info(
                        "房间 %s 检测到可能下播（%s/%s），等待再次确认",
                        room_id,
                        streak,
                        OFFLINE_CONFIRM_POLLS,
                    )
                return
            self._offline_streak.pop(room_id, None)
            if self.recording.is_recording(room_id):
                logger.info("房间 %s 已连续确认下播，自动停止录制", room_id)
                self.recording.stop_recording(room_id)
            return
        if confirmed != "LIVE":
            self._offline_streak.pop(room_id, None)
            return
        self._offline_streak.pop(room_id, None)
        if not self._auto_record:
            return
        room = self.service.get_room(room_id)
        if room is not None and not room.auto_record:
            return
        if room_id in self._auto_suppressed:
            return
        if room_id in self._auto_pending or self.recording.is_recording(room_id):
            return
        now = time.monotonic()
        if now < self._auto_retry_at.get(room_id, 0.0):
            return
        stream_url = snapshot.get("last_stream_url") or self.service.get_stream_url(room_id)
        if not stream_url:
            return
        self._auto_pending.add(room_id)
        self.recording.start_recording(room_id, stream_url)

    def _schedule_auto_retry(self, room_id: int) -> None:
        """自动启动失败后的有限退避，避免每个监控周期立即重复拉起 FFmpeg。"""
        failures = self._auto_failures.get(room_id, 0) + 1
        self._auto_failures[room_id] = failures
        delay = AUTO_RECORD_RETRY_DELAYS[
            min(failures - 1, len(AUTO_RECORD_RETRY_DELAYS) - 1)
        ]
        self._auto_retry_at[room_id] = time.monotonic() + delay
        logger.warning(
            "自动录制启动/运行失败 room_id=%s 第 %s 次，%.0f 秒后允许重试",
            room_id,
            failures,
            delay,
        )

    def _on_manual_stop_requested(self, room_id: int) -> None:
        """用户主动停止录制：抑制该房间的自动录制，直到下播或再次手动开始。"""
        self._auto_suppressed.add(room_id)
        logger.info("房间 %s 已手动停止录制，自动录制暂停", room_id)

    def _on_task_stopped(self, room_id: int) -> None:
        if self.recording.is_recording(room_id):
            self.recording.stop_recording(room_id)

    def _on_room_removed(self, room_id: int) -> None:
        self._auto_suppressed.discard(room_id)
        self._offline_streak.pop(room_id, None)
        self._auto_failures.pop(room_id, None)
        self._auto_retry_at.pop(room_id, None)
        self._supervisor_retry_at.pop(room_id, None)
        self._supervisor_failures.pop(room_id, None)
        if self.recording.is_recording(room_id):
            self.recording.stop_recording(room_id)

    def _on_recording_started(self, room_id: int, snapshot: dict) -> None:
        # 能启动即说明是用户手动开始（自动启动已被抑制），解除抑制。
        self._auto_suppressed.discard(room_id)
        self._auto_pending.discard(room_id)

    def _on_recording_finished(self, room_id: int, snapshot: dict) -> None:
        self._auto_pending.discard(room_id)
        status = str(snapshot.get("status") or "")
        if status == "completed" and not snapshot.get("will_retry"):
            self._auto_failures.pop(room_id, None)
            self._auto_retry_at.pop(room_id, None)
        elif status == "failed" and not snapshot.get("will_retry"):
            self._schedule_auto_retry(room_id)
        recording_id = snapshot.get("recording_id")
        completed = (
            status == "completed"
            and not snapshot.get("will_retry")
            and recording_id is not None
        )
        if completed:
            # 元数据提取与归档互不依赖；探测会回退到归档副本。
            self.media.enqueue(int(recording_id))
            # 无损转封装只读取已完成的原始文件，保留源文件；失败不影响录制状态。
            if self._current_settings.postprocess_enabled:
                self.postprocess.enqueue(int(recording_id), trigger="auto")
            rules = getattr(self, "rules", None)
            if rules is not None:
                rules.on_recording_finished(
                    int(recording_id), room_id, "completed"
                )
            decision = (
                rules.archive_decision(room_id) if rules is not None else None
            )
            should_archive = (
                self._current_settings.archive_enabled
                if decision is None
                else decision
            )
            if should_archive:
                self.archive.enqueue(int(recording_id))

    def _build_prober(self) -> MediaProber:
        return MediaProber(ffmpeg_path=self._current_settings.ffmpeg_path)

    # ---------- 自动化规则 ----------
    def _build_rule_actions(self) -> RuleActions:
        return RuleActions(
            is_monitoring=self.service.is_monitoring,
            start_monitor=self._rule_start_monitor,
            stop_monitor=self._rule_stop_monitor,
            is_recording=self.recording.is_recording,
            start_recording=self._rule_start_recording,
            stop_recording=self._rule_stop_recording,
            has_stream=lambda room_id: bool(self.service.get_stream_url(room_id)),
            notify=self._rule_notify,
            free_space_mb=lambda: free_space_mb(self.recording.output_dir),
        )

    def _rule_start_monitor(self, room_id: int) -> bool:
        key = ("monitor", room_id)
        now = time.monotonic()
        if self.service.is_monitoring(room_id):
            self._rule_requested.pop(key, None)
            return True
        if now - self._rule_requested.get(key, 0.0) < 30:
            return True
        try:
            self.service.start_monitor(room_id)
        except Exception:  # noqa: BLE001 - 规则执行失败由引擎记录
            logger.exception("规则启动监控失败 room_id=%s", room_id)
            return False
        self._rule_requested[key] = now
        return True

    def _rule_stop_monitor(self, room_id: int) -> bool:
        self._rule_requested.pop(("monitor", room_id), None)
        try:
            self.service.stop_monitor(room_id)
        except Exception:  # noqa: BLE001
            logger.exception("规则停止监控失败 room_id=%s", room_id)
            return False
        return True

    def _rule_start_recording(self, room_id: int) -> bool:
        key = ("recording", room_id)
        now = time.monotonic()
        if self.recording.is_recording(room_id):
            self._rule_requested.pop(key, None)
            return True
        if now - self._rule_requested.get(key, 0.0) < 60:
            return True
        stream_url = self.service.get_stream_url(room_id)
        if not stream_url:
            return False
        try:
            self.recording.start_recording(room_id, stream_url)
        except Exception:  # noqa: BLE001
            logger.exception("规则启动录制失败 room_id=%s", room_id)
            return False
        self._rule_requested[key] = now
        return True

    def _rule_stop_recording(self, room_id: int) -> bool:
        self._rule_requested.pop(("recording", room_id), None)
        try:
            self.recording.stop_recording(room_id)
        except Exception:  # noqa: BLE001
            logger.exception("规则停止录制失败 room_id=%s", room_id)
            return False
        return True

    def _rule_notify(self, title: str, message: str) -> None:
        logger.warning("自动化通知：%s - %s", title, message)
        self.main_window.rule_notification.emit(title, message)

    def _archive_settings(self) -> ArchiveSettings:
        return ArchiveSettings(
            enabled=self._current_settings.archive_enabled,
            root_dir=self._current_settings.archive_root_dir,
            folder_template=self._current_settings.archive_folder_template,
            name_template=self._current_settings.archive_name_template,
            delete_source=(
                self._current_settings.archive_delete_source
                and not self._current_settings.keep_source
            ),
        )

    def _archive_delete_allowed(self, recording_id: int) -> bool:
        """归档删除源文件前的安全闸：默认保留源文件，且绝不在封装处理期间删除。"""
        if self._current_settings.keep_source:
            return False
        try:
            job = self.postprocess.latest_job(recording_id)
        except Exception:  # noqa: BLE001 - 查询失败按不安全处理
            logger.exception("查询后处理状态失败 recording_id=%s", recording_id)
            return False
        if job is not None and job.get("status") in ("pending", "processing"):
            return False
        return True

    def _on_recording_error(self, room_id: int, message: str) -> None:
        self._auto_pending.discard(room_id)
        self._schedule_auto_retry(room_id)

    def _apply_settings(self, settings: AppSettings) -> None:
        """将已保存的设置应用到运行中的服务（不中断进行中的录制）。"""
        self._current_settings = settings
        try:
            self.recording.set_ffmpeg_path(settings.ffmpeg_path)
            self.recording.set_output_dir(settings.recordings_dir)
            self.recording.set_min_free_mb(settings.min_free_mb)
            self.postprocess.set_ffmpeg_path(settings.ffmpeg_path)
            self.media.reset_tool()
            self.service.set_monitor_interval(settings.monitor_interval_s)
            self.service.set_default_auto_monitor(settings.auto_monitor_default)
            self.service.set_default_auto_record(self._auto_record)
            if hasattr(self.parser, "set_quality"):
                self.parser.set_quality(settings.quality)
            # Cookie 由 cookie_provider 在每次解析时读取，避免缓存覆盖或
            # 解密失败时静默沿用旧值。
        except (OSError, ValueError) as e:
            logger.error("应用运行时设置失败: %s", e, exc_info=True)
            return
        logger.info("运行时设置已应用")

    def _set_auto_record(self, enabled: bool) -> None:
        """持久化全局自动录制开关；关闭只影响后续自动启动，不中断手动录制。"""
        self._auto_record = bool(enabled)
        self.service.set_default_auto_record(self._auto_record)
        if self._auto_record:
            # 重新开启自动录制视为用户要求恢复，清除此前的手动停止抑制与失败退避。
            self._auto_suppressed.clear()
            self._auto_retry_at.clear()
            self._auto_failures.clear()
        self.db.set_setting(AUTO_RECORD_SETTING, "1" if self._auto_record else "0")
        logger.info("自动录制已%s", "开启" if self._auto_record else "关闭")

    def run(self) -> int:
        self.main_window.show()
        return self.qt_app.exec()

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        started = time.monotonic()
        logger.info("应用关闭中...")
        if self._monitor_timer is not None:
            self._monitor_timer.stop()
            self._monitor_timer = None
        # 先停止规则引擎，避免关闭过程中再触发新的监控/录制请求。
        rules = getattr(self, "rules", None)
        if rules is not None and not rules.shutdown():
            logger.critical("规则引擎未在超时内退出")
        # 录制进程先停，避免数据库关闭后仍有录制线程写入。
        report = self.recording.shutdown()
        if not report.thread_exited:
            logger.critical(
                "录制服务未完全退出，remaining_active=%s", report.remaining_active
            )
        logger.info("录制服务阶段完成 耗时=%.2fs", time.monotonic() - started)
        # 封面缓存线程池只读本地缓存，关闭时无需等待在途 CDN 下载。
        self.covers.shutdown()
        stage = time.monotonic()
        if not self.postprocess.shutdown():
            logger.critical("后处理服务未在超时内退出")
        logger.info("后处理阶段完成 耗时=%.2fs", time.monotonic() - stage)
        stage = time.monotonic()
        if not self.media.shutdown():
            logger.critical("媒体探测服务未在超时内退出")
        logger.info("媒体探测阶段完成 耗时=%.2fs", time.monotonic() - stage)
        stage = time.monotonic()
        if not self.archive.shutdown():
            logger.critical("归档服务未在超时内退出")
        logger.info("归档服务阶段完成 耗时=%.2fs", time.monotonic() - stage)
        stage = time.monotonic()
        self.service.shutdown()
        logger.info(
            "监控服务阶段完成 耗时=%.2fs 总耗时=%.2fs",
            time.monotonic() - stage,
            time.monotonic() - started,
        )
        self._dispose_main_window()
        logger.info("应用清理完成 总耗时=%.2fs", time.monotonic() - started)

    def _dispose_main_window(self) -> None:
        """解除日志桥接并销毁窗口，避免跨测试/重启残留的 Qt 对象。"""
        window = getattr(self, "main_window", None)
        if window is None:
            return
        window.dispose()
        window.hide()
        window.deleteLater()
        self.qt_app.processEvents()
        # processEvents 默认不处理 DeferredDelete；显式派发一次，确保旧窗口
        # 及其全部子控件真正销毁（同一进程内重建窗口时不会累积样式重算开销）。
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.qt_app.processEvents()
