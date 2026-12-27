"""主窗口：侧边栏导航、页面容器、系统托盘与退出收尾。"""
from __future__ import annotations

import logging
import os
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QSize, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..application.cover_service import CoverService
from ..application.media_probe_service import MediaProbeService
from ..application.monitor_service import MonitorService
from ..application.postprocess_service import PostProcessService
from ..application.recording_library_service import RecordingLibraryService
from ..application.recording_service import RecordingService
from ..application.settings_service import AppSettings, SettingsService
from ..application.statistics_service import StatisticsService
from ..domain.models import is_user_profile_input
from ..infrastructure.backup import prepare_restore, verify_sqlite
from ..infrastructure.db import Database
from ..infrastructure.diagnostics import (
    DiagnosticsCancelled,
    build_diagnostics_zip,
    default_filename,
)
from . import icons
from .automation_page import AutomationPage
from .library_page import LibraryPage
from .stats_page import StatsPage
from .notification_center import NotificationCenter
from .components import Toast
from .motion import fade_in
from .overview_page import OverviewPage
from .pages import (
    HistoryPage,
    LogsPage,
    RoomsPage,
    SettingsPage,
    Sidebar,
    TasksPage,
)
from .theme import LAYOUT, ThemeManager
from .v2_pages import AboutPage, MonitorPage, PostProcessPage
from .tray import TrayController
from .window_trace import trace as trace_window
from .widgets import (
    AddRoomDialog,
    PostProcessDetailDialog,
    QtLogBridge,
    ResolveResultDialog,
    RoomEditDialog,
    ask_confirm,
    choose_existing_file,
    choose_save_file,
    show_info,
    show_warning,
)

logger = logging.getLogger(__name__)

# UI 2.0 v2：12 个业务视图，索引与 Sidebar.GROUPS 顺序严格一致。
PAGE_OVERVIEW = 0
PAGE_ROOMS = 1
PAGE_MONITOR = 2
PAGE_TASKS = 3
PAGE_HISTORY = 4
PAGE_POSTPROCESS = 5
PAGE_LIBRARY = 6
PAGE_AUTOMATION = 7
PAGE_STATS = 8
PAGE_LOGS = 9
PAGE_SETTINGS = 10
PAGE_ABOUT = 11

PAGE_TITLES = (
    "总览",
    "主播管理",
    "直播监控",
    "录制任务",
    "录制历史",
    "自动封装",
    "录制库",
    "自动化",
    "统计",
    "运行日志",
    "设置",
    "关于",
)

_HEALTH_LABELS = {
    "good": "良好",
    "recovering": "恢复中",
    "stalled": "停滞",
    "degraded": "降速",
    "reconnecting": "重连中",
    "failed": "失败",
}


class MainWindow(QMainWindow):
    rule_notification = Signal(str, str)
    auto_record_toggled = Signal(bool)
    # 用户主动点击“停止录制”（区别于自动停止），用于抑制自动录制重新拉起
    recording_stop_requested = Signal(int)
    # 后台关闭完成（True=全部服务正常停止），跨线程排队回主线程
    shutdown_finished = Signal(bool)

    def __init__(
        self,
        service: MonitorService,
        recording: RecordingService,
        *,
        auto_record: bool = False,
        settings_service: Optional[SettingsService] = None,
        database: Optional[Database] = None,
        on_settings_applied: Optional[Callable[[AppSettings], None]] = None,
        theme_manager: Optional[ThemeManager] = None,
        log_dir: Optional[Path] = None,
        media_service: Optional[MediaProbeService] = None,
        postprocess_service: Optional[PostProcessService] = None,
        cover_service: Optional[CoverService] = None,
        data_dir: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._recording = recording
        self._auto_record = auto_record
        self._settings_service = settings_service
        self._database = database
        self._media_service = media_service
        self._postprocess = postprocess_service
        self._data_dir = data_dir
        if cover_service is None:
            base_dir = Path(data_dir) if data_dir else (
                self._database.db_path.parent
                if self._database is not None
                else (Path(log_dir).parent if log_dir else Path.cwd() / "data")
            )
            cover_service = CoverService(base_dir, parent=self)
            self._owns_cover_service = True
        else:
            self._owns_cover_service = False
        self._cover_service = cover_service
        self._cover_refresh_timer: Optional[QTimer] = None
        self._compact_mode = False
        self._on_settings_applied = on_settings_applied
        self._log_dir = log_dir
        self._closing = False
        self._tray_hint_shown = False
        self._shutdown_started = False
        self._shutdown_complete = False
        self._shutdown_thread: Optional[threading.Thread] = None
        self._shutdown_ok = True
        self._diagnostics_running = False
        self._closing_overlay: Optional[QFrame] = None
        self._room_resolve_running = False
        self._manual_recording_rooms: set[int] = set()
        self._room_resolve_thread: Optional[threading.Thread] = None
        self._room_resolve_result: dict = {}
        self._room_resolve_context: dict = {}
        self._room_resolve_timer: Optional[QTimer] = None

        self.setWindowTitle(f"抖音直播录制工具 v{__version__}")
        # 1120×740 是常规桌面下的默认窗口；1024×640 是各页面完整显示时
        # 需要的最小尺寸。高 DPI（例如 200% 缩放）的小屏幕上可用工作区可能
        # 只有 960×516，若固定最小尺寸会大于桌面，窗口标题栏与底部被裁掉。
        # 这里按实际工作区同步下调默认尺寸和最小尺寸，页面内容在放不下时
        # 由中央滚动区提供滚动，而不是压缩字体或控件。
        default_width, default_height = 1280, 820
        min_width, min_height = 1024, 640
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            default_width = min(default_width, available.width())
            default_height = min(default_height, available.height())
            min_width = min(min_width, available.width())
            min_height = min(min_height, available.height())
        self.setMinimumSize(min_width, min_height)
        self.resize(default_width, default_height)
        self.setWindowIcon(icons.app_icon())

        # 日志桥接（处理器由 QtLogBridge 自行挂载，关闭时必须解除）
        self._log_bridge = QtLogBridge(
            user_home=os.path.expanduser("~"),
            data_dir=str(Path(self._log_dir).parent) if self._log_dir else "",
        )

        self._theme = theme_manager or ThemeManager(
            QApplication.instance(), database, self
        )

        self._build_ui()
        self._notify = NotificationCenter(
            tray_provider=lambda: getattr(self, "_tray", None),
            status_writer=self.status_label.setText,
            room_state_writer=self.room_list.set_recording_state,
            name_provider=self._room_display_name,
            parent=self,
        )
        self._connect_signals()
        self._load_initial_rooms()
        self._setup_tray()
        self._apply_theme()
        self._refresh_summary()
        self._refresh_tasks()
        self._refresh_overview()
        self.sidebar.set_current(PAGE_OVERVIEW)
        if screen is not None and screen.availableGeometry().width() < LAYOUT.COMPACT_BREAKPOINT:
            self.sidebar.set_collapsed(True, animate=False)

        self._tasks_timer = QTimer(self)
        self._tasks_timer.setInterval(1000)
        self._tasks_timer.timeout.connect(self._on_tasks_tick)
        self._tasks_timer.start()

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("Root")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 44px 标题栏：左侧品牌区与 212px 侧栏同宽，右侧只有单胶囊全局运行状态。
        # 当前采用原生标题栏回退方案（见 P4 窗口验收记录），因此这里不重复放窗口控制按钮。
        titlebar = QFrame()
        titlebar.setObjectName("TitleBar")
        titlebar.setFixedHeight(LAYOUT.TOPBAR_HEIGHT)
        title_layout = QHBoxLayout(titlebar)
        title_layout.setContentsMargins(0, 0, 14, 0)
        title_layout.setSpacing(8)
        brand_box = QWidget()
        brand_box.setFixedWidth(LAYOUT.SIDEBAR_WIDTH)
        brand_layout = QHBoxLayout(brand_box)
        brand_layout.setContentsMargins(16, 0, 10, 0)
        brand_layout.setSpacing(8)
        brand_logo = QLabel()
        brand_logo.setPixmap(icons.logo_pixmap(24))
        brand_logo.setFixedSize(24, 24)
        brand_layout.addWidget(brand_logo)
        brand_text = QLabel("抖音直播录制")
        brand_text.setObjectName("TitleBrandText")
        brand_layout.addWidget(brand_text)
        brand_layout.addStretch(1)
        title_layout.addWidget(brand_box)
        title_layout.addSpacing(10)

        status_pill = QFrame()
        status_pill.setObjectName("GlobalStatusPill")
        status_pill.setProperty("state", "idle")
        status_layout = QHBoxLayout(status_pill)
        status_layout.setContentsMargins(10, 3, 10, 3)
        status_layout.setSpacing(6)
        self.connection_pill = QLabel("正在载入…")
        status_layout.addWidget(self.connection_pill)
        title_layout.addWidget(status_pill)
        self.global_status_pill = status_pill
        title_layout.addStretch(1)

        # 兼容既有调用点（页面刷新/主题图标/无边框测试）；v2 不在标题栏放搜索或快捷工具。
        self.crumb_root = QLabel("工作台")
        self.crumb_root.setObjectName("BreadcrumbRoot")
        self.crumb_slash = QLabel("/")
        self.crumb_slash.setObjectName("BreadcrumbSlash")
        self.crumb_current = QLabel(PAGE_TITLES[PAGE_OVERVIEW])
        self.crumb_current.setObjectName("BreadcrumbCurrent")
        for hidden in (self.crumb_root, self.crumb_slash, self.crumb_current):
            hidden.hide()
        self.btn_top_refresh = QPushButton("刷新")
        self.btn_top_refresh.setProperty("variant", "ghost")
        self.btn_top_refresh.setIconSize(QSize(15, 15))
        self.btn_top_refresh.setToolTip("刷新当前页面")
        self.btn_top_refresh.clicked.connect(self._on_refresh_clicked)
        self.btn_top_refresh.hide()
        outer.addWidget(titlebar)
        self.topbar = titlebar

        root = QHBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        outer.addLayout(root, 1)

        self.sidebar = Sidebar()
        root.addWidget(self.sidebar)

        workspace = QWidget()
        workspace.setObjectName("Workspace")
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)

        self.pages = QStackedWidget()
        self.pages.setObjectName("ContentRoot")
        # 页面放入滚动区：高 DPI 小屏（工作区可能小于页面最小尺寸）时
        # 保持控件原始尺寸与可读性，通过滚动访问完整内容，避免重叠与裁切。
        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("PageScroll")
        self.page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.page_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.page_scroll.setWidget(self.pages)
        self.overview_page = OverviewPage()
        self.rooms_page = RoomsPage(self._auto_record)
        if self._recording is not None:
            self.rooms_page.set_metrics_provider(self._recording.metrics_snapshot)
        self.monitor_page = MonitorPage(self._cover_service)
        self.tasks_page = TasksPage()
        self.history_page = HistoryPage()
        self.postprocess_page = PostProcessPage()
        self.about_page = AboutPage()
        self.library_page: Optional[LibraryPage] = None
        if self._database is not None:
            self.library_service = RecordingLibraryService(
                self._database,
                recordings_dir_provider=lambda: self._recording.output_dir,
                archive_dir_provider=self._archive_dir,
            )
            self.library_page = LibraryPage(
                self.library_service, media_service=self._media_service
            )
        self.logs_page = LogsPage()
        if self._settings_service is not None:
            current = self._settings_service.load()
            self.settings_page: Optional[SettingsPage] = SettingsPage(
                self._settings_service,
                current,
                self._theme,
                backup_enabled=self._database is not None,
                restore_enabled=self._database is not None,
            )
        else:
            self.settings_page = None
            placeholder = QWidget()
            placeholder_layout = QVBoxLayout(placeholder)
            label = QLabel("当前运行方式未启用设置服务。")
            label.setObjectName("Muted")
            placeholder_layout.addWidget(label)
            placeholder_layout.addStretch(1)
        self.pages.addWidget(self.overview_page)
        self.pages.addWidget(self.rooms_page)
        self.pages.addWidget(self.monitor_page)
        self.pages.addWidget(self.tasks_page)
        self.pages.addWidget(self.history_page)
        self.pages.addWidget(self.postprocess_page)
        if self.library_page is not None:
            self.pages.addWidget(self.library_page)
        else:
            no_library = QWidget()
            no_library_layout = QVBoxLayout(no_library)
            no_library_label = QLabel("当前运行方式未启用录制库。")
            no_library_label.setObjectName("Muted")
            no_library_layout.addWidget(no_library_label)
            no_library_layout.addStretch(1)
            self.pages.addWidget(no_library)
        if self._database is not None:
            self.automation_page: Optional[AutomationPage] = AutomationPage(self._database)
        else:
            self.automation_page = None
            no_automation = QWidget()
            no_automation_layout = QVBoxLayout(no_automation)
            no_automation_label = QLabel("当前运行方式未启用自动化规则。")
            no_automation_label.setObjectName("Muted")
            no_automation_layout.addWidget(no_automation_label)
            no_automation_layout.addStretch(1)
        self.pages.addWidget(
            self.automation_page if self.automation_page is not None else no_automation
        )
        self.stats_page: Optional[StatsPage] = None
        if self._database is not None:
            fallback_dir = self._database.db_path.parent / "recordings"
            if self._recording is not None:
                recordings_dir_provider = lambda: self._recording.output_dir
            else:
                recordings_dir_provider = lambda: fallback_dir
            self.stats_service = StatisticsService(
                self._database,
                recordings_dir_provider=recordings_dir_provider,
                archive_dir_provider=lambda: self._archive_dir()
                if callable(self._archive_dir)
                else self._database.db_path.parent / "archive",
                thumbnails_dir=self._database.db_path.parent / "thumbnails",
            )
            self.stats_page = StatsPage(self.stats_service)
        else:
            no_stats = QWidget()
            no_stats_layout = QVBoxLayout(no_stats)
            no_stats_label = QLabel("当前运行方式未启用统计。")
            no_stats_label.setObjectName("Muted")
            no_stats_layout.addWidget(no_stats_label)
            no_stats_layout.addStretch(1)
        self.pages.addWidget(self.stats_page if self.stats_page is not None else no_stats)
        self.pages.addWidget(self.logs_page)
        self.pages.addWidget(
            self.settings_page if self.settings_page is not None else placeholder
        )
        self.pages.addWidget(self.about_page)
        workspace_layout.addWidget(self.page_scroll, 1)
        root.addWidget(workspace, 1)

        # 兼容既有调用点
        self.room_list = self.rooms_page.room_list
        self.log_widget = self.logs_page.log_widget
        self.chk_auto_record = self.rooms_page.chk_auto_record
        if self.settings_page is not None:
            self.btn_backup = self.settings_page.btn_backup
            self.btn_restore = self.settings_page.btn_restore

        # 状态栏保留对象供既有提示/测试读取，但 v2 不显示底栏；全局状态由 44px 标题栏胶囊承载。
        self.setStatusBar(QStatusBar())
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().hide()
        self.status_label = QLabel("就绪")
        self.rule_notification.connect(self._show_rule_notification)
        self.statusBar().addWidget(self.status_label, 1)
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("Muted")
        self.statusBar().addPermanentWidget(self.summary_label)
        self._toast = Toast(self)
        self._toast.hide()

    def _connect_signals(self) -> None:
        self.sidebar.page_selected.connect(self._navigate)
        self.sidebar.theme_mode_requested.connect(self._on_theme_mode_requested)
        self.overview_page.add_room_requested.connect(self._on_add_room)
        self.overview_page.open_dir_requested.connect(self._on_open_recordings_dir)
        self.overview_page.navigate_requested.connect(self._navigate)
        self.rooms_page.add_requested.connect(self._on_add_room)
        self.rooms_page.edit_requested.connect(self._on_edit_room)
        self.rooms_page.remove_requested.connect(self._on_remove_room)
        self.rooms_page.monitor_toggle_requested.connect(self._on_toggle_monitor)
        self.rooms_page.record_toggle_requested.connect(self._on_toggle_record)
        self.rooms_page.open_dir_requested.connect(self._on_open_recordings_dir)
        self.rooms_page.auto_record_changed.connect(self._on_auto_record_toggled)
        self.rooms_page.selection_changed.connect(self._update_room_actions)
        self.rooms_page.room_auto_monitor_toggle_requested.connect(
            self._on_toggle_room_auto_monitor
        )
        self.rooms_page.room_auto_record_toggle_requested.connect(
            self._on_toggle_room_auto_record
        )

        self.monitor_page.open_rooms_requested.connect(lambda: self._navigate(PAGE_ROOMS))
        self.postprocess_page.refresh_requested.connect(self._refresh_postprocess_rows)
        self.postprocess_page.detail_requested.connect(
            self._on_postprocess_detail_requested
        )
        self.postprocess_page.retry_requested.connect(
            self._on_postprocess_retry_requested
        )
        self._cover_service.cover_changed.connect(self._on_cover_changed)
        self._cover_service.recording_cover_ready.connect(
            self._on_recording_cover_ready
        )

        self.tasks_page.refresh_requested.connect(self._refresh_tasks)
        self.tasks_page.open_dir_requested.connect(self._on_open_recordings_dir)
        self.tasks_page.go_rooms_requested.connect(lambda: self._navigate(PAGE_ROOMS))

        self.history_page.refresh_requested.connect(self._refresh_history)
        self.history_page.open_dir_requested.connect(self._on_open_recordings_dir)
        self.history_page.open_file_requested.connect(self._open_file)
        self.history_page.open_folder_requested.connect(self._open_file_folder)
        self.history_page.postprocess_detail_requested.connect(
            self._on_postprocess_detail_requested
        )
        self.history_page.postprocess_retry_requested.connect(
            self._on_postprocess_retry_requested
        )
        self.tasks_page.open_file_requested.connect(self._open_file)
        self.tasks_page.postprocess_detail_requested.connect(
            self._on_postprocess_detail_requested
        )
        self.tasks_page.postprocess_retry_requested.connect(
            self._on_postprocess_retry_requested
        )
        if self._postprocess is not None:
            self._postprocess.postprocess_updated.connect(
                self._on_postprocess_updated
            )

        self.logs_page.open_dir_requested.connect(self._on_open_log_dir)

        if self.settings_page is not None:
            self.settings_page.settings_saved.connect(self._on_settings_saved)
            self.settings_page.backup_requested.connect(self._on_backup_database)
            self.settings_page.restore_requested.connect(self._on_restore_database)
            self.settings_page.diagnostics_requested.connect(
                self._on_export_diagnostics
            )
            if self._database is None:
                self.settings_page.btn_backup.setEnabled(False)
                self.settings_page.btn_restore.setEnabled(False)

        svc = self._service
        svc.room_added.connect(self._on_room_added)
        svc.room_updated.connect(self._on_room_updated)
        svc.room_removed.connect(self._on_room_removed)
        svc.room_state_updated.connect(self.room_list.update_state)
        svc.room_state_updated.connect(self._on_room_state_updated)
        svc.task_error.connect(self._on_task_error)
        svc.task_stopped.connect(self._on_task_stopped)
        self._log_bridge.log_emitted.connect(self.log_widget.append_log)
        self._log_bridge.log_emitted.connect(self.overview_page.record_activity)

        rec = self._recording
        rec.recording_started.connect(self._on_recording_started)
        rec.recording_finished.connect(self._on_recording_finished)
        rec.recording_error.connect(self._on_recording_error)
        rec.recording_error_info.connect(self._on_recording_error_info)
        rec.recording_reconnecting.connect(self._on_recording_reconnecting)
        rec.recording_recovered.connect(self._on_recording_recovered)

        self._theme.theme_changed.connect(self._on_theme_changed)
        self.shutdown_finished.connect(
            self._on_shutdown_finished, Qt.ConnectionType.QueuedConnection
        )

    def _load_initial_rooms(self) -> None:
        for room in self._service.get_rooms():
            if room.id is not None:
                self.room_list.add_room(
                    room.id,
                    room.web_rid,
                    room.display_name or room.nickname,
                    nickname=room.nickname or "",
                    auto_monitor=bool(room.auto_monitor and not room.monitor_paused),
                    auto_record=bool(room.auto_record),
                )
                self.room_list.set_monitoring(
                    room.id, self._service.is_monitoring(room.id)
                )
                self.room_list.set_recording(
                    room.id, self._recording.is_recording(room.id)
                )
        self.rooms_page.refresh_empty_state()

    # ------------------------------------------------------------------
    # 托盘
    # ------------------------------------------------------------------
    def _setup_tray(self) -> None:
        self._tray: Optional[TrayController] = None
        app = QApplication.instance()
        try:
            tray = TrayController(self)
        except Exception:  # noqa: BLE001 - 托盘可选，初始化失败不得阻止启动
            logger.exception("系统托盘初始化失败，降级为普通窗口运行")
            if app is not None:
                app.setQuitOnLastWindowClosed(True)
            self.sidebar.set_tray_note("系统托盘不可用")
            self._refresh_summary()
            return
        if tray.available:
            self._tray = tray
            if app is not None:
                app.setQuitOnLastWindowClosed(False)
            self._tray.show_requested.connect(self._restore_window)
            self._tray.quit_requested.connect(self.close)
            self._tray.auto_record_changed.connect(self.chk_auto_record.setChecked)
            self._tray.open_dir_requested.connect(self._on_open_recordings_dir)
            self._tray.start_all_requested.connect(self._start_all_monitoring)
            self._tray.stop_all_requested.connect(self._stop_all_monitoring)
            self._tray.set_auto_record(self.chk_auto_record.isChecked())
            self.sidebar.set_tray_note("最小化后在托盘运行")
            self._refresh_summary()
        else:
            self._tray = None
            if app is not None:
                app.setQuitOnLastWindowClosed(True)
            self.sidebar.set_tray_note("系统托盘不可用")
            logger.warning("系统托盘不可用，窗口关闭将直接退出")

    def _hide_to_tray(self) -> None:
        if self._tray is None or self._closing or not self.isMinimized():
            return
        self.hide()
        self.setWindowState(Qt.WindowState.WindowNoState)
        trace_window(self, "hide_to_tray")
        if not self._tray_hint_shown:
            self._tray.show_message(
                "已最小化到托盘",
                "直播监控与录制继续运行，双击托盘图标可恢复主窗口。",
            )
            self._tray_hint_shown = True

    def _restore_window(self) -> None:
        self.showNormal()
        self.setWindowState(Qt.WindowState.WindowNoState)
        self.activateWindow()
        self.raise_()
        trace_window(self, "restore")

    # ------------------------------------------------------------------
    # 导航
    # ------------------------------------------------------------------
    def _show_rule_notification(self, title: str, message: str) -> None:
        self.status_label.setText(f"{title}：{message}")

    def _navigate(self, index: int) -> None:
        if index < 0 or index >= self.pages.count():
            return
        self.sidebar.set_current(index)
        self.pages.setCurrentIndex(index)
        if 0 <= index < len(PAGE_TITLES):
            self.crumb_current.setText(PAGE_TITLES[index])
        if self.isVisible():
            fade_in(self.pages.currentWidget(), 160)
        if index == PAGE_OVERVIEW:
            self._refresh_overview()
        elif index == PAGE_MONITOR:
            self._refresh_monitor_page()
        elif index == PAGE_TASKS:
            self._refresh_tasks()
        elif index == PAGE_HISTORY:
            self._refresh_history()
        elif index == PAGE_POSTPROCESS:
            self._refresh_postprocess_rows()
        elif index == PAGE_LIBRARY and self.library_page is not None:
            self.library_page.reload()
        elif index == PAGE_AUTOMATION and self.automation_page is not None:
            self.automation_page.reload()
        elif index == PAGE_STATS and self.stats_page is not None:
            self.stats_page.reload()
        elif index == PAGE_SETTINGS and self.settings_page is not None:
            self.settings_page.sync_theme()
        elif index == PAGE_ABOUT:
            self._refresh_about_info()

    def _on_theme_mode_requested(self, mode: str) -> None:
        try:
            self._theme.set_mode(mode)
        except ValueError:
            logger.warning("忽略未知主题模式: %s", mode)
            return
        self._apply_theme()

    def _on_refresh_clicked(self) -> None:
        index = self.pages.currentIndex()
        self._navigate(index)
        self._refresh_summary()
        self.status_label.setText("已刷新当前页面")
        self._show_toast("已刷新当前页面", "info")

    def _show_toast(self, text: str, tone: str = "success") -> None:
        if getattr(self, "_toast", None) is None:
            return
        self._toast.set_theme_tokens(self._theme.tokens)
        self._toast.show_message(text, tone)

    # ------------------------------------------------------------------
    # 房间操作
    # ------------------------------------------------------------------
    def _on_add_room(self) -> None:
        if self._room_resolve_running:
            return
        # 统一入口：13 种抖音入口共用同一输入框，识别在对话框后台线程执行。
        dialog = AddRoomDialog(
            self,
            resolver=self._service.resolve_entry,
            existing_checker=self._add_room_duplicate_check,
        )
        if dialog.exec() != AddRoomDialog.DialogCode.Accepted:
            return
        candidate = dialog.selected_candidate
        if candidate is None:
            return
        self._apply_entry_candidate(candidate, dialog.name_edit.text())

    def _add_room_duplicate_check(self, web_rid: str, sec_uid: str) -> str:
        """供添加对话框在确认前实时提示重复主播，最终仍由 _apply_entry_candidate 拦截。"""
        duplicate = self._service.find_duplicate(web_rid or "", sec_uid or "")
        if duplicate is None:
            return ""
        room = self._service.get_room(int(duplicate))
        name = (room.display_name or room.web_rid) if room is not None else str(duplicate)
        return f"已存在相同主播“{name}”（房间 ID {duplicate}）"

    def _apply_entry_candidate(self, candidate, display_name: str) -> None:
        """把识别结果接入现有监控列表；重复主播/直播间在此拦截。"""
        if not candidate.is_monitorable:
            show_warning(
                self,
                "无法添加",
                "已识别该目标，但缺少可监控的直播间 ID（抖音号）。"
                "主播未开播不代表主页无效，可稍后重试。",
            )
            return
        duplicate = self._service.find_duplicate(
            candidate.web_rid, candidate.sec_uid
        )
        if duplicate is not None:
            show_info(
                self,
                "已在监控列表",
                f"该主播/直播间已经添加过（房间 ID {duplicate}），不会重复添加。",
            )
            self._navigate(PAGE_ROOMS)
            self._refresh_summary()
            return
        room_id = self._service.add_room(
            candidate.web_rid,
            display_name.strip(),
            sec_uid=candidate.sec_uid,
            nickname=candidate.nickname,
        )
        if room_id is None:
            show_warning(
                self,
                "添加失败",
                f"无法添加直播间 {candidate.web_rid}，可能已存在或参数不合法。",
            )
            return
        detail = candidate.web_rid
        if candidate.nickname:
            detail += f"，{candidate.nickname}"
        detail += f"，{candidate.live_state_text}"
        if candidate.room_id:
            detail += f"，room_id={candidate.room_id}"
        self.status_label.setText(
            f"已添加直播间 {room_id}：{detail}（已加入长期监控列表）"
        )
        self._start_auto_monitor_for_new_room(room_id)
        self._navigate(PAGE_ROOMS)
        self._refresh_summary()

    def _complete_add_room(self, context: dict, profile) -> None:
        raw_web_rid = context["raw"]
        name = context["name"]
        # 主页链接解析出身份资料后，先展示解析结果供用户确认；
        # 直接输入房间号/直播间链接不额外打扰用户。
        if is_user_profile_input(raw_web_rid) and (
            profile.sec_uid or profile.nickname
        ):
            result = ResolveResultDialog(profile, self)
            if result.exec() != ResolveResultDialog.DialogCode.Accepted:
                return
        room_id = self._service.add_room(
            profile.web_rid,
            name.strip(),
            sec_uid=profile.sec_uid,
            nickname=profile.nickname,
        )
        if room_id is None:
            show_warning(
                self, "添加失败", f"无法添加直播间 {profile.web_rid}，可能已存在。"
            )
            return
        detail = f"{profile.web_rid}"
        if profile.nickname:
            detail += f"，{profile.nickname}"
        detail += f"，{profile.live_state_text()}"
        if profile.missing_fields:
            detail += f"（未取得：{', '.join(profile.missing_fields)}）"
        self.status_label.setText(f"已添加直播间 {room_id}：{detail}")
        self._start_auto_monitor_for_new_room(room_id)
        self._navigate(PAGE_ROOMS)
        self._refresh_summary()

    def _start_auto_monitor_for_new_room(self, room_id: int) -> None:
        """所有主播添加入口统一调用：按主播偏好自动进入监控队列。"""
        room = self._service.get_room(room_id)
        if room is None or not room.auto_monitor or room.monitor_paused:
            return
        try:
            self._service.start_monitor(room_id, persist=False)
            logger.info("新增主播已自动进入监控 room_id=%s", room_id)
        except Exception as e:  # noqa: BLE001 - 自动监控失败不能阻断添加成功
            logger.exception("新增主播自动监控启动失败 room_id=%s", room_id)
            self.status_label.setText(f"直播间 {room_id} 已添加，但监控启动失败: {e}")
            return
        QTimer.singleShot(
            120, lambda rid=room_id: self._sync_room_monitor_ui(rid)
        )
        self._refresh_summary()

    def _on_edit_room(self) -> None:
        if self._room_resolve_running:
            return
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            show_info(self, "提示", "请先选择一个直播间。")
            return
        room = self._service.get_room(room_id)
        if room is None:
            show_warning(self, "错误", "直播间不存在。")
            return
        dialog = RoomEditDialog(room.web_rid, room.display_name, self)
        if dialog.exec() != RoomEditDialog.DialogCode.Accepted:
            return
        web_rid, display_name = dialog.values()
        raw = (web_rid or "").strip()
        if self._service.is_monitoring(room_id) and raw != room.web_rid:
            show_warning(
                self, "更新失败", "监控中不能修改直播间 ID，请先停止监控"
            )
            return
        self._start_room_resolve(
            mode="edit",
            raw=raw,
            room_id=room_id,
            display_name=display_name,
            operation=self._service.resolve_web_rid,
            on_success=self._complete_edit_room,
        )

    def _complete_edit_room(self, context: dict, resolved: str) -> None:
        room_id = context["room_id"]
        display_name = context["display_name"]
        ok, error = self._service.update_room(
            room_id, web_rid=resolved, display_name=display_name
        )
        if not ok:
            show_warning(self, "更新失败", error)
        else:
            self.status_label.setText(f"直播间 {room_id} 已更新")

    def _start_room_resolve(
        self,
        *,
        mode: str,
        raw: str,
        operation: Callable[[str], tuple],
        on_success: Callable[[dict, object], None],
        **context,
    ) -> None:
        """在后台执行可能联网的房间解析，GUI 线程只处理结果。

        工作线程不读取或修改任何 Qt 控件；定时器在主线程轮询完成状态。
        解析期间只禁用添加/编辑入口，不阻止停止录制、其他页面或退出。
        """
        if self._room_resolve_running:
            return
        result: dict = {}
        resolve_context = {
            "mode": mode,
            "raw": raw,
            "on_success": on_success,
            **context,
        }

        def work() -> None:
            try:
                result["value"] = operation(raw)
            except Exception as e:  # noqa: BLE001 - 后台异常必须回到界面提示
                logger.exception("房间输入解析失败 mode=%s", mode)
                result["error"] = str(e)

        self._room_resolve_result = result
        self._room_resolve_context = resolve_context
        self._room_resolve_running = True
        self.rooms_page.btn_add.setEnabled(False)
        self.rooms_page.btn_edit.setEnabled(False)
        self.status_label.setText("正在解析直播间/主播主页，请稍候…")

        timer = QTimer(self)
        timer.setInterval(100)

        def poll() -> None:
            if thread is not None and thread.is_alive():
                return
            timer.stop()
            self._room_resolve_timer = None
            self._room_resolve_running = False
            self._room_resolve_thread = None
            self.rooms_page.btn_add.setEnabled(True)
            self._update_room_actions()
            if self._closing:
                return
            error = result.get("error", "")
            value = result.get("value")
            if error:
                title = "无法添加直播间" if mode == "add" else "更新失败"
                show_warning(self, title, f"解析失败：{error}")
                self.status_label.setText("房间解析失败")
                return
            if value is None:
                return
            if mode == "add":
                profile, resolve_error = value
                if profile is None:
                    show_warning(self, "无法添加直播间", resolve_error)
                    self.status_label.setText("无法识别该直播间或主播主页")
                    return
                payload = profile
            else:
                resolved, resolve_error = value
                if resolved is None:
                    show_warning(self, "更新失败", resolve_error)
                    self.status_label.setText("直播间 ID 解析失败")
                    return
                payload = resolved
            self._room_resolve_context = {}
            self._room_resolve_result = {}
            on_success(resolve_context, payload)

        thread = threading.Thread(
            target=work, name=f"dlr-room-resolve-{mode}", daemon=True
        )
        self._room_resolve_thread = thread
        self._room_resolve_timer = timer
        timer.timeout.connect(poll)
        thread.start()
        timer.start()

    def _on_remove_room(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            show_info(self, "提示", "请先选择一个直播间。")
            return
        name = self.room_list.selected_display_name()
        if not ask_confirm(
            self,
            "删除直播间",
            f"确定删除“{name}”？",
            informative="只会删除监控列表中的房间，已录制的文件不会被删除。",
            ok_text="删除",
            cancel_text="取消",
            danger=True,
        ):
            return
        if self._recording.is_recording(room_id):
            self._recording.stop_recording(room_id)
        self._manual_recording_rooms.discard(room_id)
        self._service.remove_room(room_id)
        self._refresh_summary()

    def _on_toggle_monitor(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            return
        if self._service.is_monitoring(room_id):
            self._on_stop_monitor()
        else:
            self._on_start_monitor()

    def _on_toggle_record(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            return
        if self._recording.is_recording(room_id):
            self._on_stop_recording()
        else:
            self._on_start_recording()

    def _on_start_recording(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            show_info(self, "提示", "请先选择一个直播间。")
            return
        stream_url = self._service.get_stream_url(room_id)
        if not stream_url:
            show_info(
                self,
                "无法录制",
                "尚未解析到直播流地址。请先开始监控并等待解析成功。",
            )
            return
        # 仅用于界面区分“手动录制/自动录制”胶囊，不改变录制引擎行为。
        self._manual_recording_rooms.add(room_id)
        try:
            self._recording.start_recording(room_id, stream_url)
        except (RuntimeError, ValueError, OSError) as e:
            self._manual_recording_rooms.discard(room_id)
            show_warning(self, "无法开始录制", str(e))
            return
        self._update_room_actions()
        self._refresh_summary()

    def _on_stop_recording(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            show_info(self, "提示", "请先选择一个直播间。")
            return
        if not self._recording.is_recording(room_id):
            show_info(self, "提示", "该直播间当前未在录制。")
            return
        self._manual_recording_rooms.discard(room_id)
        self.recording_stop_requested.emit(room_id)
        self._recording.stop_recording(room_id)
        self._update_room_actions()
        self._refresh_summary()

    def _on_start_monitor(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            show_info(self, "提示", "请先选择一个直播间。")
            return
        try:
            self._service.start_monitor(room_id)
            monitoring = self._service.is_monitoring(room_id)
        except RuntimeError as e:
            show_warning(self, "无法开始监控", str(e))
            monitoring = False
        # 以后台实际状态为准，避免 Session 创建失败时界面仍显示“监控中”。
        self.room_list.set_monitoring(room_id, monitoring)
        if monitoring:
            self.room_list.set_auto_monitor(room_id, True)
            self.status_label.setText(f"监控中: 直播间 {room_id}")
        else:
            self.status_label.setText(
                f"直播间 {room_id} 监控未启动，请查看日志"
            )
        self._update_room_actions()
        self._refresh_summary()

    def _on_stop_monitor(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            show_info(self, "提示", "请先选择一个直播间。")
            return
        self._service.stop_monitor(room_id)
        self.room_list.set_monitoring(room_id, False)
        self.room_list.set_auto_monitor(room_id, False)
        self.status_label.setText(f"直播间 {room_id} 已停止监控")
        self._update_room_actions()
        self._refresh_summary()

    def _start_all_monitoring(self) -> None:
        started = 0
        for room in self._service.get_rooms():
            if room.id is None or self._service.is_monitoring(room.id):
                continue
            try:
                self._service.start_monitor(room.id)
            except RuntimeError as e:
                logger.warning("开始监控失败 room_id=%s: %s", room.id, e)
                continue
            self.room_list.set_monitoring(
                room.id, self._service.is_monitoring(room.id)
            )
            self.room_list.set_auto_monitor(room.id, True)
            started += 1
        self.status_label.setText(f"已开始监控 {started} 个直播间")
        self._refresh_summary()

    def _stop_all_monitoring(self) -> None:
        stopped = 0
        for room in self._service.get_rooms():
            if room.id is None or not self._service.is_monitoring(room.id):
                continue
            self._service.stop_monitor(room.id)
            self.room_list.set_monitoring(room.id, False)
            self.room_list.set_auto_monitor(room.id, False)
            stopped += 1
        self.status_label.setText(f"已停止监控 {stopped} 个直播间")
        self._refresh_summary()

    def _room_nickname(self, room_id: int) -> str:
        try:
            room = self._service.get_room(room_id)
        except Exception:  # noqa: BLE001 - 昵称仅用于展示
            return ""
        return getattr(room, "nickname", "") or "" if room is not None else ""

    def _on_room_added(self, room_id: int, web_rid: str, display_name: str) -> None:
        room = self._service.get_room(room_id)
        self.room_list.add_room(
            room_id,
            web_rid,
            display_name,
            nickname=self._room_nickname(room_id),
            auto_monitor=bool(
                room is None or (room.auto_monitor and not room.monitor_paused)
            ),
            auto_record=bool(room is None or room.auto_record),
        )
        self.rooms_page.refresh_empty_state()
        self.status_label.setText(f"已添加直播间 {room_id}，已自动进入监控")
        # 自动监控任务异步注册，稍后同步真实状态，避免界面误显示未监控。
        QTimer.singleShot(
            150,
            lambda rid=room_id: self._sync_room_monitor_ui(rid),
        )
        self._refresh_summary()

    def _on_toggle_room_auto_monitor(self, room_id: int) -> None:
        room = self._service.get_room(room_id)
        if room is None:
            return
        enabled = not room.auto_monitor
        try:
            self._service.set_room_auto_monitor(room_id, enabled)
        except Exception as e:  # noqa: BLE001
            logger.exception("切换主播自动监控失败 room_id=%s", room_id)
            show_warning(self, "操作失败", str(e))
            return
        self.room_list.set_auto_monitor(room_id, enabled)
        self.status_label.setText(
            f"直播间 {room_id} 已{'恢复' if enabled else '暂停'}自动监控"
        )
        QTimer.singleShot(
            150,
            lambda rid=room_id: self._sync_room_monitor_ui(rid),
        )
        self._update_room_actions()
        self._refresh_summary()

    def _on_toggle_room_auto_record(self, room_id: int) -> None:
        room = self._service.get_room(room_id)
        if room is None:
            return
        enabled = not room.auto_record
        try:
            self._service.set_room_auto_record(room_id, enabled)
        except Exception as e:  # noqa: BLE001
            logger.exception("切换主播自动录制失败 room_id=%s", room_id)
            show_warning(self, "操作失败", str(e))
            return
        self.room_list.set_auto_record(room_id, enabled)
        self.status_label.setText(
            f"直播间 {room_id} 已{'开启' if enabled else '关闭'}自动录制"
        )
        self._refresh_summary()

    def _sync_room_monitor_ui(self, room_id: int) -> None:
        try:
            room = self._service.get_room(room_id)
            if room is None:
                return
            monitoring = self._service.is_monitoring(room_id)
            self.room_list.set_monitoring(room_id, monitoring)
            self.room_list.set_auto_monitor(
                room_id, bool(room.auto_monitor and not room.monitor_paused)
            )
            self.room_list.set_auto_record(room_id, bool(room.auto_record))
            if self.room_list.selected_room_id() == room_id:
                self._update_room_actions()
        except RuntimeError:
            # 窗口已销毁（例如测试退出或应用关闭）时忽略延迟 UI 同步。
            return

    def _on_room_updated(self, room_id: int, web_rid: str, display_name: str) -> None:
        self.room_list.update_room(
            room_id,
            web_rid,
            display_name,
            nickname=self._room_nickname(room_id),
        )

    def _on_room_removed(self, room_id: int) -> None:
        self.room_list.remove_room(room_id)
        self.rooms_page.refresh_empty_state()
        self._refresh_summary()

    def _on_room_state_updated(self, room_id: int, snapshot: dict) -> None:
        snap = snapshot or {}
        is_live = str(snap.get("last_confirmed_room_state") or "") == "LIVE"
        try:
            self._cover_service.set_room_media(
                int(room_id),
                is_live=is_live,
                cover_url=str(snap.get("cover_url") or "") if is_live else "",
                avatar_url=str(snap.get("avatar_url") or ""),
            )
        except Exception:  # noqa: BLE001 - 图片缓存失败不得影响状态展示
            logger.debug("同步房间封面失败 room_id=%s", room_id, exc_info=True)
        self._sync_room_monitor_ui(room_id)
        self._refresh_summary()

    def _sync_all_room_monitor_ui(self) -> None:
        """启动自动恢复监控后，将后台真实监控/偏好状态同步到主播列表。"""
        try:
            room_ids = list(self.room_list._room_rows.keys())
        except RuntimeError:
            return
        for room_id in room_ids:
            self._sync_room_monitor_ui(room_id)

    def _update_room_actions(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            self.rooms_page.set_action_state(False, False, False)
        else:
            self.rooms_page.set_action_state(
                True,
                self._service.is_monitoring(room_id),
                self._recording.is_recording(room_id),
            )
        if self._room_resolve_running:
            self.rooms_page.btn_edit.setEnabled(False)

    # ------------------------------------------------------------------
    # 后台事件
    # ------------------------------------------------------------------
    def _on_task_error(self, room_id: int, error: str) -> None:
        logger.error("房间 %s 监控异常: %s", room_id, error)
        self.status_label.setText(f"直播间 {room_id} 异常: {error}")

    def _on_task_stopped(self, room_id: int) -> None:
        self.room_list.set_monitoring(room_id, False)
        room = self._service.get_room(room_id)
        if room is not None:
            self.room_list.set_auto_monitor(
                room_id, bool(room.auto_monitor and not room.monitor_paused)
            )
        self.status_label.setText(f"直播间 {room_id} 已停止监控")
        self._update_room_actions()
        self._refresh_summary()

    def _on_recording_started(self, room_id: int, snapshot: dict) -> None:
        source = (
            "manual" if room_id in self._manual_recording_rooms else "auto"
        )
        self._manual_recording_rooms.discard(room_id)
        self.room_list.set_recording(room_id, True, source=source)
        self.status_label.setText(f"直播间 {room_id} 开始录制")
        logger.info("房间 %s 开始录制: %s", room_id, snapshot.get("file_path"))
        self._notify.on_started(room_id, snapshot)
        self._update_room_actions()
        self._refresh_summary()

    def _on_recording_finished(self, room_id: int, snapshot: dict) -> None:
        self._manual_recording_rooms.discard(room_id)
        scope = snapshot.get("scope", "segment")
        size = snapshot.get("file_size")
        status = snapshot.get("status", "")
        error = snapshot.get("error", "")
        if scope == "session":
            # 会话结束没有产出文件，不展示文件大小。
            reason = error or "直播已结束"
            self.status_label.setText(f"直播间 {room_id} 录制会话结束：{reason}")
        elif status == "failed":
            self.status_label.setText(f"直播间 {room_id} 录制失败: {error}")
        else:
            self.status_label.setText(
                f"直播间 {room_id} 录制结束，文件 {size or 0} 字节"
            )
        if scope == "session":
            result_text = f"无文件（{error or '直播已结束'}）"
        elif status == "failed":
            result_text = f"失败：{error or '未知错误'}"
        elif status == "completed":
            result_text = f"已完成 · {self._format_bytes(int(size or 0))}"
        else:
            result_text = f"{status or '已结束'} · {self._format_bytes(int(size or 0))}"
        self.room_list.set_last_recording_result(room_id, result_text[:120])
        logger.info(
            "房间 %s 录制结束 scope=%s status=%s size=%s file=%s",
            room_id,
            scope,
            status,
            size,
            snapshot.get("file_path"),
        )
        self._notify.on_finished(room_id, snapshot)
        if self.pages.currentIndex() in (PAGE_HISTORY, PAGE_OVERVIEW):
            self._refresh_history()
        if self.pages.currentIndex() == PAGE_TASKS:
            self._refresh_tasks()
        self._update_room_actions()
        self._refresh_summary()

    # ------------------------------------------------------------------
    # 后处理（无损封装）
    # ------------------------------------------------------------------
    def _on_postprocess_updated(self, recording_id: int, payload: dict) -> None:
        if self._shutdown_complete:
            # 退出收尾已完成后，丢弃迟到的后处理状态信号：其会覆盖“已停止…”
            # 最终状态提示（数据库状态由服务层照常落库，此处仅关闭 UI 刷新）。
            return
        status = str(payload.get("status") or "")
        error = str(payload.get("error") or "")
        output = str(payload.get("output_path") or "")
        if status == "completed":
            text = f"录制 #{recording_id} 封装完成"
            self.status_label.setText(f"{text}：{output}")
            self._show_toast(text, "success")
        elif status == "failed":
            text = f"录制 #{recording_id} 已完成，但格式封装失败"
            self.status_label.setText(f"{text}：{error}")
            self._show_toast(f"{text}（原始文件已保留）", "warning")
        elif status in ("pending", "processing"):
            self.status_label.setText(f"录制 #{recording_id} 正在封装…")
        current = self.pages.currentIndex()
        if current in (PAGE_HISTORY, PAGE_OVERVIEW):
            self._refresh_history()
        if current in (PAGE_TASKS, PAGE_OVERVIEW):
            self._refresh_tasks()
        self._refresh_summary()

    def _on_postprocess_detail_requested(self, recording_id: int) -> None:
        if self._database is None:
            show_info(self, "提示", "当前运行方式未提供数据库，无法查看封装详情。")
            return
        record = self._database.get_recording(int(recording_id))
        if record is None:
            show_warning(self, "记录不存在", f"找不到录制记录 #{recording_id}。")
            return
        record = self._database.attach_postprocess_to_recordings([record])[0]
        jobs: list[dict] = []
        if self._postprocess is not None:
            try:
                jobs = self._postprocess.list_jobs(int(recording_id))
            except Exception:  # noqa: BLE001 - 详情读取失败不应崩溃
                logger.exception("读取后处理任务失败 recording_id=%s", recording_id)
        dialog = PostProcessDetailDialog(record, jobs, self)
        dialog.exec()

    def _on_postprocess_retry_requested(self, recording_id: int) -> None:
        if self._postprocess is None:
            show_info(self, "提示", "后处理服务未启用，无法重新封装。")
            return
        try:
            queued = self._postprocess.retry(int(recording_id))
        except Exception as e:  # noqa: BLE001 - 失败必须明确反馈
            logger.exception("重新封装入队失败 recording_id=%s", recording_id)
            show_warning(self, "无法重新封装", f"重新封装失败：{e}")
            return
        if queued:
            self.status_label.setText(f"录制 #{recording_id} 已加入重新封装队列")
            self._show_toast("已加入重新封装队列", "info")
        else:
            self.status_label.setText(
                f"录制 #{recording_id} 未启动新的封装任务（可能正在进行或已完成）"
            )
            self._show_toast("封装正在进行或已完成，无需重复执行", "info")

    def _on_recording_error(self, room_id: int, message: str) -> None:
        # 兼容信号只负责状态栏文本；房间行与通知由结构化信号驱动。
        self.status_label.setText(f"直播间 {room_id} 录制错误: {message}")
        self._update_room_actions()
        self._refresh_summary()

    def _on_recording_error_info(self, room_id: int, payload: dict) -> None:
        if str(payload.get("phase") or "") == "start":
            self._manual_recording_rooms.discard(room_id)
        logger.warning(
            "房间 %s 录制错误 phase=%s category=%s retryable=%s",
            room_id,
            payload.get("phase"),
            payload.get("category"),
            payload.get("retryable"),
        )
        self._notify.on_error(room_id, payload)
        message = str(payload.get("message") or payload.get("error") or "")
        self.room_list.set_last_recording_result(
            room_id, f"录制错误：{message or payload.get('category') or '未知'}"[:120]
        )

    def _on_recording_reconnecting(self, room_id: int, snapshot: dict) -> None:
        attempt = snapshot.get("attempt", 1)
        max_attempts = snapshot.get("max_attempts", 1)
        self.room_list.set_recording_state(
            room_id,
            "reconnecting",
            attempt=int(attempt),
            max_attempts=int(max_attempts),
        )
        self.status_label.setText(
            f"直播间 {room_id} 录制中断，"
            f"{snapshot.get('delay_s', 0):.0f} 秒后自动续录"
            f"（第 {attempt}/{max_attempts} 次）"
        )
        logger.warning(
            "房间 %s 录制中断，准备第 %s 次自动续录: %s",
            room_id,
            snapshot.get("attempt"),
            snapshot.get("error"),
        )
        self._notify.on_reconnecting(room_id, snapshot)

    def _on_recording_recovered(self, room_id: int, snapshot: dict) -> None:
        logger.info(
            "房间 %s 录制已恢复（第 %s 次重连）",
            room_id,
            snapshot.get("attempt"),
        )
        self._notify.on_recovered(room_id, snapshot)

    def _room_display_name(self, room_id: int) -> str:
        try:
            room = self._service.get_room(room_id)
        except Exception:  # noqa: BLE001 - 名称解析失败不影响通知
            room = None
        if room is None:
            return str(room_id)
        return room.display_name or room.nickname or room.web_rid or str(room_id)

    def _on_auto_record_toggled(self, enabled: bool) -> None:
        self._auto_record = enabled
        if self._tray is not None:
            self._tray.set_auto_record(enabled)
        self.auto_record_toggled.emit(enabled)
        self.status_label.setText("自动录制已开启" if enabled else "自动录制已关闭")
        self._refresh_summary()

    # ------------------------------------------------------------------
    # 历史 / 目录
    # ------------------------------------------------------------------
    def _refresh_history(self) -> None:
        try:
            rows = self._recording.list_history(limit=500)
        except Exception:  # noqa: BLE001 - 历史读取失败不应影响录制
            logger.exception("读取录制历史失败")
            rows = []
        for row in rows:
            try:
                rid = row.get("id")
                row["cover_path"] = (
                    self._cover_service.history_path(int(rid)) if rid is not None else ""
                )
            except Exception:  # noqa: BLE001
                row["cover_path"] = ""
        self.history_page.set_records(rows)
        self.overview_page.set_recent(rows[:6])

    def _archive_dir(self) -> Optional[Path]:
        if self._settings_service is None:
            return None
        try:
            return self._settings_service.load().archive_root_dir
        except Exception:  # noqa: BLE001 - 设置读取失败时按未配置处理
            logger.warning("读取归档目录失败", exc_info=True)
            return None

    def _on_show_history(self) -> None:
        self._navigate(PAGE_HISTORY)

    def _on_open_recordings_dir(self) -> None:
        target = self._recording.output_dir
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            show_warning(self, "无法打开", f"录制目录不可用：{e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _on_open_log_dir(self) -> None:
        if self._log_dir is None:
            show_info(self, "提示", "当前运行方式未提供日志目录。")
            return
        try:
            self._log_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            show_warning(self, "无法打开", f"日志目录不可用：{e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._log_dir)))

    @staticmethod
    def _open_file(path: str) -> None:
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    @staticmethod
    def _open_file_folder(path: str) -> None:
        if not path:
            return
        folder = Path(path).parent
        if folder.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------
    def _on_settings_saved(self, saved: AppSettings) -> None:
        if self._on_settings_applied is not None:
            self._on_settings_applied(saved)
        self.status_label.setText("设置已保存")
        self.overview_page.set_environment(self._overview_environment())
        self._show_toast("设置已保存并生效", "success")

    def _on_open_settings(self) -> None:
        self._navigate(PAGE_SETTINGS)

    def _on_backup_database(self) -> None:
        if self._database is None:
            return
        backup_dir = self._database.db_path.parent / "backups"
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            show_warning(self, "无法备份", f"备份目录不可用：{e}")
            return
        default_name = backup_dir / f"app-backup-{datetime.now():%Y%m%d-%H%M%S}.db"
        path = choose_save_file(
            self,
            "备份数据库",
            str(default_name),
            ["SQLite 数据库 (*.db)"],
        )
        if not path:
            return
        target = Path(path)
        if target.exists() and not ask_confirm(
            self,
            "覆盖文件",
            "目标文件已存在，是否覆盖？",
            informative=str(target),
            ok_text="覆盖",
            cancel_text="取消",
            danger=True,
        ):
            return
        try:
            dest = self._database.backup_to(target)
        except Exception as e:  # noqa: BLE001 - 备份失败必须明确反馈
            logger.exception("数据库备份失败")
            show_warning(self, "备份失败", f"数据库备份失败：{e}")
            return
        show_info(self, "备份完成", f"数据库已备份到：\n{dest}")

    def _on_export_diagnostics(self) -> None:
        """用户主动导出诊断包；全程本地生成，不上传。"""
        if self._diagnostics_running:
            return
        if not ask_confirm(
            self,
            "导出诊断报告",
            "将生成一份仅保存在本机的诊断包，用于排查问题。",
            informative=(
                "包含：软件版本与运行环境、最近错误日志、FFmpeg 信息、"
                "数据库完整性检查结果。\n"
                "不包含：Cookie/令牌、完整直播流地址、数据库记录、"
                "用户名或私人路径。\n"
                "不会自动上传或发送到网络。"
            ),
            ok_text="继续导出",
            cancel_text="取消",
        ):
            return

        if self._database is not None:
            default_dir = self._database.db_path.parent / "diagnostics"
        elif self._log_dir is not None:
            default_dir = self._log_dir.parent / "diagnostics"
        else:
            default_dir = Path.cwd() / "diagnostics"
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            show_warning(self, "无法导出", f"诊断目录不可用：{e}")
            return
        path = choose_save_file(
            self,
            "导出诊断报告",
            str(default_dir / default_filename()),
            ["ZIP 压缩包 (*.zip)"],
        )
        if not path:
            return

        settings: Optional[AppSettings] = None
        if self._settings_service is not None:
            try:
                settings = self._settings_service.load()
            except Exception:  # noqa: BLE001 - 设置读取失败不阻断导出
                logger.debug("读取设置失败，诊断报告将省略配置摘要", exc_info=True)
        try:
            active_rooms = len(self._recording.active_rooms())
        except Exception:  # noqa: BLE001
            active_rooms = 0

        cancel_event = threading.Event()
        result: dict = {}
        data_dir = (
            self._database.db_path.parent
            if self._database is not None
            else (self._log_dir.parent if self._log_dir is not None else Path.cwd())
        )
        ffmpeg_path = settings.ffmpeg_path if settings is not None else ""

        def worker() -> None:
            try:
                result["path"] = build_diagnostics_zip(
                    Path(path),
                    app_version=__version__,
                    data_dir=data_dir,
                    log_dir=self._log_dir,
                    settings=settings,
                    ffmpeg_path=ffmpeg_path,
                    active_rooms=active_rooms,
                    frozen=bool(getattr(sys, "frozen", False)),
                    cancel_event=cancel_event,
                )
            except DiagnosticsCancelled:
                result["cancelled"] = True
            except Exception as e:  # noqa: BLE001 - 失败必须转为可读提示
                logger.exception("诊断导出失败")
                result["error"] = str(e)

        self._diagnostics_running = True
        progress = QProgressDialog("正在生成诊断报告…", "取消", 0, 0, self)
        progress.setWindowTitle("导出诊断报告")
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.canceled.connect(cancel_event.set)

        worker_thread = threading.Thread(
            target=worker, name="diagnostics-export", daemon=True
        )
        poll = QTimer(self)
        poll.setInterval(100)

        def check_finished() -> None:
            if worker_thread.is_alive():
                return
            poll.stop()
            self._diagnostics_running = False
            progress.close()
            if "path" in result:
                self.status_label.setText("诊断报告已导出")
                show_info(
                    self,
                    "导出完成",
                    f"诊断报告已保存到：\n{result['path']}",
                )
            elif result.get("cancelled"):
                self.status_label.setText("诊断导出已取消")
            else:
                show_warning(
                    self, "导出失败", result.get("error") or "未知错误"
                )

        poll.timeout.connect(check_finished)
        worker_thread.start()
        poll.start()
        progress.show()

    def _on_restore_database(self) -> None:
        if self._database is None:
            return
        start_dir = self._database.db_path.parent / "backups"
        path = choose_existing_file(
            self,
            "选择数据库备份",
            str(start_dir),
            ["SQLite 数据库 (*.db)", "所有文件 (*)"],
        )
        if not path:
            return
        backup_path = Path(path)
        ok, message = verify_sqlite(backup_path)
        if not ok:
            show_warning(
                self, "无法恢复", f"所选文件不是可用的数据库备份：\n{message}"
            )
            return
        if not ask_confirm(
            self,
            "确认恢复",
            "恢复将在退出并重新启动程序后生效。",
            informative=(
                "恢复前会自动为当前数据库创建安全副本；录制文件不会被删除。"
                "是否继续？"
            ),
            ok_text="安排恢复",
            cancel_text="取消",
        ):
            return
        try:
            prepare_restore(backup_path, self._database.db_path.parent)
        except (ValueError, OSError) as e:
            show_warning(self, "无法安排恢复", str(e))
            return
        show_info(
            self,
            "已安排恢复",
            "恢复请求已保存。请关闭并重新启动程序以完成恢复。",
        )

    # ------------------------------------------------------------------
    # 状态 / 主题
    # ------------------------------------------------------------------
    def _refresh_summary(self) -> None:
        rooms = self._service.get_rooms()
        monitoring = 0
        live = 0
        for room in rooms:
            if room.id is not None and self._service.is_monitoring(room.id):
                monitoring += 1
            state = getattr(room, "state", None)
            if getattr(state, "last_confirmed_room_state", "") == "LIVE":
                live += 1
        try:
            recording = len(self._recording.active_rooms())
        except Exception:  # noqa: BLE001
            recording = 0
        waiting_start = 0
        recording_errors = 0
        for room in rooms:
            if room.id is None:
                continue
            state = getattr(room, "state", None)
            active = self._recording.is_recording(room.id)
            if (
                getattr(state, "last_confirmed_room_state", "") == "LIVE"
                and not active
            ):
                waiting_start += 1
            if self.room_list.recording_state(room.id) == "failed":
                recording_errors += 1
        pp_pending = pp_processing = pp_failed = 0
        if self._postprocess is not None:
            try:
                for job in self._postprocess.latest_overview(limit=10000):
                    job_status = str(job.get("status") or "")
                    if job_status == "pending":
                        pp_pending += 1
                    elif job_status == "processing":
                        pp_processing += 1
                    elif job_status == "failed":
                        pp_failed += 1
            except Exception:  # noqa: BLE001 - 后处理统计失败不影响主界面
                logger.debug("读取后处理统计失败", exc_info=True)
        self.summary_label.setText(
            f"{len(rooms)} 个主播 · {monitoring} 监控中 · {recording} 录制中"
        )
        self.rooms_page.set_summary(len(rooms), monitoring, live, recording)
        self.sidebar.set_counts(monitoring, recording)
        self.connection_pill.setText(
            f"● {monitoring} 监控中 · {live} 直播中 · {recording} 录制中"
        )
        try:
            self.global_status_pill.setProperty(
                "state",
                "recording" if recording else ("live" if live else "idle"),
            )
            self.global_status_pill.style().unpolish(self.global_status_pill)
            self.global_status_pill.style().polish(self.global_status_pill)
        except Exception:  # noqa: BLE001
            pass
        self._refresh_monitor_page()
        self.overview_page.set_summary(
            len(rooms),
            monitoring,
            live,
            recording,
            auto_record=self._auto_record,
            tray_available=getattr(self, "_tray", None) is not None,
            waiting_start=waiting_start,
            recording_errors=recording_errors,
            postprocess_pending=pp_pending,
            postprocess_processing=pp_processing,
            postprocess_failed=pp_failed,
        )
        self._refresh_tasks()
        if self._tray is not None:
            self._tray.set_recording_count(recording)

    def _overview_environment(self) -> dict:
        info: dict = {
            "version": f"v{__version__} · Windows 桌面",
            "monitor_interval": "—",
            "ffmpeg": "—",
            "recordings_dir": "—",
            "data_dir": "—",
            "schema_version": "—",
            "disk_summary": "",
            "disk_text": "—",
            "disk_warning": False,
        }
        disk_target: Optional[Path] = None
        min_free_mb = 1024.0
        if self._settings_service is not None:
            try:
                current = self._settings_service.load()
                info["monitor_interval"] = f"{current.monitor_interval_s:g} 秒"
                ffmpeg = current.ffmpeg_path or "未配置"
                if len(ffmpeg) > 40:
                    ffmpeg = ffmpeg[:18] + "…" + ffmpeg[-19:]
                info["ffmpeg"] = ffmpeg
                disk_target = Path(current.recordings_dir)
                min_free_mb = max(float(current.min_free_mb), 1024.0)
            except Exception:  # noqa: BLE001 - 读取设置失败展示占位
                logger.debug("读取设置失败", exc_info=True)
        if self._recording is not None:
            try:
                info["recordings_dir"] = str(self._recording.output_dir)
                disk_target = Path(self._recording.output_dir)
            except Exception:  # noqa: BLE001
                pass
        if self._database is not None:
            data_dir = str(self._database.db_path.parent)
            if len(data_dir) > 40:
                data_dir = data_dir[:18] + "…" + data_dir[-19:]
            info["data_dir"] = data_dir
            info["schema_version"] = f"v{self._database.schema_version}"
            if disk_target is None:
                disk_target = self._database.db_path.parent
        if disk_target is not None:
            probe_path = disk_target
            while not probe_path.exists() and probe_path.parent != probe_path:
                probe_path = probe_path.parent
            try:
                usage = shutil.disk_usage(str(probe_path))
                free_bytes = int(usage.free)
                total_bytes = int(usage.total)
                free_mb = free_bytes / 1048576.0
                percent = (free_bytes / total_bytes * 100.0) if total_bytes else 0.0
                summary = (
                    f"可用 {self._format_bytes(free_bytes)} / "
                    f"{self._format_bytes(total_bytes)}（剩余 {percent:.1f}%）"
                )
                info["disk_summary"] = summary
                info["disk_text"] = summary
                info["disk_warning"] = bool(
                    total_bytes and free_mb < min_free_mb
                )
                if info["disk_warning"]:
                    info["disk_text"] = (
                        summary + f" · 低于安全阈值 {self._format_bytes(int(min_free_mb * 1048576))}"
                    )
            except OSError:
                logger.debug("读取磁盘空间失败 target=%s", disk_target, exc_info=True)
        return info

    def _refresh_overview(self) -> None:
        self._refresh_summary()
        self._refresh_history()
        summary = None
        service = getattr(self, "stats_service", None)
        if service is not None:
            try:
                summary = service.overview()
            except Exception:  # noqa: BLE001 - 统计失败只影响总览卡片
                logger.warning("读取录制统计概览失败", exc_info=True)
        self.overview_page.set_recording_stats(summary)
        self.overview_page.set_environment(self._overview_environment())

    @staticmethod
    def _format_bytes(size: int) -> str:
        value = float(max(0, size))
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if value < 1024 or unit == "TB":
                return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            value /= 1024
        return f"{value:.1f} TB"

    @staticmethod
    def _format_speed(bps: float) -> str:
        if bps <= 0:
            return "0 B/s"
        return f"{MainWindow._format_bytes(int(bps))}/s"

    @staticmethod
    def _format_duration(seconds: int) -> str:
        if seconds <= 0:
            return "00:00:00"
        hours, remainder = divmod(int(seconds), 3600)
        minutes, secs = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"

    def _refresh_tasks(self) -> None:
        if self._recording is None:
            self.tasks_page.set_rows([])
            self.tasks_page.set_summary(0, "—", "—")
            self.overview_page.set_tasks([])
            return
        try:
            active = self._recording.active_rooms()
        except Exception:  # noqa: BLE001 - 任务页刷新失败不应影响录制
            logger.exception("读取活动录制任务失败")
            return
        rooms = {room.id: room for room in self._service.get_rooms()}
        rows: list[dict] = []
        total_bytes = 0
        speed_total = 0.0
        speed_count = 0
        for room_id in active:
            metrics = self._recording.metrics_snapshot(room_id) or {}
            room = rooms.get(room_id)
            segments = int(metrics.get("session_segments") or 0)
            segment_seconds = int(metrics.get("segment_seconds") or 0)
            session_bytes = int(metrics.get("session_bytes") or 0)
            bps = float(metrics.get("write_speed_bps") or 0.0)
            reconnect = metrics.get("status") == "reconnecting"
            attempts = int(metrics.get("attempts") or 0)
            max_attempts = int(metrics.get("max_attempts") or 0)
            rows.append(
                {
                    "display_name": getattr(room, "display_name", "") or "",
                    "web_rid": getattr(room, "web_rid", "") or "",
                    "status": "重连中" if reconnect else "录制中",
                    "duration": self._format_duration(
                        segments * segment_seconds
                    ),
                    "session_bytes_text": self._format_bytes(session_bytes),
                    "speed_text": "—" if reconnect else self._format_speed(bps),
                    "health": _HEALTH_LABELS.get(
                        str(metrics.get("health") or ""), "—"
                    ),
                    "attempts": (
                        f"{attempts}/{max_attempts}" if max_attempts else "0"
                    ),
                    "file_path": str(metrics.get("file_path") or "—"),
                }
            )
            total_bytes += session_bytes
            if not reconnect and bps > 0:
                speed_total += bps
                speed_count += 1
        self.tasks_page.set_rows(rows)
        self.tasks_page.set_summary(
            len(rows),
            self._format_bytes(total_bytes),
            self._format_speed(speed_total / speed_count) if speed_count else "—",
        )
        self.overview_page.set_tasks(rows)
        self._refresh_postprocess_rows()

    def _refresh_postprocess_rows(self) -> None:
        if self._postprocess is None:
            self.tasks_page.set_postprocess_rows([])
            return
        try:
            jobs = self._postprocess.latest_overview(limit=100)
        except Exception:  # noqa: BLE001 - 后处理状态读取失败不影响录制
            logger.exception("读取后处理任务概览失败")
            return
        rows: list[dict] = []
        for job in jobs:
            rec_status = str(job.get("recording_status") or "")
            pp_status = str(job.get("status") or "")
            if pp_status in ("pending", "processing"):
                text, tone = "正在封装", "accent"
            elif pp_status == "completed":
                text, tone = "封装完成", "success"
            elif pp_status == "failed":
                if rec_status == "completed":
                    text, tone = "录制已完成，格式封装失败", "danger"
                else:
                    text, tone = "格式封装失败", "danger"
            else:
                text, tone = pp_status or "—", "neutral"
            name = (
                str(job.get("display_name_snapshot") or "").strip()
                or str(job.get("web_rid_snapshot") or "").strip()
                or "（未知主播）"
            )
            output = str(job.get("output_path") or "")
            can_retry = (
                rec_status == "completed"
                and pp_status not in ("pending", "processing")
                and not (
                    pp_status == "completed"
                    and output
                    and Path(output).is_file()
                )
            )
            rows.append(
                {
                    "recording_id": job.get("recording_id"),
                    "title": f"{name} · #{job.get('recording_id')}",
                    "status_text": text,
                    "tone": tone,
                    "container": job.get("container") or "—",
                    "output_path": output or "—",
                    "error": job.get("error") or "—",
                    "has_job": True,
                    "source_path": str(
                        job.get("source_path")
                        or job.get("recording_file_path")
                        or ""
                    ),
                    "can_retry": can_retry,
                }
            )
        self.postprocess_page.set_rows(rows)
        self.tasks_page.set_postprocess_rows(rows)
        self.about_page.set_info(self._about_info())

    def _on_recording_cover_ready(self, recording_id: int, path: str) -> None:
        """历史封面快照就绪：若历史页可见则刷新封面列，不阻塞录制与其它页面。"""
        if self.isVisible() and self.pages.currentIndex() == PAGE_HISTORY:
            self._refresh_history()

    def _on_cover_changed(self, kind: str, room_id: int) -> None:
        """封面/头像后台缓存更新后合并刷新 UI（50ms 去抖）。"""
        if self._cover_refresh_timer is None:
            self._cover_refresh_timer = QTimer(self)
            self._cover_refresh_timer.setSingleShot(True)
            self._cover_refresh_timer.setInterval(50)
            self._cover_refresh_timer.timeout.connect(self._refresh_cover_views)
        self._cover_refresh_timer.start()

    def _refresh_cover_views(self) -> None:
        try:
            for room in self._service.get_rooms():
                if room.id is None:
                    continue
                avatar = self._cover_service.current_path("avatar", int(room.id))
                if avatar:
                    self.room_list.set_avatar_path(int(room.id), avatar)
        except Exception:  # noqa: BLE001
            logger.debug("刷新主播头像失败", exc_info=True)
        if self.isVisible() and self.pages.currentIndex() == PAGE_MONITOR:
            self._refresh_monitor_page()

    def _room_is_live(self, room) -> bool:
        state = getattr(room, "state", None)
        return getattr(state, "last_confirmed_room_state", "") == "LIVE"

    def _refresh_monitor_page(self) -> None:
        rooms_data: list[dict] = []
        try:
            rooms = self._service.get_rooms()
        except Exception:  # noqa: BLE001
            rooms = []
        for room in rooms:
            if room.id is None:
                continue
            rid = int(room.id)
            state = getattr(room, "state", None)
            is_live = self._room_is_live(room)
            rooms_data.append(
                {
                    "room_id": rid,
                    "display_name": getattr(room, "display_name", "")
                    or getattr(room, "nickname", "")
                    or str(room.web_rid),
                    "web_rid": str(getattr(room, "web_rid", "") or ""),
                    "title": getattr(state, "title", "") or "",
                    "is_live": is_live,
                    # 读取 UI 已同步的缓存状态，避免在同一刷新周期重复跨线程查询任务状态。
                    "is_monitoring": self.room_list.monitoring(rid),
                    "is_recording": self.room_list.recording(rid),
                    "cover_path": self._cover_service.current_path("cover", rid)
                    if is_live
                    else "",
                    "avatar_path": self._cover_service.current_path("avatar", rid),
                }
            )
        self.monitor_page.set_rooms(rooms_data)

    def _about_info(self) -> dict:
        from platform import python_version
        from PySide6 import __version__ as pyside_version

        schema = "未知"
        if self._database is not None:
            try:
                schema = f"v{int(getattr(self._database, 'schema_version', 0))}"
            except Exception:  # noqa: BLE001
                schema = "未知"
        ffmpeg = "未配置"
        if self._settings_service is not None:
            try:
                ffmpeg = str(self._settings_service.load().ffmpeg_path or "自动检测")
            except Exception:  # noqa: BLE001
                pass
        return {
            "version": __version__,
            "python": python_version(),
            "qt": f"Qt {getattr(__import__('PySide6.QtCore', fromlist=['qVersion']), 'qVersion')()} / PySide6 {pyside_version}",
            "schema": schema,
            "data_dir": str(self._database.db_path.parent)
            if self._database is not None
            else (str(self._data_dir) if self._data_dir else "—"),
            "recordings_dir": str(self._recording.output_dir)
            if self._recording is not None
            else "—",
            "ffmpeg": ffmpeg,
        }

    def _refresh_about_info(self) -> None:
        try:
            self.about_page.set_info(self._about_info())
        except Exception:  # noqa: BLE001 - 关于页信息失败不影响主业务
            logger.debug("刷新关于页信息失败", exc_info=True)

    def _on_tasks_tick(self) -> None:
        # 窗口隐藏（最小化到托盘、关闭收尾或测试夹具未显示窗口）时不刷新，
        # 避免隐藏窗口持续查询数据库与重绘列表。
        if not self.isVisible():
            return
        current = self.pages.currentIndex()
        if current in (PAGE_TASKS, PAGE_OVERVIEW, PAGE_POSTPROCESS):
            self._refresh_tasks()
        if current == PAGE_MONITOR:
            self._refresh_monitor_page()
        if current == PAGE_OVERVIEW:
            self._refresh_summary()

    def _on_theme_changed(self, _effective: str) -> None:
        self._apply_theme()

    def _apply_theme(self) -> None:
        tokens = self._theme.tokens
        self.sidebar.set_theme_tokens(tokens)
        self.sidebar.set_theme_mode(self._theme.mode)
        self.overview_page.set_theme_tokens(tokens)
        self.rooms_page.set_theme_tokens(tokens)
        self.monitor_page.set_theme_tokens(tokens)
        self.tasks_page.set_theme_tokens(tokens)
        self.history_page.set_theme_tokens(tokens)
        self.postprocess_page.set_theme_tokens(tokens)
        self.about_page.set_theme_tokens(tokens)
        if self.library_page is not None:
            self.library_page.set_theme_tokens(tokens)
        if getattr(self, "automation_page", None) is not None and hasattr(
            self.automation_page, "set_theme_tokens"
        ):
            self.automation_page.set_theme_tokens(tokens)
        if getattr(self, "stats_page", None) is not None and hasattr(
            self.stats_page, "set_theme_tokens"
        ):
            self.stats_page.set_theme_tokens(tokens)
        self.logs_page.set_theme_tokens(tokens)
        if self.settings_page is not None:
            self.settings_page.set_theme_tokens(tokens)
            self.settings_page.sync_theme()
        self.btn_top_refresh.setIcon(
            icons.icon("refresh", tokens.text_secondary, 15)
        )
        self._toast.set_theme_tokens(tokens)
        self.sidebar.set_theme_note(self._theme.effective_label())
        trace_window(self, "theme_applied", theme=self._theme.effective_label())
        QTimer.singleShot(0, lambda: self._theme.refresh_title_bar(self))

    def detach_logging(self) -> None:
        """解除日志桥接，必须在窗口销毁前调用。"""
        self._log_bridge.close()

    def dispose(self) -> None:
        """应用退出时释放托盘与日志桥接（可重复调用）。"""
        if getattr(self, "_tasks_timer", None) is not None:
            self._tasks_timer.stop()
        if getattr(self, "_cover_refresh_timer", None) is not None:
            self._cover_refresh_timer.stop()
        if getattr(self, "_owns_cover_service", False):
            try:
                self._cover_service.shutdown()
            except Exception:  # noqa: BLE001
                pass
        self._notify.dispose()
        if self._tray is not None:
            self._tray.dispose()
            self._tray = None
        self.detach_logging()

    # ------------------------------------------------------------------
    # 窗口事件
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._theme.refresh_title_bar(self)
        trace_window(self, "show")

    def hideEvent(self, event) -> None:  # type: ignore[override]
        trace_window(self, "hide")
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        # v2 响应式侧栏：窗口宽度 < 1100px 时自动收窄为 64px 图标态。
        sidebar = getattr(self, "sidebar", None)
        if sidebar is not None:
            compact = self.width() < LAYOUT.COMPACT_BREAKPOINT
            if compact != self._compact_mode:
                self._compact_mode = compact
                sidebar.set_collapsed(compact, animate=False)
        central = self.centralWidget()
        if self._closing_overlay is not None and central is not None:
            self._closing_overlay.setGeometry(central.geometry())
        if getattr(self, "_toast", None) is not None and self._toast.isVisible():
            self._toast.reposition()

    def changeEvent(self, event) -> None:  # type: ignore[override]
        if event.type() == QEvent.Type.WindowStateChange:
            trace_window(
                self,
                "window_state_change",
                minimized=self.isMinimized(),
                maximized=self.isMaximized(),
            )
            if (
                self.isMinimized()
                and self._tray is not None
                and not self._closing
            ):
                QTimer.singleShot(0, self._hide_to_tray)
        elif event.type() == QEvent.Type.ScreenChangeInternal:
            trace_window(self, "screen_change")
        super().changeEvent(event)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        logger.info(
            "收到关闭请求：已完成=%s 已开始=%s 可见=%s 最小化=%s",
            self._shutdown_complete,
            self._shutdown_started,
            self.isVisible(),
            self.isMinimized(),
        )
        trace_window(
            self,
            "close_requested",
            shutdown_complete=self._shutdown_complete,
            shutdown_started=self._shutdown_started,
        )
        if self._shutdown_complete:
            event.accept()
            return
        if self._shutdown_started:
            # 关闭已在后台进行，忽略重复关闭请求，避免并发停止。
            trace_window(self, "close_ignored_duplicate")
            event.ignore()
            return
        active = []
        try:
            active = self._recording.active_rooms()
        except Exception:  # noqa: BLE001
            logger.debug("读取活动录制失败", exc_info=True)
        if active and not self.isVisible():
            # 确认框以主窗口为父：窗口隐藏（例如最小化到托盘）时先恢复，
            # 否则对话框可能出现在屏幕外，用户看不到也无法确认退出。
            logger.info("关闭前恢复隐藏的主窗口，以便显示退出确认")
            self._restore_window()
        if active and not ask_confirm(
            self,
            "退出前停止录制",
            f"当前有 {len(active)} 个直播间正在录制。",
            informative="退出会安全停止录制并完成文件收尾，已录制的文件不会删除。",
            ok_text="停止录制并退出",
            cancel_text="继续录制",
            danger=True,
        ):
            trace_window(self, "close_cancelled", active=len(active))
            event.ignore()
            return

        self._closing = True
        self._shutdown_started = True
        self._tasks_timer.stop()
        trace_window(self, "close_accepted", active=len(active))
        logger.info("主窗口关闭，开始后台退出（录制中房间=%s）", active)
        # 后台停止期间保持窗口可见并给出明确状态，避免用户误以为程序卡死。
        if not self.isVisible():
            self._restore_window()
        self.status_label.setText("正在停止录制与监控，请稍候（最长约 30 秒）…")
        central = self.centralWidget()
        if central is not None:
            central.setEnabled(False)
        # 覆盖式提示：保留原有的整窗禁用语义，同时明确告知“正在退出”，
        # 避免灰色禁用态被误判为窗口空白或卡死。
        self._show_closing_overlay()
        event.ignore()
        self._shutdown_thread = threading.Thread(
            target=self._shutdown_worker,
            name="dlr-gui-shutdown",
            daemon=True,
        )
        self._shutdown_thread.start()
        logger.info("关闭收尾线程已启动")
        # 关闭没有硬性上限：超过 30 秒时只提示与记录，不强行终止数据库或录制进程。
        QTimer.singleShot(30_000, self._on_shutdown_slow)

    def _on_shutdown_slow(self) -> None:
        """关闭收尾超过 30 秒时的可观测提示（不强制中断后台清理）。"""
        if self._shutdown_complete:
            return
        thread = self._shutdown_thread
        logger.warning(
            "关闭收尾超过 30 秒仍在进行（线程存活=%s），继续等待",
            bool(thread is not None and thread.is_alive()),
        )
        self.status_label.setText("仍在停止录制与监控，请稍候…")
        QTimer.singleShot(30_000, self._on_shutdown_slow)

    def _show_closing_overlay(self) -> None:
        """关闭收尾期间显示覆盖层，明确“正在退出”而不是空白/卡死。"""
        central = self.centralWidget()
        if central is None or self._closing_overlay is not None:
            return
        # 覆盖层挂在主窗口上而非 central 下，避免继承“禁用”状态导致进度条不刷新。
        overlay = QFrame(self)
        overlay.setObjectName("ClosingOverlay")
        layout = QVBoxLayout(overlay)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(14)
        label = QLabel("正在安全停止录制与监控，请稍候…", overlay)
        label.setObjectName("ClosingOverlayText")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar = QProgressBar(overlay)
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedWidth(240)
        layout.addWidget(label)
        layout.addWidget(bar, alignment=Qt.AlignmentFlag.AlignCenter)
        overlay.setGeometry(central.geometry())
        overlay.raise_()
        overlay.show()
        self._closing_overlay = overlay
        trace_window(self, "closing_overlay_shown")

    def _remove_closing_overlay(self) -> None:
        overlay = self._closing_overlay
        if overlay is None:
            return
        self._closing_overlay = None
        try:
            overlay.hide()
            overlay.deleteLater()
        except Exception:  # noqa: BLE001 - 退出路径不得因 UI 清理失败中断
            logger.debug("移除关闭覆盖层失败", exc_info=True)
        trace_window(self, "closing_overlay_removed")

    def _shutdown_worker(self) -> None:
        """在后台线程停止录制与监控；结果经 QueuedConnection 回到主线程。"""
        started = time.monotonic()
        ok = True
        logger.info("关闭收尾开始")
        try:
            self._recording.shutdown()
        except Exception:  # noqa: BLE001 - 退出路径必须继续清理
            logger.exception("停止录制服务失败")
            ok = False
        logger.info("停止录制服务完成 耗时=%.2fs", time.monotonic() - started)
        stage = time.monotonic()
        try:
            self._service.shutdown()
        except Exception:  # noqa: BLE001
            logger.exception("停止监控服务失败")
            ok = False
        logger.info(
            "停止监控服务完成 耗时=%.2fs 总耗时=%.2fs",
            time.monotonic() - stage,
            time.monotonic() - started,
        )
        self.shutdown_finished.emit(ok)

    def _on_shutdown_finished(self, ok: bool) -> None:
        self._shutdown_ok = ok
        self._shutdown_complete = True
        logger.info("关闭收尾完成 ok=%s", ok)
        trace_window(self, "close_finished", ok=ok)
        self._remove_closing_overlay()
        central = self.centralWidget()
        if central is not None:
            central.setEnabled(True)
        self.status_label.setText(
            "已停止录制与监控，正在退出…" if ok else "停止过程中出现异常，详见日志"
        )
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()
