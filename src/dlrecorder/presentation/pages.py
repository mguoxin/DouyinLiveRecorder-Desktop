"""主窗口页面：侧边栏、直播间、录制历史、运行日志与设置。"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..application.settings_service import AppSettings, SettingsService
from . import icons
from .metrics_panel import MetricsPanel
from .theme import LIGHT, ThemeManager, ThemeTokens
from .widgets import (
    EmptyState,
    LogWidget,
    RoomListWidget,
    SettingsPanel,
    ToggleSwitch,
    populate_history_table,
    style_history_table,
)


def _title_block(
    title: str, subtitle: str, eyebrow: str = ""
) -> QVBoxLayout:
    layout = QVBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(3)
    if eyebrow:
        eyebrow_label = QLabel(eyebrow.upper())
        eyebrow_label.setObjectName("PageEyebrow")
        layout.addWidget(eyebrow_label)
    title_label = QLabel(title)
    title_label.setObjectName("PageTitle")
    layout.addWidget(title_label)
    subtitle_label = QLabel(subtitle)
    subtitle_label.setObjectName("PageSubtitle")
    subtitle_label.setWordWrap(True)
    layout.addWidget(subtitle_label)
    return layout


def _page_header(
    title: str, subtitle: str, actions: list[QWidget], eyebrow: str = ""
) -> QWidget:
    header = QWidget()
    layout = QHBoxLayout(header)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    layout.addLayout(_title_block(title, subtitle, eyebrow), 1)
    for action in actions:
        layout.addWidget(action)
    return header


def _divider() -> QFrame:
    divider = QFrame()
    divider.setObjectName("VDivider")
    divider.setFixedWidth(1)
    divider.setFixedHeight(22)
    return divider


def _card() -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("Card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(1, 1, 1, 1)
    layout.setSpacing(0)
    return card, layout


class _MetricCard(QFrame):
    """顶栏指标卡：标题、数值与说明，样式由主题令牌驱动。"""

    def __init__(self, title: str, hint: str, icon_name: str, tone: str) -> None:
        super().__init__()
        self.setProperty("MetricCard", True)
        self.setMinimumHeight(86)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        title_label = QLabel(title)
        title_label.setProperty("MetricTitle", True)
        top.addWidget(title_label, 1)
        self.icon_label = QLabel()
        self.icon_label.setProperty("MetricIcon", tone)
        top.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(top)

        self.value_label = QLabel("0")
        self.value_label.setProperty("MetricValue", True)
        layout.addWidget(self.value_label)

        hint_label = QLabel(hint)
        hint_label.setProperty("MetricHint", True)
        layout.addWidget(hint_label)
        self._icon_name = icon_name

    def set_value(self, value: str) -> None:
        self.value_label.setText(value)

    def apply_theme(self, tokens: ThemeTokens, tone: str) -> None:
        color = {
            "accent": tokens.accent_fg,
            "success": tokens.success,
            "warning": tokens.warning,
            "info": tokens.info,
        }.get(tone, tokens.text_secondary)
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, color, 16))


class Sidebar(QWidget):
    """左侧固定导航：品牌、页面入口、托盘状态与主题切换。"""

    page_selected = Signal(int)
    theme_mode_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(232)
        self._tokens: ThemeTokens = LIGHT
        self._nav_buttons: list[QPushButton] = []
        self._theme_buttons: dict[str, QPushButton] = {}
        self._nav_specs = (
            ("rooms", "主播监控"),
            ("record", "录制任务"),
            ("history", "录制历史"),
            ("library", "录制库"),
            ("automation", "自动化"),
            ("stats", "统计"),
            ("logs", "运行日志"),
            ("settings", "设置"),
        )

        # 内容放入滚动区：窗口高度接近最小值或高 DPI 放大时，
        # 固定布局会被压缩导致托盘状态卡文字重叠，滚动可保持原始行高。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("SidebarScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        content = QWidget()
        content.setObjectName("SidebarContent")
        self._scroll.setWidget(content)
        outer.addWidget(self._scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(14, 20, 14, 14)
        layout.setSpacing(5)

        brand = QWidget()
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(5, 0, 0, 0)
        brand_layout.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(icons.logo_pixmap(38))
        logo.setFixedSize(38, 38)
        brand_layout.addWidget(logo)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        title = QLabel("抖音直播录制")
        title.setObjectName("BrandTitle")
        subtitle = QLabel("DOUYIN LIVE RECORDER")
        subtitle.setObjectName("BrandSubtitle")
        brand_text.addWidget(title)
        brand_text.addWidget(subtitle)
        brand_layout.addLayout(brand_text, 1)
        layout.addWidget(brand)

        layout.addSpacing(22)
        section = QLabel("工作台")
        section.setObjectName("SidebarSection")
        layout.addWidget(section)
        layout.addSpacing(6)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for index, (icon_name, label) in enumerate(self._nav_specs):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("nav", True)
            button.setIconSize(QSize(18, 18))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, page=index: self.page_selected.emit(page)
            )
            self._group.addButton(button, index)
            self._nav_buttons.append(button)
            layout.addWidget(button)

        layout.addStretch(1)

        # 托盘状态卡（对应 BiliRecorder 的托盘状态卡片）
        self.tray_card = QFrame()
        self.tray_card.setObjectName("TrayCard")
        tray_layout = QVBoxLayout(self.tray_card)
        tray_layout.setContentsMargins(12, 11, 12, 11)
        tray_layout.setSpacing(6)
        tray_top = QHBoxLayout()
        tray_top.setSpacing(7)
        tray_icon = QLabel()
        tray_icon.setPixmap(icons.pixmap("tray", LIGHT.text_secondary, 15))
        self._tray_icon = tray_icon
        tray_top.addWidget(tray_icon)
        tray_title = QLabel("托盘状态")
        tray_title.setObjectName("TrayCardTitle")
        tray_top.addWidget(tray_title, 1)
        self.tray_dot = QLabel()
        self.tray_dot.setFixedSize(7, 7)
        tray_top.addWidget(self.tray_dot)
        tray_layout.addLayout(tray_top)
        self.tray_label = QLabel("正在检查系统托盘…")
        self.tray_label.setObjectName("TrayCardText")
        self.tray_label.setWordWrap(True)
        tray_layout.addWidget(self.tray_label)
        self.tray_stats = QLabel("0 个录制 · 0 个监控")
        self.tray_stats.setObjectName("TrayCardStats")
        tray_layout.addWidget(self.tray_stats)
        layout.addWidget(self.tray_card)
        layout.addSpacing(10)

        # 主题切换（跟随系统 / 浅色 / 深色）
        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(4, 0, 4, 0)
        theme_caption = QLabel("外观")
        theme_caption.setObjectName("Muted")
        theme_row.addWidget(theme_caption, 1)
        switch = QFrame()
        switch.setObjectName("ThemeSwitch")
        switch_layout = QHBoxLayout(switch)
        switch_layout.setContentsMargins(2, 2, 2, 2)
        switch_layout.setSpacing(1)
        theme_group = QButtonGroup(self)
        theme_group.setExclusive(True)
        for mode, icon_name, tooltip in (
            ("system", "system", "跟随系统"),
            ("light", "sun", "浅色"),
            ("dark", "moon", "深色"),
        ):
            button = QPushButton()
            button.setCheckable(True)
            button.setProperty("theme", True)
            button.setFixedSize(28, 24)
            button.setIconSize(QSize(14, 14))
            button.setToolTip(tooltip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, value=mode: self.theme_mode_requested.emit(
                    value
                )
            )
            theme_group.addButton(button)
            self._theme_buttons[mode] = button
            switch_layout.addWidget(button)
        theme_row.addWidget(switch)
        layout.addLayout(theme_row)
        self.theme_label = QLabel("跟随系统")
        self.theme_label.setObjectName("Muted")
        self.theme_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.theme_label)
        layout.addSpacing(4)
        self.version_label = QLabel(f"v{__version__} · Windows 桌面")
        self.version_label.setObjectName("SidebarVersion")
        layout.addWidget(self.version_label)

    def set_current(self, index: int) -> None:
        button = self._group.button(index)
        if button is not None:
            button.setChecked(True)

    def set_theme_mode(self, mode: str) -> None:
        button = self._theme_buttons.get(mode)
        if button is not None:
            button.setChecked(True)

    def set_theme_note(self, text: str) -> None:
        self.theme_label.setText(text)

    def set_tray_note(self, text: str) -> None:
        self.tray_label.setText(text or "系统托盘不可用")
        self._apply_tray_dot()

    def set_counts(self, monitoring: int, recording: int) -> None:
        self.tray_stats.setText(f"{recording} 个录制 · {monitoring} 个监控")

    def _apply_tray_dot(self) -> None:
        available = "不可用" not in self.tray_label.text()
        color = self._tokens.success if available else self._tokens.text_muted
        self.tray_dot.setPixmap(icons.pixmap("record", color, 9))

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        for button, (icon_name, _label) in zip(self._nav_buttons, self._nav_specs):
            button.setIcon(
                icons.stateful_icon(
                    icon_name,
                    tokens.text_secondary,
                    tokens.accent_fg,
                    tokens.text_muted,
                    18,
                )
            )
        for mode, icon_name in (
            ("system", "system"),
            ("light", "sun"),
            ("dark", "moon"),
        ):
            button = self._theme_buttons.get(mode)
            if button is not None:
                button.setIcon(
                    icons.stateful_icon(
                        icon_name,
                        tokens.text_muted,
                        tokens.accent_fg,
                        tokens.text_muted,
                        14,
                    )
                )
        self._tray_icon.setPixmap(icons.pixmap("tray", tokens.text_secondary, 15))
        self._apply_tray_dot()


class RoomsPage(QWidget):
    """直播间管理页。"""

    add_requested = Signal()
    edit_requested = Signal()
    remove_requested = Signal()
    monitor_toggle_requested = Signal()
    record_toggle_requested = Signal()
    open_dir_requested = Signal()
    auto_record_changed = Signal(bool)
    selection_changed = Signal()

    def __init__(self, auto_record: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(16)

        self.btn_add = QPushButton("添加主播")
        self.btn_add.setProperty("variant", "primary")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir = QPushButton("打开录制目录")
        self.btn_open_dir.setProperty("variant", "secondary")
        self.btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            _page_header(
                "主播监控",
                "集中查看主播直播状态、监控与录制进度；未配置 Cookie 也可匿名监控。",
                [self.btn_open_dir, self.btn_add],
                eyebrow="Live Monitor",
            )
        )

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(12)
        self.metric_rooms = _MetricCard("监控中的主播", "正在轮询直播状态", "network", "accent")
        self.metric_live = _MetricCard("正在直播", "最近一次解析确认开播", "play", "warning")
        self.metric_recording = _MetricCard("正在录制", "含自动续录中的任务", "record", "success")
        self.metric_total = _MetricCard("主播总数", "本地监控列表", "rooms", "info")
        for card in (
            self.metric_rooms,
            self.metric_live,
            self.metric_recording,
            self.metric_total,
        ):
            metrics_row.addWidget(card, 1)
        layout.addLayout(metrics_row)

        action_card, action_layout = _card()
        action_card.setObjectName("ToolbarCard")
        action_row = QHBoxLayout()
        action_row.setContentsMargins(12, 8, 12, 8)
        action_row.setSpacing(8)
        self.selection_label = QLabel("选择主播后可执行操作")
        self.selection_label.setObjectName("Secondary")
        self.selection_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.selection_label.setMinimumWidth(0)
        action_row.addWidget(self.selection_label, 1)

        self.btn_edit = QPushButton("编辑")
        self.btn_remove = QPushButton("删除")
        self.btn_remove.setProperty("variant", "danger")
        self.btn_monitor = QPushButton("开始监控")
        self.btn_record = QPushButton("开始录制")
        for button in (
            self.btn_edit,
            self.btn_remove,
            self.btn_monitor,
            self.btn_record,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        action_row.addWidget(self.btn_edit)
        action_row.addWidget(self.btn_remove)
        action_row.addWidget(_divider())
        action_row.addWidget(self.btn_monitor)
        action_row.addWidget(self.btn_record)
        action_row.addWidget(_divider())
        self.chk_auto_record = ToggleSwitch("自动录制")
        self.chk_auto_record.setChecked(auto_record)
        action_row.addWidget(self.chk_auto_record)
        action_layout.addLayout(action_row)
        layout.addWidget(action_card)

        content_card, content_layout = _card()
        self.room_list = RoomListWidget()
        self.empty_state = EmptyState(
            "还没有直播间",
            "添加一个抖音直播间，开始监控开播状态并自动录制。",
            action_text="添加直播间",
        )
        self.stack = QStackedWidget()
        self.stack.addWidget(self.room_list)
        self.stack.addWidget(self.empty_state)
        content_layout.addWidget(self.stack)
        layout.addWidget(content_card, 1)

        self.metrics_panel = MetricsPanel()
        self.metrics_panel.hide()
        layout.addWidget(self.metrics_panel)
        self._metrics_provider: Optional[Callable[[int], Optional[dict]]] = None
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(1000)
        self._metrics_timer.timeout.connect(self._refresh_metrics)

        hint = QLabel("双击主播可编辑，右键查看更多操作。录制文件不会被自动删除。")
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        self.btn_add.clicked.connect(self.add_requested.emit)
        self.btn_open_dir.clicked.connect(self.open_dir_requested.emit)
        self.btn_edit.clicked.connect(self.edit_requested.emit)
        self.btn_remove.clicked.connect(self.remove_requested.emit)
        self.btn_monitor.clicked.connect(self.monitor_toggle_requested.emit)
        self.btn_record.clicked.connect(self.record_toggle_requested.emit)
        self.chk_auto_record.toggled.connect(self.auto_record_changed.emit)
        self.empty_state.action_requested.connect(self.add_requested.emit)

        self.room_list.itemSelectionChanged.connect(self._on_selection_changed)
        self.room_list.itemDoubleClicked.connect(
            lambda _item: self.edit_requested.emit()
        )
        self.room_list.customContextMenuRequested.connect(self._show_context_menu)
        self.room_list.model().rowsInserted.connect(
            lambda *_args: self._sync_empty_state()
        )
        self.room_list.model().rowsRemoved.connect(
            lambda *_args: self._sync_empty_state()
        )

        self.set_action_state(False, False, False)
        self._sync_empty_state()

    # ---------- 状态 ----------
    def _on_selection_changed(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            self.selection_label.setText("选择直播间后可执行操作")
            self.selection_label.setToolTip("")
            # 清空选中后重置面板状态：下次选中默认展开。
            self.metrics_panel.set_collapsed(False)
            self.metrics_panel.hide()
            self._metrics_timer.stop()
        else:
            name = self.room_list.selected_display_name()
            self.selection_label.setText(f"已选择：{name}")
            self.selection_label.setToolTip(name)
            if not self.metrics_panel.isVisible():
                self.metrics_panel.set_collapsed(False)
                self.metrics_panel.show()
            self._refresh_metrics()
            if self.isVisible():
                self._metrics_timer.start()
        self.selection_changed.emit()

    def set_metrics_provider(
        self, provider: Optional[Callable[[int], Optional[dict]]]
    ) -> None:
        """注入指标查询函数（通常是 RecordingService.metrics_snapshot）。"""
        self._metrics_provider = provider
        self._refresh_metrics()

    def set_summary(
        self, total: int, monitoring: int, live: int, recording: int
    ) -> None:
        """更新页面顶部四张指标卡。"""
        self.metric_rooms.set_value(str(monitoring))
        self.metric_live.set_value(str(live))
        self.metric_recording.set_value(str(recording))
        self.metric_total.set_value(str(total))

    def _refresh_metrics(self) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is None or self._metrics_provider is None:
            self.metrics_panel.update_metrics(None)
            return
        try:
            self.metrics_panel.update_metrics(self._metrics_provider(room_id))
        except Exception:  # noqa: BLE001 - 指标异常不得影响列表
            self.metrics_panel.update_metrics(None)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        if self.room_list.selected_room_id() is not None:
            self._refresh_metrics()
            self._metrics_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().hideEvent(event)
        self._metrics_timer.stop()

    def set_action_state(
        self, has_selection: bool, monitoring: bool, recording: bool
    ) -> None:
        for button in (
            self.btn_edit,
            self.btn_remove,
            self.btn_monitor,
            self.btn_record,
        ):
            button.setEnabled(has_selection)
        self.btn_monitor.setText("停止监控" if monitoring else "开始监控")
        self.btn_record.setText("停止录制" if recording else "开始录制")
        self._refresh_action_icons(monitoring, recording)

    def _sync_empty_state(self) -> None:
        self.stack.setCurrentWidget(
            self.room_list if self.room_list.rowCount() else self.empty_state
        )

    def refresh_empty_state(self) -> None:
        self._sync_empty_state()

    def _show_context_menu(self, position) -> None:
        index = self.room_list.indexAt(position)
        if not index.isValid():
            return
        self.room_list.selectRow(index.row())
        room_id = self.room_list.selected_room_id()
        if room_id is None:
            return
        monitoring = self.room_list.monitoring(room_id)
        recording = self.room_list.recording(room_id)

        menu = QMenu(self)
        menu.addAction("编辑直播间", self.edit_requested.emit)
        menu.addAction(
            "停止监控" if monitoring else "开始监控",
            self.monitor_toggle_requested.emit,
        )
        menu.addAction(
            "停止录制" if recording else "开始录制",
            self.record_toggle_requested.emit,
        )
        menu.addSeparator()
        menu.addAction("删除直播间", self.remove_requested.emit)
        menu.exec(self.room_list.viewport().mapToGlobal(position))

    # ---------- 主题 ----------
    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.room_list.set_theme_tokens(tokens)
        self.empty_state.set_theme_tokens(tokens)
        self.chk_auto_record.set_theme_tokens(tokens)
        self.metrics_panel.apply_theme(tokens)
        for card, tone in (
            (self.metric_rooms, "accent"),
            (self.metric_live, "warning"),
            (self.metric_recording, "success"),
            (self.metric_total, "info"),
        ):
            card.apply_theme(tokens, tone)
        self.btn_add.setIcon(icons.icon("add", "#FFFFFF", 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        self.btn_edit.setIcon(icons.icon("edit", tokens.text_secondary, 16))
        self.btn_remove.setIcon(icons.icon("delete", tokens.danger, 16))
        room_id = self.room_list.selected_room_id()
        monitoring = bool(room_id and self.room_list.monitoring(room_id))
        recording = bool(room_id and self.room_list.recording(room_id))
        self._refresh_action_icons(monitoring, recording)

    def _refresh_action_icons(self, monitoring: bool, recording: bool) -> None:
        tokens = self._tokens
        self.btn_monitor.setIcon(
            icons.icon("stop" if monitoring else "play", tokens.text, 16)
        )
        self.btn_record.setIcon(
            icons.icon(
                "stop" if recording else "record",
                tokens.danger if recording else tokens.accent_fg,
                16,
            )
        )


class TasksPage(QWidget):
    """录制任务页：实时展示正在写入的录制任务与健康状态（只读）。"""

    refresh_requested = Signal()
    open_dir_requested = Signal()
    go_rooms_requested = Signal()

    COLUMNS = (
        "主播",
        "房间号",
        "状态",
        "已录制（约）",
        "本次写入",
        "写入速度",
        "健康",
        "重试",
        "文件",
    )

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = LIGHT
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(16)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "secondary")
        self.btn_open_dir = QPushButton("打开录制目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        for button in (self.btn_refresh, self.btn_open_dir):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            _page_header(
                "录制任务",
                "实时查看正在写入的录制任务；重连与写盘异常会在此直接标记。",
                [self.btn_open_dir, self.btn_refresh],
                eyebrow="Live Tasks",
            )
        )

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(12)
        self.metric_count = _MetricCard(
            "活动任务", "正在录制或自动重连", "record", "accent"
        )
        self.metric_bytes = _MetricCard(
            "本次写入", "所有活动任务合计", "disk", "info"
        )
        self.metric_speed = _MetricCard(
            "平均写入速度", "按活动任务计算", "network", "success"
        )
        for card in (self.metric_count, self.metric_bytes, self.metric_speed):
            metrics_row.addWidget(card, 1)
        layout.addLayout(metrics_row)

        content_card, content_layout = _card()
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        style_history_table(self.table)
        # style_history_table 默认隐藏首列 ID；任务页首列是主播，需要恢复显示。
        self.table.setColumnHidden(0, False)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            len(self.COLUMNS) - 1, QHeaderView.ResizeMode.Stretch
        )
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.empty_state = EmptyState(
            "当前没有录制任务",
            "在主播监控页开始录制后，这里会显示实时写入状态、速度与文件。",
            action_text="前往主播监控",
            action_icon="rooms",
            icon_name="record",
        )
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        content_layout.addWidget(self.stack)
        layout.addWidget(content_card, 1)

        hint = QLabel("“已录制”按分段估算；停止录制前会要求确认，已完成文件会保留。")
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_open_dir.clicked.connect(self.open_dir_requested.emit)
        self.empty_state.action_requested.connect(self.go_rooms_requested.emit)

    def set_rows(self, rows: list[dict]) -> None:
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = (
                row.get("display_name") or "（未命名）",
                row.get("web_rid") or "—",
                row.get("status") or "—",
                row.get("duration") or "—",
                row.get("session_bytes_text") or "—",
                row.get("speed_text") or "—",
                row.get("health") or "—",
                row.get("attempts") or "—",
                row.get("file_path") or "—",
            )
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row_index, column, item)
        self.stack.setCurrentWidget(self.table if rows else self.empty_state)

    def set_summary(self, count: int, total_bytes: str, speed: str) -> None:
        self.metric_count.set_value(str(count))
        self.metric_bytes.set_value(total_bytes)
        self.metric_speed.set_value(speed)

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.empty_state.set_theme_tokens(tokens)
        self.btn_refresh.setIcon(icons.icon("refresh", tokens.text_secondary, 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        for card, tone in (
            (self.metric_count, "accent"),
            (self.metric_bytes, "info"),
            (self.metric_speed, "success"),
        ):
            card.apply_theme(tokens, tone)


class HistoryPage(QWidget):
    """录制历史页（只读）。"""

    refresh_requested = Signal()
    open_dir_requested = Signal()
    open_file_requested = Signal(str)
    open_folder_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(16)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "secondary")
        self.btn_open_dir = QPushButton("打开录制目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        for button in (self.btn_refresh, self.btn_open_dir):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            _page_header(
                "录制历史",
                "只读展示录制记录；不会自动删除或移动任何文件。",
                [self.btn_open_dir, self.btn_refresh],
                eyebrow="Recording History",
            )
        )

        self.summary_label = QLabel("暂无记录")
        self.summary_label.setObjectName("CardHint")
        layout.addWidget(self.summary_label)

        content_card, content_layout = _card()
        headers = ("ID", "房间", "开始时间", "结束时间", "状态", "大小", "文件")
        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        style_history_table(self.table)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.empty_state = EmptyState(
            "暂无录制记录",
            "开始监控并录制后，这里会显示每次录制的文件、时长与状态。",
            action_text="刷新列表",
            action_icon="refresh",
            icon_name="history",
        )
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        content_layout.addWidget(self.stack)
        layout.addWidget(content_card, 1)

        hint = QLabel("双击记录可打开文件所在文件夹；右键可复制文件路径。")
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_open_dir.clicked.connect(self.open_dir_requested.emit)
        self.empty_state.action_requested.connect(self.refresh_requested.emit)
        self.table.itemDoubleClicked.connect(self._on_open_item)
        self.table.customContextMenuRequested.connect(self._show_context_menu)

    def set_records(self, records: list[dict]) -> None:
        populate_history_table(self.table, records)
        self.stack.setCurrentWidget(self.table if records else self.empty_state)
        if records:
            self.summary_label.setText(f"最近 {len(records)} 条记录")
        else:
            self.summary_label.setText("暂无记录")

    def _path_for_row(self, row: int) -> str:
        item = self.table.item(row, 6)
        return item.text() if item is not None else ""

    def _on_open_item(self, item) -> None:
        path = self._path_for_row(item.row())
        if path:
            self.open_folder_requested.emit(path)

    def _show_context_menu(self, position) -> None:
        index = self.table.indexAt(position)
        if not index.isValid():
            return
        self.table.selectRow(index.row())
        path = self._path_for_row(index.row())
        if not path:
            return
        menu = QMenu(self)
        menu.addAction("打开文件", lambda: self.open_file_requested.emit(path))
        menu.addAction(
            "打开所在文件夹", lambda: self.open_folder_requested.emit(path)
        )
        menu.addAction(
            "复制文件路径",
            lambda: QApplication.clipboard().setText(path),
        )
        menu.exec(self.table.viewport().mapToGlobal(position))

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.empty_state.set_theme_tokens(tokens)
        self.btn_refresh.setIcon(icons.icon("refresh", tokens.text_secondary, 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))


class LogsPage(QWidget):
    """运行日志页。"""

    open_dir_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(16)

        self.btn_clear = QPushButton("清空显示")
        self.btn_clear.setProperty("variant", "ghost")
        self.btn_open_dir = QPushButton("打开日志目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        for button in (self.btn_clear, self.btn_open_dir):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            _page_header(
                "运行日志",
                "实时查看监控与录制日志；敏感 Cookie 与令牌在写入前已脱敏。",
                [self.btn_open_dir, self.btn_clear],
                eyebrow="Diagnostics",
            )
        )

        summary_row = QHBoxLayout()
        summary_row.setSpacing(18)
        self.count_total = QLabel("0 条")
        self.count_warning = QLabel("0 警告")
        self.count_error = QLabel("0 错误")
        self.count_total.setObjectName("Secondary")
        self.count_warning.setObjectName("WarningLabel")
        self.count_error.setObjectName("ErrorLabel")
        for label in (self.count_total, self.count_warning, self.count_error):
            summary_row.addWidget(label)
        summary_row.addSpacing(12)
        self.level_filter = QComboBox()
        self.level_filter.addItem("全部级别", 0)
        self.level_filter.addItem("仅警告与错误", 2)
        self.level_filter.addItem("仅错误", 3)
        self.level_filter.setFixedWidth(136)
        summary_row.addWidget(self.level_filter)
        summary_row.addStretch(1)
        self.btn_copy_errors = QPushButton("复制错误")
        self.btn_copy_errors.setProperty("variant", "secondary")
        self.btn_copy_errors.setCursor(Qt.CursorShape.PointingHandCursor)
        summary_row.addWidget(self.btn_copy_errors)
        self.copy_hint = QLabel("")
        self.copy_hint.setObjectName("SuccessLabel")
        summary_row.addWidget(self.copy_hint)
        layout.addLayout(summary_row)

        content_card, content_layout = _card()
        content_layout.setContentsMargins(10, 10, 10, 10)
        content_layout.setSpacing(8)
        log_header = QHBoxLayout()
        log_header.setContentsMargins(4, 0, 4, 2)
        log_header.setSpacing(5)
        for dot_color in ("#F87171", "#F0B429", "#3DDC97"):
            dot = QLabel()
            dot.setFixedSize(7, 7)
            dot.setStyleSheet(
                f"background:{dot_color};border-radius:3px;"
            )
            log_header.addWidget(dot)
        log_title = QLabel("实时日志")
        log_title.setObjectName("CardHint")
        log_header.addSpacing(6)
        log_header.addWidget(log_title)
        log_header.addStretch(1)
        self.log_meta = QLabel("上限 500 行 · 仅本机")
        self.log_meta.setObjectName("Muted")
        log_header.addWidget(self.log_meta)
        content_layout.addLayout(log_header)
        self.log_widget = LogWidget()
        content_layout.addWidget(self.log_widget, 1)
        layout.addWidget(content_card, 1)

        hint = QLabel("完整日志保存在数据目录的 logs 文件夹，可用“打开日志目录”查看。")
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        self.btn_clear.clicked.connect(self.log_widget.clear_log)
        self.btn_open_dir.clicked.connect(self.open_dir_requested.emit)
        self.level_filter.currentIndexChanged.connect(self._on_filter_changed)
        self.btn_copy_errors.clicked.connect(self._copy_errors)
        self.log_widget.stats_changed.connect(self._refresh_counts)
        self._refresh_counts()

    def _on_filter_changed(self, _index: int) -> None:
        self.log_widget.set_level_filter(int(self.level_filter.currentData() or 0))

    def _refresh_counts(self) -> None:
        info, warning, error = self.log_widget.counts()
        total = info + warning + error
        self.count_total.setText(f"{total} 条")
        self.count_warning.setText(f"{warning} 警告")
        self.count_error.setText(f"{error} 错误")

    def _copy_errors(self) -> None:
        text = self.log_widget.error_text()
        if not text:
            self.copy_hint.setText("暂无错误")
            return
        QApplication.clipboard().setText(text)
        self.copy_hint.setText("已复制错误")
        QTimer.singleShot(2500, lambda: self.copy_hint.setText(""))

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.log_widget.set_theme_tokens(tokens)
        self.btn_clear.setIcon(icons.icon("delete", tokens.text_secondary, 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        self.btn_copy_errors.setIcon(icons.icon("copy", tokens.text_secondary, 16))


class SettingsPage(QWidget):
    """设置中心页。"""

    settings_saved = Signal(object)
    backup_requested = Signal()
    restore_requested = Signal()
    diagnostics_requested = Signal()

    def __init__(
        self,
        service: SettingsService,
        current: AppSettings,
        theme_manager: Optional[ThemeManager] = None,
        *,
        backup_enabled: bool = True,
        restore_enabled: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(16)

        self.btn_save = QPushButton("保存设置")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            _page_header(
                "设置",
                "外观、录制、存储、账户与运行环境；修改后立即保存到本地数据库。",
                [self.btn_save],
                eyebrow="Settings",
            )
        )

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.panel = SettingsPanel(service, current, theme_manager=theme_manager)
        scroll.setWidget(self.panel)
        layout.addWidget(scroll, 1)

        data_card, data_layout = _card()
        data_layout.setContentsMargins(18, 16, 18, 16)
        data_layout.setSpacing(8)
        data_title = QLabel("数据安全")
        data_title.setObjectName("SectionTitle")
        data_layout.addWidget(data_title)
        data_text = QLabel(
            "备份数据库；恢复会在下次启动时生效，录制文件不会被删除。"
            "诊断报告仅在您主动导出时生成，只保存在本机，不会自动上传。"
        )
        data_text.setObjectName("Secondary")
        data_text.setWordWrap(True)
        data_layout.addWidget(data_text)
        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.btn_backup = QPushButton("备份数据")
        self.btn_restore = QPushButton("恢复备份")
        self.btn_diagnostics = QPushButton("导出诊断报告…")
        self.btn_backup.setEnabled(backup_enabled)
        self.btn_restore.setEnabled(restore_enabled)
        button_row.addWidget(self.btn_backup)
        button_row.addWidget(self.btn_restore)
        button_row.addWidget(self.btn_diagnostics)
        button_row.addStretch(1)
        self.save_status = QLabel("")
        self.save_status.setObjectName("SuccessLabel")
        button_row.addWidget(self.save_status)
        data_layout.addLayout(button_row)
        layout.addWidget(data_card)

        self.btn_save.clicked.connect(self._on_save)
        self.btn_backup.clicked.connect(self.backup_requested.emit)
        self.btn_restore.clicked.connect(self.restore_requested.emit)
        self.btn_diagnostics.clicked.connect(self.diagnostics_requested.emit)
        self.panel.error_label.hide()

    def _on_save(self) -> None:
        self.save_status.setText("")
        saved = self.panel.save()
        if saved is None:
            return
        self.save_status.setText("设置已保存")
        self.settings_saved.emit(saved)

    def sync_theme(self) -> None:
        self.panel.sync_theme()

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.btn_backup.setIcon(icons.icon("shield", tokens.text_secondary, 16))
        self.btn_restore.setIcon(icons.icon("refresh", tokens.text_secondary, 16))
        self.btn_diagnostics.setIcon(
            icons.icon("logs", tokens.text_secondary, 16)
        )
