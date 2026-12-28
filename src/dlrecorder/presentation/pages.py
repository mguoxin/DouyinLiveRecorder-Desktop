"""主窗口页面：侧边栏、主播管理、录制任务、录制历史、日志与设置。"""
from __future__ import annotations

from datetime import datetime, timezone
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
    QLineEdit,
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

from ..application.settings_service import AppSettings, SettingsService
from . import icons
from .components import (
    PILL_TONE_ROLE,
    IconButton,
    PageHeader,
    SectionCard,
    StatCard,
    StatusPillDelegate,
    repolish,
)
from .metrics_panel import MetricsPanel
from .motion import animate_value
from .theme import LAYOUT, LIGHT, ThemeManager, ThemeTokens
from .widgets import (
    EmptyState,
    HistoryAnchorDelegate,
    LogWidget,
    RoomListWidget,
    SettingsPanel,
    ToggleSwitch,
    populate_history_table,
    postprocess_status_text,
    status_label,
    style_history_table,
)

PAGE_MARGIN_X = LAYOUT.PAGE_MARGIN_X
PAGE_MARGIN_TOP = LAYOUT.PAGE_MARGIN_TOP
PAGE_MARGIN_BOTTOM = LAYOUT.PAGE_MARGIN_BOTTOM


def _page_layout(widget: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(
        PAGE_MARGIN_X, PAGE_MARGIN_TOP, PAGE_MARGIN_X, PAGE_MARGIN_BOTTOM
    )
    layout.setSpacing(14)
    return layout


def _divider() -> QFrame:
    divider = QFrame()
    divider.setObjectName("VDivider")
    divider.setFixedWidth(1)
    divider.setFixedHeight(22)
    return divider


class _MetricCard(StatCard):
    """兼容旧构造签名：tone 参数由 StatCard.apply_theme 处理。"""

    def __init__(
        self, title: str, hint: str, icon_name: str, tone: str = "accent"
    ) -> None:
        super().__init__(title, hint, icon_name, tone)

    def apply_theme(self, tokens: ThemeTokens, tone: str) -> None:  # type: ignore[override]
        super().apply_theme(tokens, tone)


class Sidebar(QWidget):
    """左侧可折叠分组导航：品牌、分组导航、托盘状态、外观切换。"""

    page_selected = Signal(int)
    theme_mode_requested = Signal(str)
    collapsed_changed = Signal(bool)

    # UI 2.0 v2：12 个业务视图按「直播 / 媒体 / 系统」三组组织。
    # 顺序即页面索引，必须与 MainWindow 的页面添加顺序完全一致。
    GROUPS = (
        (
            "直播",
            (
                ("overview", "总览", "dashboard"),
                ("rooms", "主播管理", "rooms"),
                ("monitor", "直播监控", "activity"),
                ("record", "录制任务", "record"),
                ("history", "录制历史", "history"),
            ),
        ),
        (
            "媒体",
            (
                ("autoproc", "自动封装", "sparkles"),
                ("library", "录制库", "library"),
                ("automation", "自动化", "automation"),
                ("stats", "统计", "stats"),
            ),
        ),
        (
            "系统",
            (
                ("logs", "运行日志", "logs"),
                ("settings", "设置", "settings"),
                ("about", "关于", "info"),
            ),
        ),
    )

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(LAYOUT.SIDEBAR_WIDTH)
        self._tokens: ThemeTokens = LIGHT
        self._nav_buttons: list[QPushButton] = []
        self._nav_specs: list[tuple[str, str, str]] = []
        self._section_labels: list[QLabel] = []
        self._theme_buttons: dict[str, QPushButton] = {}
        self._expanded = True
        self._collapsed = False
        self._width_animation = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("SidebarScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        content = QWidget()
        content.setObjectName("SidebarContent")
        self._scroll.setWidget(content)
        outer.addWidget(self._scroll)

        layout = QVBoxLayout(content)
        self._content_layout = layout
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(2)

        self._brand = QWidget()
        brand = self._brand
        self._brand_layout = QHBoxLayout(brand)
        self._brand_layout.setContentsMargins(4, 0, 0, 0)
        self._brand_layout.setSpacing(8)
        self._brand_logo = QLabel()
        self._brand_logo.setPixmap(icons.logo_pixmap(36))
        self._brand_logo.setFixedSize(36, 36)
        self._brand_layout.addWidget(self._brand_logo)
        self._brand_text = QWidget()
        brand_text = QVBoxLayout(self._brand_text)
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        title = QLabel("抖音直播录制")
        title.setObjectName("BrandTitle")
        subtitle = QLabel("LIVE RECORDER")
        subtitle.setObjectName("BrandSubtitle")
        # 侧边栏宽度固定，允许文本在极端字体度量下被压缩，避免撑宽导航。
        subtitle.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        brand_text.addWidget(title)
        brand_text.addWidget(subtitle)
        self._brand_layout.addWidget(self._brand_text, 1)
        self.toggle_button = IconButton("panel-left", "收起侧边栏")
        self.toggle_button.setObjectName("SidebarToggle")
        self.toggle_button.setFixedSize(28, 28)
        self.toggle_button.clicked.connect(self.toggle_collapsed)
        self._brand_layout.addWidget(
            self.toggle_button, 0, Qt.AlignmentFlag.AlignVCenter
        )
        # v2：品牌标识已移至 44px 融合标题栏，侧栏保持简洁导航。
        self.toggle_button.setVisible(False)
        self._brand.setVisible(False)
        layout.addSpacing(2)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        index = 0
        for group_index, (group_title, specs) in enumerate(self.GROUPS):
            if group_index:
                layout.addSpacing(4)
            section = QLabel(group_title)
            section.setObjectName("SidebarSection")
            self._section_labels.append(section)
            layout.addWidget(section)
            for key, label, icon_name in specs:
                self._nav_specs.append((key, label, icon_name))
                button = QPushButton(label)
                button.setCheckable(True)
                button.setProperty("nav", True)
                button.setIconSize(QSize(18, 18))
                button.setToolTip(label)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.clicked.connect(
                    lambda _checked=False, page=index: self.page_selected.emit(page)
                )
                self._group.addButton(button, index)
                self._nav_buttons.append(button)
                layout.addWidget(button)
                index += 1

        layout.addStretch(1)

        # 全局运行状态：整合在侧栏底部，避免在原生标题栏下再占一条横幅。
        self.global_status_pill = QFrame()
        self.global_status_pill.setObjectName("GlobalStatusPill")
        self.global_status_pill.setProperty("state", "idle")
        self.global_status_pill.setToolTip("全局运行状态：监控中 / 直播中 / 录制中")
        status_layout = QHBoxLayout(self.global_status_pill)
        status_layout.setContentsMargins(9, 5, 9, 5)
        status_layout.setSpacing(4)
        self.status_label = QLabel("● 正在载入…")
        self.status_label.setObjectName("SidebarStatusText")
        status_layout.addWidget(self.status_label)
        layout.addWidget(self.global_status_pill)
        layout.addSpacing(2)

        self.tray_card = QFrame()
        self.tray_card.setObjectName("TrayCard")
        tray_layout = QVBoxLayout(self.tray_card)
        tray_layout.setContentsMargins(10, 8, 10, 8)
        tray_layout.setSpacing(4)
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
        self.tray_dot.setFixedSize(8, 8)
        tray_top.addWidget(self.tray_dot)
        tray_layout.addLayout(tray_top)
        self.tray_label = QLabel("正在检查系统托盘…")
        self.tray_label.setObjectName("TrayCardText")
        self.tray_label.setWordWrap(True)
        tray_layout.addWidget(self.tray_label)
        self.tray_stats = QLabel("0 个录制 · 0 个监控")
        self.tray_stats.setObjectName("TrayCardStats")
        tray_layout.addWidget(self.tray_stats)
        # v2 简洁定位：托盘状态仍保留供托盘降级提示使用，但不占用侧栏主视觉。
        self.tray_card.setVisible(False)
        layout.addSpacing(2)

        self._theme_row = QWidget()
        theme_layout = QVBoxLayout(self._theme_row)
        theme_layout.setContentsMargins(0, 0, 0, 0)
        theme_layout.setSpacing(2)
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
        theme_layout.addLayout(theme_row)
        self.theme_label = QLabel("跟随系统")
        self.theme_label.setObjectName("Muted")
        self.theme_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        theme_layout.addWidget(self.theme_label)
        layout.addWidget(self._theme_row)

    # ---------- 折叠 ----------
    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool, *, animate: bool = True) -> None:
        collapsed = bool(collapsed)
        if collapsed == self._collapsed and collapsed != self._expanded:
            return
        self._collapsed = collapsed
        self._expanded = not collapsed
        self.setProperty("collapsed", collapsed)
        repolish(self)
        self._apply_collapsed_visuals(collapsed)
        start = self.width()
        target = (
            LAYOUT.SIDEBAR_COLLAPSED_WIDTH if collapsed else LAYOUT.SIDEBAR_WIDTH
        )
        self.toggle_button.setToolTip("展开侧边栏" if collapsed else "收起侧边栏")
        self.toggle_button._icon_name = "chevron-right" if collapsed else "panel-left"
        self.toggle_button.apply_theme(self._tokens)

        def _set_width(value: float) -> None:
            self.setFixedWidth(int(round(value)))

        if animate and start != target:
            animate_value(start, target, _set_width, duration=150, parent=self)
        else:
            self.setFixedWidth(target)
        self.collapsed_changed.emit(collapsed)

    def _apply_collapsed_visuals(self, collapsed: bool) -> None:
        self._brand_text.setVisible(False)
        for label in self._section_labels:
            label.setVisible(not collapsed)
        self.tray_card.setVisible(False)
        self._theme_row.setVisible(not collapsed)
        self.global_status_pill.setVisible(not collapsed)
        self.toggle_button.setVisible(False)
        logo_size = 22 if collapsed else 36
        self._brand_logo.setPixmap(icons.logo_pixmap(logo_size))
        self._brand_logo.setFixedSize(logo_size, logo_size)
        self._brand_layout.setContentsMargins(*(0, 0, 0, 0) if collapsed else (4, 0, 0, 0))
        self._brand_layout.setSpacing(2 if collapsed else 8)
        for button, (_key, label, _icon) in zip(self._nav_buttons, self._nav_specs):
            button.setText("" if collapsed else label)
            button.setToolTip(label)
        margins = (5, 12, 5, 10) if collapsed else (10, 12, 10, 10)
        self._content_layout.setContentsMargins(*margins)

    # ---------- 状态 ----------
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
        for button, (_key, _label, icon_name) in zip(
            self._nav_buttons, self._nav_specs
        ):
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
        self.toggle_button.apply_theme(tokens)


class RoomsPage(QWidget):
    """主播管理页。"""

    add_requested = Signal()
    edit_requested = Signal()
    remove_requested = Signal()
    monitor_toggle_requested = Signal()
    record_toggle_requested = Signal()
    open_dir_requested = Signal()
    auto_record_changed = Signal(bool)
    selection_changed = Signal()
    room_auto_monitor_toggle_requested = Signal(int)
    room_auto_record_toggle_requested = Signal(int)

    def __init__(self, auto_record: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT

        layout = _page_layout(self)

        self.btn_add = QPushButton("添加主播")
        self.btn_add.setProperty("variant", "primary")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir = QPushButton("打开录制目录")
        self.btn_open_dir.setProperty("variant", "secondary")
        self.btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            PageHeader(
                "主播管理",
                "管理主播、直播状态与监控/录制开关。",
                [self.btn_open_dir, self.btn_add],
            )
        )

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(12)
        self.metric_rooms = _MetricCard(
            "监控中的主播", "正在轮询直播状态", "network", "accent"
        )
        self.metric_live = _MetricCard(
            "正在直播", "最近一次解析确认开播", "play", "warning"
        )
        self.metric_recording = _MetricCard(
            "正在录制", "含自动续录中的任务", "record", "success"
        )
        self.metric_total = _MetricCard("主播总数", "本地监控列表", "rooms", "info")
        for card in (
            self.metric_rooms,
            self.metric_live,
            self.metric_recording,
            self.metric_total,
        ):
            metrics_row.addWidget(card, 1)
        layout.addLayout(metrics_row)

        action_card = QFrame()
        action_card.setObjectName("ToolbarCard")
        action_row = QHBoxLayout(action_card)
        action_row.setContentsMargins(12, 8, 12, 8)
        action_row.setSpacing(8)
        self.selection_label = QLabel("选择主播后操作")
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
        self.btn_policy = QPushButton("自动策略")
        self.btn_policy.setProperty("variant", "secondary")
        self.btn_policy.setToolTip("设置选中主播的自动监控与自动录制（独立于全局开关）")
        for button in (
            self.btn_edit,
            self.btn_remove,
            self.btn_monitor,
            self.btn_record,
            self.btn_policy,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.policy_menu = QMenu(self.btn_policy)
        self.action_toggle_auto_monitor = self.policy_menu.addAction("暂停自动监控")
        self.action_toggle_auto_record = self.policy_menu.addAction("关闭该主播自动录制")
        self.action_toggle_auto_monitor.triggered.connect(
            self._emit_policy_auto_monitor
        )
        self.action_toggle_auto_record.triggered.connect(
            self._emit_policy_auto_record
        )
        self.policy_menu.aboutToShow.connect(self._sync_policy_menu)
        self.btn_policy.setMenu(self.policy_menu)
        action_row.addWidget(self.btn_edit)
        action_row.addWidget(self.btn_remove)
        action_row.addWidget(_divider())
        action_row.addWidget(self.btn_monitor)
        action_row.addWidget(self.btn_record)
        action_row.addWidget(self.btn_policy)
        action_row.addWidget(_divider())
        self.chk_auto_record = ToggleSwitch("自动录制")
        self.chk_auto_record.setChecked(auto_record)
        action_row.addWidget(self.chk_auto_record)
        layout.addWidget(action_card)

        content_card = SectionCard(flush=True)
        self.room_list = RoomListWidget()
        self.empty_state = EmptyState(
            "还没有直播间",
            "添加一个抖音直播间，开始监控开播状态并自动录制。",
            action_text="添加直播间",
        )
        self.stack = QStackedWidget()
        self.stack.addWidget(self.room_list)
        self.stack.addWidget(self.empty_state)
        content_card.add_widget(self.stack)
        layout.addWidget(content_card, 1)

        self.metrics_panel = MetricsPanel()
        self.metrics_panel.hide()
        layout.addWidget(self.metrics_panel)
        self._metrics_provider: Optional[Callable[[int], Optional[dict]]] = None
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(1000)
        self._metrics_timer.timeout.connect(self._refresh_metrics)

        hint = QLabel(
            "双击主播可编辑；选中后可用「自动策略」或右键切换该主播的自动监控/自动录制。"
            "录制文件不会被自动删除。"
        )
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
            self.selection_label.setText("选择主播后操作")
            self.selection_label.setToolTip("")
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
        self._metrics_provider = provider
        self._refresh_metrics()

    def set_summary(
        self, total: int, monitoring: int, live: int, recording: int
    ) -> None:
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
            self.btn_policy,
        ):
            button.setEnabled(has_selection)
        self.btn_monitor.setText("停止监控" if monitoring else "开始监控")
        self.btn_record.setText("停止录制" if recording else "开始录制")
        self._refresh_action_icons(monitoring, recording)
        self._sync_policy_menu()

    def _sync_policy_menu(self) -> None:
        room_id = self.room_list.selected_room_id()
        enabled = room_id is not None
        self.action_toggle_auto_monitor.setEnabled(enabled)
        self.action_toggle_auto_record.setEnabled(enabled)
        if room_id is None:
            self.action_toggle_auto_monitor.setText("暂停自动监控")
            self.action_toggle_auto_record.setText("关闭该主播自动录制")
            return
        auto_monitor = self.room_list.auto_monitor(room_id)
        auto_record = self.room_list.auto_record(room_id)
        self.action_toggle_auto_monitor.setText(
            "暂停自动监控" if auto_monitor else "恢复自动监控"
        )
        self.action_toggle_auto_record.setText(
            "关闭该主播自动录制" if auto_record else "开启该主播自动录制"
        )

    def _emit_policy_auto_monitor(self, _checked: bool = False) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is not None:
            self.room_auto_monitor_toggle_requested.emit(room_id)

    def _emit_policy_auto_record(self, _checked: bool = False) -> None:
        room_id = self.room_list.selected_room_id()
        if room_id is not None:
            self.room_auto_record_toggle_requested.emit(room_id)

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
        auto_monitor = self.room_list.auto_monitor(room_id)
        menu.addAction(
            "暂停自动监控" if auto_monitor else "恢复自动监控",
            lambda _checked=False, rid=room_id: self.room_auto_monitor_toggle_requested.emit(
                rid
            ),
        )
        auto_record = self.room_list.auto_record(room_id)
        menu.addAction(
            "关闭该主播自动录制" if auto_record else "开启该主播自动录制",
            lambda _checked=False, rid=room_id: self.room_auto_record_toggle_requested.emit(
                rid
            ),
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
        self.btn_policy.setIcon(icons.icon("settings", tokens.text_secondary, 16))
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
    """录制任务页：实时展示正在写入的录制任务、健康状态与后处理封装状态（只读）。"""

    refresh_requested = Signal()
    open_dir_requested = Signal()
    go_rooms_requested = Signal()
    open_file_requested = Signal(str)
    postprocess_detail_requested = Signal(int)
    postprocess_retry_requested = Signal(int)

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
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT
        layout = _page_layout(self)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "secondary")
        self.btn_open_dir = QPushButton("打开录制目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        for button in (self.btn_refresh, self.btn_open_dir):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            PageHeader(
                "录制任务",
                "当前正在写入的录制任务与异常状态。",
                [self.btn_open_dir, self.btn_refresh],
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

        content_card = SectionCard(flush=True)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        style_history_table(self.table)
        self.table.setColumnHidden(0, False)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(36)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 96), (2, 84), (3, 96), (4, 96), (5, 92), (6, 84), (7, 54)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.verticalHeader().setDefaultSectionSize(LAYOUT.ROW_HEIGHT)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._status_delegate = StatusPillDelegate(parent=self.table)
        self._health_delegate = StatusPillDelegate(parent=self.table)
        self.table.setItemDelegateForColumn(2, self._status_delegate)
        self.table.setItemDelegateForColumn(6, self._health_delegate)
        self.empty_state = EmptyState(
            "当前没有录制任务",
            "在主播管理页开始录制后，这里会显示实时写入状态、速度与文件。",
            action_text="前往主播管理",
            action_icon="rooms",
            icon_name="record",
        )
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        content_card.add_widget(self.stack)
        layout.addWidget(content_card, 1)

        hint = QLabel("“已录制”按分段估算；停止录制前会要求确认，已完成文件会保留。")
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        # 后处理（无损转封装）状态：与录制状态分开呈现，失败不影响已完成的录制。
        self._post_rows: list[dict] = []
        post_card = SectionCard(
            title="录制后处理与封装",
            subtitle="录制完成后无损封装状态；封装失败不会删除原始文件，也不会把录制改成失败",
            flush=True,
        )
        post_actions = QHBoxLayout()
        post_actions.setContentsMargins(12, 8, 12, 8)
        post_actions.setSpacing(8)
        self.btn_post_detail = QPushButton("查看详细错误")
        self.btn_post_detail.setProperty("variant", "secondary")
        self.btn_post_source = QPushButton("查看原始文件")
        self.btn_post_source.setProperty("variant", "secondary")
        self.btn_post_retry = QPushButton("重新封装")
        self.btn_post_retry.setProperty("variant", "primary")
        for button in (
            self.btn_post_detail,
            self.btn_post_source,
            self.btn_post_retry,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setEnabled(False)
            post_actions.addWidget(button)
        self.post_selection_label = QLabel("选择一条后处理记录查看详情")
        self.post_selection_label.setObjectName("Muted")
        post_actions.addWidget(self.post_selection_label, 1)
        post_card.body.addLayout(post_actions)

        self.post_table = QTableWidget(0, 5)
        self.post_table.setHorizontalHeaderLabels(
            ("录制", "状态", "容器", "输出文件", "错误")
        )
        style_history_table(self.post_table)
        self.post_table.setColumnHidden(0, False)
        post_header = self.post_table.horizontalHeader()
        post_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        post_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        post_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        post_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        post_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.post_table.setColumnWidth(1, 196)
        self.post_table.setColumnWidth(2, 72)
        self.post_table.verticalHeader().setDefaultSectionSize(LAYOUT.ROW_HEIGHT)
        self._post_delegate = StatusPillDelegate(parent=self.post_table)
        self.post_table.setItemDelegateForColumn(1, self._post_delegate)
        self.post_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.post_table.setSelectionMode(
            QTableWidget.SelectionMode.SingleSelection
        )
        post_card.add_widget(self.post_table, 1)
        layout.addWidget(post_card, 1)

        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_open_dir.clicked.connect(self.open_dir_requested.emit)
        self.empty_state.action_requested.connect(self.go_rooms_requested.emit)
        self.post_table.itemSelectionChanged.connect(
            self._update_post_actions
        )
        self.btn_post_detail.clicked.connect(self._emit_post_detail)
        self.btn_post_source.clicked.connect(self._emit_post_source)
        self.btn_post_retry.clicked.connect(self._emit_post_retry)

    @staticmethod
    def _status_tone(text: str) -> str:
        if "重连" in text:
            return "warning"
        if "失败" in text or "错误" in text:
            return "danger"
        if "录制" in text:
            return "accent"
        return "neutral"

    @staticmethod
    def _health_tone(text: str) -> str:
        if text in ("良好",):
            return "success"
        if text in ("恢复中", "重连中", "降速", "停滞"):
            return "warning"
        if text in ("失败",):
            return "danger"
        return "neutral"

    def set_rows(self, rows: list[dict]) -> None:
        self.table.setUpdatesEnabled(False)
        try:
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
                    if column == 2:
                        item.setData(PILL_TONE_ROLE, self._status_tone(text))
                    elif column == 6:
                        item.setData(PILL_TONE_ROLE, self._health_tone(text))
                    self.table.setItem(row_index, column, item)
        finally:
            self.table.setUpdatesEnabled(True)
        self.stack.setCurrentWidget(self.table if rows else self.empty_state)

    def set_summary(self, count: int, total_bytes: str, speed: str) -> None:
        self.metric_count.set_value(str(count))
        self.metric_bytes.set_value(total_bytes)
        self.metric_speed.set_value(speed)

    def set_postprocess_rows(self, rows: list[dict]) -> None:
        self._post_rows = list(rows or [])
        self.post_table.setUpdatesEnabled(False)
        try:
            self.post_table.setRowCount(len(self._post_rows))
            for index, row in enumerate(self._post_rows):
                values = (
                    row.get("title") or "—",
                    row.get("status_text") or "—",
                    row.get("container") or "—",
                    row.get("output_path") or "—",
                    row.get("error") or "—",
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    if column == 1:
                        item.setData(
                            PILL_TONE_ROLE, row.get("tone") or "neutral"
                        )
                    self.post_table.setItem(index, column, item)
        finally:
            self.post_table.setUpdatesEnabled(True)
        self._update_post_actions()

    def _selected_post_row(self) -> Optional[dict]:
        index = self.post_table.currentRow()
        if index < 0 or index >= len(self._post_rows):
            return None
        if not self.post_table.selectionModel().hasSelection():
            return None
        return self._post_rows[index]

    def _update_post_actions(self) -> None:
        row = self._selected_post_row()
        if row is None:
            self.btn_post_detail.setEnabled(False)
            self.btn_post_source.setEnabled(False)
            self.btn_post_retry.setEnabled(False)
            self.post_selection_label.setText("选择一条后处理记录查看详情")
            return
        self.btn_post_detail.setEnabled(bool(row.get("has_job")))
        self.btn_post_source.setEnabled(bool(row.get("source_path")))
        self.btn_post_retry.setEnabled(bool(row.get("can_retry")))
        status = row.get("status_text") or "—"
        self.post_selection_label.setText(
            f"已选择录制 #{row.get('recording_id')} · {status}"
        )

    def _emit_post_detail(self) -> None:
        row = self._selected_post_row()
        if row is not None and row.get("recording_id") is not None:
            self.postprocess_detail_requested.emit(int(row["recording_id"]))

    def _emit_post_source(self) -> None:
        row = self._selected_post_row()
        if row is not None and row.get("source_path"):
            self.open_file_requested.emit(str(row["source_path"]))

    def _emit_post_retry(self) -> None:
        row = self._selected_post_row()
        if row is not None and row.get("recording_id") is not None:
            self.postprocess_retry_requested.emit(int(row["recording_id"]))

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.empty_state.set_theme_tokens(tokens)
        self._status_delegate.set_theme_tokens(tokens)
        self._health_delegate.set_theme_tokens(tokens)
        self._post_delegate.set_theme_tokens(tokens)
        self.btn_post_detail.setIcon(icons.icon("logs", tokens.text_secondary, 16))
        self.btn_post_source.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        self.btn_post_retry.setIcon(icons.icon("refresh", "#FFFFFF", 16))
        self.btn_refresh.setIcon(icons.icon("refresh", tokens.text_secondary, 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        for card, tone in (
            (self.metric_count, "accent"),
            (self.metric_bytes, "info"),
            (self.metric_speed, "success"),
        ):
            card.apply_theme(tokens, tone)


class HistoryPage(QWidget):
    """录制历史页（只读），支持搜索、状态/时间筛选与排序。"""

    refresh_requested = Signal()
    open_dir_requested = Signal()
    open_file_requested = Signal(str)
    open_folder_requested = Signal(str)
    postprocess_detail_requested = Signal(int)
    postprocess_retry_requested = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT
        self._all_records: list[dict] = []
        self._records: list[dict] = []

        layout = _page_layout(self)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "secondary")
        self.btn_open_dir = QPushButton("打开录制目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        for button in (self.btn_refresh, self.btn_open_dir):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            PageHeader(
                "录制历史",
                "查看录制记录与后处理封装状态。",
                [self.btn_open_dir, self.btn_refresh],
            )
        )

        toolbar = QFrame()
        toolbar.setObjectName("ToolbarCard")
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(12, 8, 12, 8)
        toolbar_layout.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("SearchInput")
        self.search_input.setPlaceholderText("搜索主播、房间号、文件或状态…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(
            icons.icon("search", LIGHT.text_muted, 15),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.setMinimumWidth(150)
        self.search_input.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        toolbar_layout.addWidget(self.search_input, 1)

        self.status_filter = QComboBox()
        self.status_filter.addItem("全部状态", "")
        self.status_filter.addItem("已完成", "completed")
        self.status_filter.addItem("失败", "failed")
        self.status_filter.addItem("已中断", "interrupted")
        self.status_filter.addItem("录制中", "recording")
        self.status_filter.setFixedWidth(112)
        self.status_filter.setToolTip("按录制状态筛选")
        toolbar_layout.addWidget(self.status_filter)

        self.range_filter = QComboBox()
        self.range_filter.addItem("全部时间", 0)
        self.range_filter.addItem("今天", 1)
        self.range_filter.addItem("最近 7 天", 7)
        self.range_filter.addItem("最近 30 天", 30)
        self.range_filter.setFixedWidth(112)
        self.range_filter.setToolTip("按开始时间筛选")
        toolbar_layout.addWidget(self.range_filter)

        self.sort_filter = QComboBox()
        self.sort_filter.addItem("时间：最新优先", "time_desc")
        self.sort_filter.addItem("时间：最早优先", "time_asc")
        self.sort_filter.addItem("大小：最大优先", "size_desc")
        self.sort_filter.addItem("时长：最长优先", "duration_desc")
        self.sort_filter.setFixedWidth(146)
        self.sort_filter.setToolTip("排序方式")
        toolbar_layout.addWidget(self.sort_filter)
        layout.addWidget(toolbar)

        action_bar = QFrame()
        action_bar.setObjectName("ToolbarCard")
        action_layout = QHBoxLayout(action_bar)
        action_layout.setContentsMargins(12, 8, 12, 8)
        action_layout.setSpacing(8)
        self.btn_detail = QPushButton("查看详情")
        self.btn_detail.setProperty("variant", "secondary")
        self.btn_open_source = QPushButton("打开原始文件")
        self.btn_open_source.setProperty("variant", "secondary")
        self.btn_open_output = QPushButton("打开封装文件")
        self.btn_open_output.setProperty("variant", "secondary")
        self.btn_open_folder = QPushButton("定位文件")
        self.btn_open_folder.setProperty("variant", "secondary")
        self.btn_retry = QPushButton("重新封装")
        self.btn_retry.setProperty("variant", "primary")
        for button in (
            self.btn_detail,
            self.btn_open_source,
            self.btn_open_output,
            self.btn_open_folder,
            self.btn_retry,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setEnabled(False)
            action_layout.addWidget(button)
        # 选中后的路径与封装详情由下方可换行的 selection_info 展示，
        # 避免工具栏因长提示文案在小窗口下撑宽页面。
        self.post_selection_label = QLabel("")
        self.post_selection_label.setObjectName("Muted")
        self.post_selection_label.hide()
        layout.addWidget(action_bar)

        self.selection_info = QLabel("")
        self.selection_info.setObjectName("SelectionInfo")
        self.selection_info.setWordWrap(True)
        self.selection_info.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.selection_info.hide()
        layout.addWidget(self.selection_info)

        self.summary_label = QLabel("暂无记录")
        self.summary_label.setObjectName("CardHint")
        content_card = SectionCard(
            title="录制记录", flush=True, actions=[self.summary_label]
        )
        headers = (
            "ID",
            "主播",
            "开始时间",
            "结束时间",
            "时长",
            "录制状态",
            "大小",
            "原始文件",
            "自动封装",
        )
        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        style_history_table(self.table)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._status_delegate = StatusPillDelegate(parent=self.table)
        self._postprocess_delegate = StatusPillDelegate(parent=self.table)
        self._anchor_delegate = HistoryAnchorDelegate(parent=self.table)
        self.table.setItemDelegateForColumn(1, self._anchor_delegate)
        self.table.setItemDelegateForColumn(5, self._status_delegate)
        self.table.setItemDelegateForColumn(8, self._postprocess_delegate)
        self.table.setColumnWidth(1, 188)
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
        content_card.add_widget(self.stack)
        layout.addWidget(content_card, 1)

        hint = QLabel(
            "双击记录可打开文件所在文件夹；右键可复制文件路径、查看封装详情或重新封装。"
        )
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_open_dir.clicked.connect(self.open_dir_requested.emit)
        self.empty_state.action_requested.connect(self._on_empty_action)
        self.table.itemDoubleClicked.connect(self._on_open_item)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.itemSelectionChanged.connect(self._update_post_actions)
        self.btn_detail.clicked.connect(self._on_detail_clicked)
        self.btn_open_source.clicked.connect(self._on_open_source_clicked)
        self.btn_open_output.clicked.connect(self._on_open_output_clicked)
        self.btn_open_folder.clicked.connect(self._on_open_folder_clicked)
        self.btn_retry.clicked.connect(self._on_retry_clicked)
        self.search_input.textChanged.connect(self._apply_filters)
        self.status_filter.currentIndexChanged.connect(self._apply_filters)
        self.range_filter.currentIndexChanged.connect(self._apply_filters)
        self.sort_filter.currentIndexChanged.connect(self._apply_filters)

    def _has_active_filters(self) -> bool:
        return bool(
            self.search_input.text().strip()
            or self.status_filter.currentData()
            or int(self.range_filter.currentData() or 0) > 0
        )

    def _on_empty_action(self) -> None:
        if self._all_records:
            self.search_input.clear()
            self.status_filter.setCurrentIndex(0)
            self.range_filter.setCurrentIndex(0)
        else:
            self.refresh_requested.emit()

    def set_records(self, records: list[dict]) -> None:
        self._all_records = list(records or [])
        self._apply_filters()

    def _apply_filters(self, *_args) -> None:
        records = list(self._all_records)
        keyword = self.search_input.text().strip().lower()
        if keyword:
            records = [
                record
                for record in records
                if keyword
                in " ".join(
                    [str(record.get(field) or "") for field in (
                        "display_name_snapshot",
                        "web_rid_snapshot",
                        "file_path",
                        "status",
                        "postprocess_status",
                        "postprocess_error",
                    )]
                    + [postprocess_status_text(record)]
                ).lower()
                or keyword
                in {
                    "completed": "已完成",
                    "failed": "失败",
                    "interrupted": "已中断",
                    "recording": "录制中",
                }.get(str(record.get("status", "")), "").lower()
            ]
        status = self.status_filter.currentData()
        if status:
            records = [
                record for record in records if record.get("status") == status
            ]
        days = int(self.range_filter.currentData() or 0)
        if days:
            now_local = datetime.now(timezone.utc).astimezone()
            if days == 1:
                threshold_date = now_local.date()
                records = [
                    record
                    for record in records
                    if self._parse_started(record) is not None
                    and self._parse_started(record).astimezone().date()
                    == threshold_date
                ]
            else:
                threshold = datetime.now(timezone.utc).timestamp() - days * 86400
                records = [
                    record
                    for record in records
                    if (self._parse_started(record) is not None)
                    and self._parse_started(record).timestamp() >= threshold
                ]
        sort_key = self.sort_filter.currentData()
        if sort_key == "time_asc":
            records.sort(key=lambda r: str(r.get("started_at") or ""))
        elif sort_key == "size_desc":
            records.sort(
                key=lambda r: int(r.get("file_size") or 0), reverse=True
            )
        elif sort_key == "duration_desc":
            records.sort(key=self._duration_seconds, reverse=True)
        else:
            records.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)

        self._records = records
        populate_history_table(self.table, records)
        self._update_post_actions()
        if self._all_records and records:
            if self._has_active_filters():
                self.summary_label.setText(
                    f"匹配 {len(records)} 条 · 共 {len(self._all_records)} 条"
                )
            else:
                self.summary_label.setText(f"最近 {len(records)} 条记录")
        elif self._all_records:
            self.summary_label.setText(f"匹配 0 条 · 共 {len(self._all_records)} 条")
        else:
            self.summary_label.setText("暂无记录")

        if records:
            self.stack.setCurrentWidget(self.table)
            self.empty_state.action_button.setText("清空筛选")
        elif self._all_records:
            self.empty_state.set_text(
                "没有符合条件的记录",
                "调整搜索关键词、状态或时间范围后再试。",
                "清空筛选",
            )
            self.empty_state.action_button.setVisible(True)
            self.stack.setCurrentWidget(self.empty_state)
        else:
            self.empty_state.set_text(
                "暂无录制记录",
                "开始监控并录制后，这里会显示每次录制的文件、时长与状态。",
                "刷新列表",
            )
            self.empty_state.action_button.setVisible(True)
            self.stack.setCurrentWidget(self.empty_state)

    @staticmethod
    def _parse_started(record: dict) -> Optional[datetime]:
        text = str(record.get("started_at") or "")
        try:
            return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            return None

    @classmethod
    def _duration_seconds(cls, record: dict) -> float:
        started = cls._parse_started(record)
        ended_text = str(record.get("ended_at") or "")
        if started is None:
            return 0.0
        try:
            ended = datetime.strptime(ended_text, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            return 0.0
        return max(0.0, (ended - started).total_seconds())

    def _path_for_row(self, row: int) -> str:
        item = self.table.item(row, 7)
        if item is None:
            return ""
        stored = item.data(Qt.ItemDataRole.UserRole)
        return str(stored or item.text())

    def _selected_record(self) -> Optional[dict]:
        if not self.table.selectionModel().hasSelection():
            return None
        row = self.table.currentRow()
        if row < 0 or row >= len(self._records):
            return None
        return self._records[row]

    @staticmethod
    def _can_retry(record: dict) -> bool:
        if str(record.get("status") or "") != "completed":
            return False
        pp_status = str(record.get("postprocess_status") or "")
        if pp_status in ("pending", "processing"):
            return False
        if pp_status == "completed":
            output = str(record.get("postprocess_output_path") or "")
            if output and Path(output).is_file():
                return False
        return True

    def _update_post_actions(self) -> None:
        record = self._selected_record()
        if record is None:
            for button in (
                self.btn_detail,
                self.btn_open_source,
                self.btn_open_output,
                self.btn_open_folder,
                self.btn_retry,
            ):
                button.setEnabled(False)
            self.post_selection_label.setText(
                "选择记录后可查看封装详情、打开文件或重新封装"
            )
            self.selection_info.hide()
            return
        has_job = bool(record.get("postprocess_status"))
        source_path = str(record.get("file_path") or "")
        output_path = str(record.get("postprocess_output_path") or "")
        error = str(record.get("postprocess_error") or "").strip()
        self.btn_detail.setEnabled(has_job)
        self.btn_detail.setToolTip(
            "查看后处理命令、退出码、日志与历次尝试" if has_job else "尚未执行封装"
        )
        self.btn_open_source.setEnabled(bool(source_path))
        self.btn_open_source.setToolTip(
            source_path or "缺少原始文件路径"
        )
        has_output = bool(output_path and Path(output_path).is_file())
        self.btn_open_output.setEnabled(has_output)
        self.btn_open_output.setToolTip(
            output_path
            if has_output
            else (
                "封装文件尚未生成（跳过封装时与原始文件相同）"
                if output_path
                else "尚无封装文件"
            )
        )
        self.btn_open_folder.setEnabled(bool(source_path or output_path))
        self.btn_open_folder.setToolTip(
            "在文件资源管理器中定位选中记录的文件"
        )
        can_retry = self._can_retry(record)
        self.btn_retry.setEnabled(can_retry)
        self.btn_retry.setToolTip(
            "对已完成的原始录制重新执行无损封装"
            if can_retry
            else "封装正在进行或已完成，无需重复执行"
        )
        pp_text = postprocess_status_text(record)
        if pp_text.startswith("录制已完成"):
            summary_text = pp_text
        else:
            summary_text = f"录制{status_label(record.get('status'))}"
            if pp_text != "—":
                summary_text += f" · {pp_text}"
        self.post_selection_label.setText(
            f"已选择 #{record.get('id')} · {summary_text}"
        )
        info_lines = [f"原始文件：{source_path or '（未记录）'}"]
        if output_path:
            info_lines.append(
                f"封装文件：{output_path}"
                + ("" if has_output or output_path == source_path else "（当前不存在）")
            )
        if error:
            info_lines.append(f"失败原因：{error}")
        self.selection_info.setText("\n".join(info_lines))
        self.selection_info.setProperty(
            "tone", "danger" if error else "normal"
        )
        repolish(self.selection_info)
        self.selection_info.show()

    def _on_detail_clicked(self) -> None:
        record = self._selected_record()
        if record is not None and record.get("id") is not None:
            self.postprocess_detail_requested.emit(int(record["id"]))

    def _on_open_source_clicked(self) -> None:
        record = self._selected_record()
        if record is not None:
            path = str(record.get("file_path") or "")
            if path:
                self.open_file_requested.emit(path)

    def _on_open_output_clicked(self) -> None:
        record = self._selected_record()
        if record is not None:
            path = str(record.get("postprocess_output_path") or "")
            if path:
                self.open_file_requested.emit(path)

    def _on_open_folder_clicked(self) -> None:
        record = self._selected_record()
        if record is not None:
            path = str(
                record.get("postprocess_output_path")
                or record.get("file_path")
                or ""
            )
            if path:
                self.open_folder_requested.emit(path)

    def _on_retry_clicked(self) -> None:
        record = self._selected_record()
        if record is not None and record.get("id") is not None:
            self.postprocess_retry_requested.emit(int(record["id"]))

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
        record = self._selected_record()
        menu = QMenu(self)
        menu.addAction("打开文件", lambda: self.open_file_requested.emit(path))
        menu.addAction(
            "打开所在文件夹", lambda: self.open_folder_requested.emit(path)
        )
        menu.addAction(
            "复制文件路径",
            lambda: QApplication.clipboard().setText(path),
        )
        if record is not None:
            has_job = bool(record.get("postprocess_status"))
            detail_action = menu.addAction("查看封装详情")
            detail_action.setEnabled(has_job)
            detail_action.triggered.connect(
                lambda _checked=False: self._on_detail_clicked()
            )
            retry_action = menu.addAction("重新封装")
            retry_action.setEnabled(self._can_retry(record))
            retry_action.triggered.connect(
                lambda _checked=False: self._on_retry_clicked()
            )
        menu.exec(self.table.viewport().mapToGlobal(position))

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.empty_state.set_theme_tokens(tokens)
        self._status_delegate.set_theme_tokens(tokens)
        self._postprocess_delegate.set_theme_tokens(tokens)
        self._anchor_delegate.set_theme_tokens(tokens)
        self.btn_refresh.setIcon(icons.icon("refresh", tokens.text_secondary, 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        self.btn_detail.setIcon(icons.icon("logs", tokens.text_secondary, 16))
        self.btn_open_source.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        self.btn_retry.setIcon(icons.icon("refresh", "#FFFFFF", 16))
        self.search_input.actions()[0].setIcon(
            icons.icon("search", tokens.text_muted, 15)
        )


class LogsPage(QWidget):
    """运行日志页。"""

    open_dir_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT

        layout = _page_layout(self)

        self.btn_clear = QPushButton("清空显示")
        self.btn_clear.setProperty("variant", "ghost")
        self.btn_open_dir = QPushButton("打开日志目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        for button in (self.btn_clear, self.btn_open_dir):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            PageHeader(
                "运行日志",
                "查看运行日志与错误信息（敏感信息已脱敏）。",
                [self.btn_open_dir, self.btn_clear],
            )
        )

        toolbar = QFrame()
        toolbar.setObjectName("ToolbarCard")
        summary_row = QHBoxLayout(toolbar)
        summary_row.setContentsMargins(14, 8, 12, 8)
        summary_row.setSpacing(14)
        self.count_total = QLabel("0 条")
        self.count_warning = QLabel("0 警告")
        self.count_error = QLabel("0 错误")
        self.count_total.setObjectName("Secondary")
        self.count_warning.setObjectName("WarningLabel")
        self.count_error.setObjectName("ErrorLabel")
        for label in (self.count_total, self.count_warning, self.count_error):
            summary_row.addWidget(label)
        summary_row.addSpacing(8)
        self.level_filter = QComboBox()
        self.level_filter.addItem("全部级别", 0)
        self.level_filter.addItem("仅警告与错误", 2)
        self.level_filter.addItem("仅错误", 3)
        self.level_filter.setFixedWidth(140)
        summary_row.addWidget(self.level_filter)
        summary_row.addStretch(1)
        self.copy_hint = QLabel("")
        self.copy_hint.setObjectName("SuccessLabel")
        summary_row.addWidget(self.copy_hint)
        self.btn_copy_errors = QPushButton("复制错误")
        self.btn_copy_errors.setProperty("variant", "secondary")
        self.btn_copy_errors.setCursor(Qt.CursorShape.PointingHandCursor)
        summary_row.addWidget(self.btn_copy_errors)
        layout.addWidget(toolbar)

        content_card = SectionCard(
            title="实时日志",
            subtitle="时间 · 级别 · 来源 · 内容，按级别着色；敏感信息已脱敏",
            flush=True,
        )
        self.log_meta = QLabel("上限 500 行 · 仅本机")
        self.log_meta.setObjectName("Muted")
        content_card.body.addWidget(self.log_meta, 0, Qt.AlignmentFlag.AlignRight)
        self.log_widget = LogWidget()
        self.log_widget.setPlaceholderText("暂无日志输出…")
        content_card.add_widget(self.log_widget, 1)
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
    """设置中心页：左侧分类导航 + 右侧分组配置。"""

    settings_saved = Signal(object)
    backup_requested = Signal()
    restore_requested = Signal()
    diagnostics_requested = Signal()

    SECTION_SPECS = (
        ("appearance", "外观", "sun"),
        ("recording", "录制与监控", "record"),
        ("storage", "存储与归档", "folder"),
        ("account", "账户与 Cookie", "key"),
        ("environment", "运行环境与版本", "settings"),
        ("data", "诊断与数据安全", "shield-check"),
    )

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
        self._backup_enabled = backup_enabled
        self._restore_enabled = restore_enabled

        layout = _page_layout(self)

        self.btn_save = QPushButton("保存设置")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            PageHeader(
                "设置",
                "外观、录制、存储、账户与诊断设置。",
                [self.btn_save],
            )
        )

        body = QHBoxLayout()
        body.setSpacing(14)
        nav_card = QFrame()
        nav_card.setObjectName("SettingsNav")
        nav_card.setFixedWidth(184)
        nav_layout = QVBoxLayout(nav_card)
        nav_layout.setContentsMargins(8, 10, 8, 10)
        nav_layout.setSpacing(3)
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: dict[str, QPushButton] = {}
        for index, (key, label, icon_name) in enumerate(self.SECTION_SPECS):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("settingsNav", True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIconSize(QSize(16, 16))
            button.clicked.connect(
                lambda _checked=False, page=index: self._show_section(page)
            )
            self._nav_group.addButton(button, index)
            self._nav_buttons[key] = button
            nav_layout.addWidget(button)
        nav_layout.addStretch(1)
        self._nav_icons = {
            key: icon_name for key, _label, icon_name in self.SECTION_SPECS
        }
        body.addWidget(nav_card, 0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.section_stack = QStackedWidget()
        self._scroll.setWidget(self.section_stack)
        body.addWidget(self._scroll, 1)
        layout.addLayout(body, 1)

        self.panel = SettingsPanel(
            service, current, theme_manager=theme_manager, parent=self
        )
        sections = self.panel.take_sections()
        # 设置面板只作为字段与保存逻辑容器，不参与页面布局。
        self.panel.hide()
        self.panel.error_label.hide()

        self.data_card = self._build_data_card(backup_enabled, restore_enabled)
        self.save_status = QLabel("")
        self.save_status.setObjectName("SuccessLabel")
        self.save_status.setWordWrap(True)
        self.data_card.layout().addWidget(self.save_status)

        section_map = {
            "appearance": [sections.get("appearance")],
            "recording": [sections.get("recording")],
            "storage": [sections.get("storage"), sections.get("archive")],
            "account": [sections.get("account")],
            "environment": [sections.get("environment")],
            "data": [self.data_card],
        }
        self._section_pages: list[QWidget] = []
        for key, _label, _icon in self.SECTION_SPECS:
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 4, 0)
            page_layout.setSpacing(14)
            cards = [card for card in section_map.get(key, []) if card is not None]
            if not cards:
                placeholder = QLabel("当前未启用该设置分组。")
                placeholder.setObjectName("Secondary")
                page_layout.addWidget(placeholder)
            for card in cards:
                page_layout.addWidget(card)
            page_layout.addStretch(1)
            self._section_pages.append(page)
            self.section_stack.addWidget(page)
        # 保存状态显示放在数据安全卡片中，避免占用主布局高度。

        self.btn_save.clicked.connect(self._on_save)
        self.btn_backup.clicked.connect(self.backup_requested.emit)
        self.btn_restore.clicked.connect(self.restore_requested.emit)
        self.btn_diagnostics.clicked.connect(self.diagnostics_requested.emit)
        self.panel.error_label.hide()
        self._show_section(0)

    def _build_data_card(self, backup_enabled: bool, restore_enabled: bool) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        data_layout = QVBoxLayout(card)
        data_layout.setContentsMargins(18, 16, 18, 16)
        data_layout.setSpacing(8)
        data_title = QLabel("备份、恢复与诊断")
        data_title.setObjectName("SectionTitle")
        data_layout.addWidget(data_title)
        data_text = QLabel(
            "备份数据库；恢复会在下次启动时生效，录制文件不会被删除。"
            "诊断报告仅在您主动导出时生成，只保存在本机，不会自动上传。"
            "异常排查请先查看「运行日志」页的错误与警告级别记录。"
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
        for button in (self.btn_backup, self.btn_restore, self.btn_diagnostics):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        button_row.addWidget(self.btn_backup)
        button_row.addWidget(self.btn_restore)
        button_row.addWidget(self.btn_diagnostics)
        button_row.addStretch(1)
        data_layout.addLayout(button_row)
        return card

    def _show_section(self, index: int) -> None:
        index = max(0, min(index, len(self._section_pages) - 1))
        button = self._nav_group.button(index)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        self.section_stack.setCurrentIndex(index)
        self._scroll.verticalScrollBar().setValue(0)

    def _on_save(self) -> None:
        self.save_status.setText("")
        saved = self.panel.save()
        if saved is None:
            self.save_status.setObjectName("ErrorLabel")
            detail = self.panel.error_label.text().strip()
            self.save_status.setText(detail or "设置保存失败，请检查输入")
            repolish(self.save_status)
            return
        self.save_status.setObjectName("SuccessLabel")
        self.save_status.setText("设置已保存")
        repolish(self.save_status)
        self.settings_saved.emit(saved)

    def sync_theme(self) -> None:
        self.panel.sync_theme()

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.btn_save.setIcon(icons.icon("check", "#FFFFFF", 16))
        self.btn_backup.setIcon(icons.icon("shield", tokens.text_secondary, 16))
        self.btn_restore.setIcon(icons.icon("refresh", tokens.text_secondary, 16))
        self.btn_diagnostics.setIcon(
            icons.icon("logs", tokens.text_secondary, 16)
        )
        for key, button in self._nav_buttons.items():
            button.setIcon(
                icons.stateful_icon(
                    self._nav_icons[key],
                    tokens.text_secondary,
                    tokens.accent_fg,
                    tokens.text_muted,
                    16,
                )
            )
        self._show_section(
            max(0, self.section_stack.currentIndex())
        )
