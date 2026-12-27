"""录制库页面（P0-02）：检索、筛选、容量统计、一致性检查与安全删除。"""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..application.media_probe_service import MediaProbeService
from ..application.recording_library_service import (
    ConsistencyReport,
    DeleteReport,
    RecordingLibraryService,
)
from ..domain.recording_query import RecordingQuery
from ..infrastructure.safe_fileops import SafeFileOpsError
from . import icons
from .components import (
    PILL_TONE_ROLE,
    PageHeader,
    SectionCard,
    StatusPillDelegate,
)
from .theme import LAYOUT, LIGHT, ThemeTokens
from .widgets import (
    ThemedDialog,
    _format_time,
    ask_confirm,
    show_info,
    show_warning,
    sync_wrapped_label_height,
)

logger = logging.getLogger(__name__)

COLUMNS = (
    "ID", "主播", "房间号", "开始时间", "时长", "大小", "状态", "归档", "收藏", "文件路径"
)

_SORT_OPTIONS = (
    ("最新优先", "newest"),
    ("最早优先", "oldest"),
    ("文件最大", "largest"),
    ("文件最小", "smallest"),
    ("时长最长", "longest"),
    ("时长最短", "shortest"),
)

_STATUS_LABELS = {
    "recording": "录制中",
    "completed": "已完成",
    "failed": "失败",
    "interrupted": "中断",
    "deleted": "已删除",
}
_STATUS_TONES = {
    "recording": "accent",
    "completed": "success",
    "failed": "danger",
    "interrupted": "warning",
    "deleted": "neutral",
}
_ARCHIVE_LABELS = {
    "none": "未归档",
    "pending": "待归档",
    "copying": "复制中",
    "verifying": "校验中",
    "archived": "已归档",
    "failed": "归档失败",
    "skipped": "已跳过",
}
_ARCHIVE_TONES = {
    "none": "neutral",
    "pending": "warning",
    "copying": "info",
    "verifying": "info",
    "archived": "success",
    "failed": "danger",
    "skipped": "neutral",
}
_METADATA_LABELS = {
    "none": "未提取",
    "pending": "提取中",
    "ready": "已就绪",
    "failed": "提取失败",
}
_ISSUE_LABELS = {
    "missing": "数据库有记录但文件缺失",
    "size_mismatch": "文件大小与记录不一致",
    "archive_missing": "归档文件缺失",
    "orphan_file": "磁盘文件无数据库记录",
}


def human_size(size: Optional[int]) -> str:
    if size is None:
        return "--"
    value = float(max(0, int(size)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def _duration_text(started: Optional[str], ended: Optional[str], status: str) -> str:
    if status == "recording":
        return "录制中"
    if not started or not ended:
        return "--"
    try:
        begin = datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ")
        finish = datetime.strptime(ended, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return "--"
    seconds = max(0, int((finish - begin).total_seconds()))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


class _TagDialog(ThemedDialog):
    """选择与新建录制标签。"""

    def __init__(
        self,
        service: RecordingLibraryService,
        tags: list[dict],
        selected_ids: list[int],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("录制标签")
        self.setMinimumWidth(340)
        self._service = service
        self._selected = {int(value) for value in selected_ids}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        title = QLabel("录制标签")
        title.setObjectName("DialogTitle")
        layout.addWidget(title)
        lead = QLabel("勾选已有标签，或输入名称新建标签后保存。")
        lead.setObjectName("DialogLead")
        layout.addWidget(lead)
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)
        for tag in tags:
            self._add_item(tag)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.new_edit = QLineEdit()
        self.new_edit.setPlaceholderText("新标签名称")
        self.btn_add = QPushButton("添加标签")
        row.addWidget(self.new_edit, 1)
        row.addWidget(self.btn_add)
        layout.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        ok_button.setText("确定")
        ok_button.setProperty("variant", "primary")
        cancel_button.setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.btn_add.clicked.connect(self._create_tag)
        self.new_edit.returnPressed.connect(self._create_tag)
        layout.addWidget(buttons)

    def _add_item(self, tag: dict) -> None:
        item = QListWidgetItem(str(tag.get("name") or ""))
        tag_id = int(tag.get("id"))
        item.setData(Qt.ItemDataRole.UserRole, tag_id)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(
            Qt.CheckState.Checked
            if tag_id in self._selected
            else Qt.CheckState.Unchecked
        )
        self.list_widget.addItem(item)

    def _create_tag(self) -> None:
        name = self.new_edit.text().strip()
        if not name:
            return
        try:
            tag_id = self._service.create_tag(name)
        except ValueError as exc:
            show_warning(self, "无法添加标签", str(exc))
            return
        self._selected.add(tag_id)
        self._add_item({"id": tag_id, "name": name})
        self.new_edit.clear()

    def selected_tag_ids(self) -> list[int]:
        ids: list[int] = []
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                ids.append(int(item.data(Qt.ItemDataRole.UserRole)))
        return ids


class _AnchorProfileDialog(ThemedDialog):
    """编辑主播档案（简介、备注、头像路径）。"""

    def __init__(self, profile: Optional[dict], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("主播档案")
        self.setMinimumWidth(420)
        profile = profile or {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        title = QLabel("主播档案")
        title.setObjectName("DialogTitle")
        layout.addWidget(title)
        lead = QLabel("这些信息仅保存在本机数据库中，用于录制库内查看。")
        lead.setObjectName("DialogLead")
        layout.addWidget(lead)
        form = QFormLayout()
        form.setSpacing(10)
        form.setHorizontalSpacing(14)

        self.bio_edit = QLineEdit(str(profile.get("bio") or ""))
        self.bio_edit.setPlaceholderText("一句话简介")
        bio_label = QLabel("简介")
        bio_label.setObjectName("FieldLabel")
        form.addRow(bio_label, self.bio_edit)

        avatar_row = QHBoxLayout()
        avatar_row.setSpacing(8)
        self.avatar_edit = QLineEdit(str(profile.get("avatar_path") or ""))
        self.avatar_edit.setPlaceholderText("可选，本地图片路径")
        self.btn_browse = QPushButton("浏览…")
        avatar_row.addWidget(self.avatar_edit, 1)
        avatar_row.addWidget(self.btn_browse)
        avatar_label = QLabel("头像")
        avatar_label.setObjectName("FieldLabel")
        form.addRow(avatar_label, avatar_row)

        self.note_edit = QPlainTextEdit(str(profile.get("note") or ""))
        self.note_edit.setPlaceholderText("备注、风格偏好、联系方式等")
        self.note_edit.setFixedHeight(96)
        note_label = QLabel("备注")
        note_label.setObjectName("FieldLabel")
        form.addRow(note_label, self.note_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        ok_button.setText("保存")
        ok_button.setProperty("variant", "primary")
        cancel_button.setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.btn_browse.clicked.connect(self._browse)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择头像图片",
            "",
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self.avatar_edit.setText(path)

    def values(self) -> tuple[str, str, str]:
        return (
            self.avatar_edit.text().strip(),
            self.bio_edit.text().strip(),
            self.note_edit.toPlainText().strip(),
        )


class LibraryPage(QWidget):
    """录制库页面；所有磁盘检查与删除都经过服务层的安全约束。"""

    scan_finished = Signal(object)

    def __init__(
        self,
        service: RecordingLibraryService,
        parent: Optional[QWidget] = None,
        *,
        media_service: Optional[MediaProbeService] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._service = service
        self._media_service = media_service
        self._rows: list[dict] = []
        self._tokens: Optional[ThemeTokens] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(10)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_scan = QPushButton("一致性检查")
        self.btn_scan.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir = QPushButton("打开所在目录")
        self.btn_open_dir.setProperty("variant", "ghost")
        self.btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_file = QPushButton("打开文件")
        self.btn_favorite = QPushButton("收藏所选")
        self.btn_tags = QPushButton("编辑标签…")
        self.btn_profile = QPushButton("主播档案…")
        self.btn_delete = QPushButton("删除所选…")
        self.btn_delete.setProperty("variant", "danger")
        self.btn_more = QPushButton("更多")
        self.btn_more.setProperty("variant", "ghost")
        self.btn_more.setCursor(Qt.CursorShape.PointingHandCursor)
        more_menu = QMenu(self.btn_more)
        for button, icon_name in (
            (self.btn_open_file, "folder"),
            (self.btn_favorite, "star"),
            (self.btn_tags, "edit"),
            (self.btn_profile, "rooms"),
            (self.btn_delete, "delete"),
        ):
            action = more_menu.addAction(button.text())
            action.setIcon(icons.icon(icon_name, LIGHT.text_secondary, 15))
            action.triggered.connect(button.click)
            button.setParent(self)
            button.hide()
        self.btn_more.setMenu(more_menu)
        layout.addWidget(
            PageHeader(
                "录制库",
                "检索、筛选、容量统计与一致性检查；删除操作始终需要确认。",
                [self.btn_refresh, self.btn_scan, self.btn_open_dir, self.btn_more],
                eyebrow="Recording Library",
            )
        )

        filter_card = SectionCard(margins=(12, 8, 12, 8), spacing=6)
        self.keyword_edit = QLineEdit()
        self.keyword_edit.setObjectName("SearchInput")
        self.keyword_edit.setPlaceholderText("搜索主播名称、房间号或文件名…")
        self.keyword_edit.setClearButtonEnabled(True)
        self.keyword_edit.addAction(
            icons.icon("search", LIGHT.text_muted, 15),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.keyword_edit.setMinimumWidth(140)
        self.date_from_edit = QLineEdit()
        self.date_from_edit.setPlaceholderText("YYYY-MM-DD")
        self.date_from_edit.setToolTip("开始日期，格式 YYYY-MM-DD")
        self.date_from_edit.setMaximumWidth(132)
        self.date_to_edit = QLineEdit()
        self.date_to_edit.setPlaceholderText("YYYY-MM-DD")
        self.date_to_edit.setToolTip("结束日期，格式 YYYY-MM-DD")
        self.date_to_edit.setMaximumWidth(132)
        self.status_combo = QComboBox()
        for label, value in (
            ("全部状态", ""),
            ("已完成", "completed"),
            ("失败", "failed"),
            ("中断", "interrupted"),
            ("录制中", "recording"),
        ):
            self.status_combo.addItem(label, value)
        self.archive_combo = QComboBox()
        for label, value in (
            ("全部归档状态", ""),
            ("未归档", "none"),
            ("待归档", "pending"),
            ("已归档", "archived"),
            ("归档失败", "failed"),
            ("已跳过", "skipped"),
        ):
            self.archive_combo.addItem(label, value)
        self.favorite_combo = QComboBox()
        for label, value in (
            ("全部收藏", ""),
            ("仅收藏", "yes"),
            ("未收藏", "no"),
        ):
            self.favorite_combo.addItem(label, value)
        self.tag_combo = QComboBox()
        self.tag_combo.addItem("全部标签", 0)
        self.sort_combo = QComboBox()
        for label, value in _SORT_OPTIONS:
            self.sort_combo.addItem(label, value)
        self.btn_search = QPushButton("检索")
        self.btn_search.setProperty("variant", "primary")
        self.btn_search.setCursor(Qt.CursorShape.PointingHandCursor)

        keyword_row = QHBoxLayout()
        keyword_row.setSpacing(8)
        keyword_row.addWidget(self.keyword_edit, 1)
        keyword_row.addWidget(self.btn_search)
        filter_card.add_layout(keyword_row)

        date_row = QHBoxLayout()
        date_row.setSpacing(8)
        date_caption = QLabel("录制日期")
        date_caption.setObjectName("Muted")
        date_row.addWidget(date_caption)
        date_row.addWidget(self.date_from_edit)
        date_to_sep = QLabel("至")
        date_to_sep.setObjectName("Muted")
        date_row.addWidget(date_to_sep)
        date_row.addWidget(self.date_to_edit)
        date_row.addStretch(1)
        filter_card.add_layout(date_row)

        # 筛选控件按可用宽度自动换行：高 DPI 小屏时两行排列，避免横向滚动或裁切。
        self._filter_widget = QWidget()
        self._filter_grid = QGridLayout(self._filter_widget)
        self._filter_grid.setContentsMargins(0, 0, 0, 0)
        self._filter_grid.setSpacing(8)
        self._filter_combos = [
            self.status_combo,
            self.archive_combo,
            self.favorite_combo,
            self.tag_combo,
            self.sort_combo,
        ]
        self._filter_columns = 0
        for combo in self._filter_combos:
            combo.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
        self._set_filter_columns(self._preferred_filter_columns())
        filter_card.add_widget(self._filter_widget)
        layout.addWidget(filter_card)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("Muted")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        body = QHBoxLayout()
        body.setSpacing(12)

        self.table_card = SectionCard(flush=True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(LAYOUT.ROW_HEIGHT)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.setMouseTracking(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setHorizontalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        header_view = self.table.horizontalHeader()
        header_view.setFixedHeight(LAYOUT.HEADER_HEIGHT)
        header_view.setHighlightSections(False)
        header_view.setStretchLastSection(False)
        header_view.setMinimumSectionSize(36)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(9, QHeaderView.ResizeMode.Fixed)
        for column, width in (
            (3, 148),
            (4, 66),
            (5, 80),
            (6, 86),
            (7, 86),
            (8, 38),
        ):
            self.table.setColumnWidth(column, width)
        for column in (0, 2, 9):
            self.table.setColumnHidden(column, True)
        self._status_delegate = StatusPillDelegate(parent=self.table)
        self._archive_delegate = StatusPillDelegate(parent=self.table)
        self.table.setItemDelegateForColumn(6, self._status_delegate)
        self.table.setItemDelegateForColumn(7, self._archive_delegate)

        self.empty_state = _LibraryEmpty(
            "还没有匹配的录制",
            "调整关键字、日期或筛选条件后重试；录制完成后记录会自动出现在这里。",
        )
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        self.table_card.add_widget(self.stack)
        body.addWidget(self.table_card, 1)

        detail = QFrame()
        detail.setObjectName("SectionCard")
        detail.setMinimumWidth(190)
        detail.setMaximumWidth(240)
        self._detail_card = detail
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(12, 10, 12, 10)
        detail_layout.setSpacing(6)
        detail_title = QLabel("录制详情")
        detail_title.setObjectName("CardTitle")
        detail_layout.addWidget(detail_title)
        self.preview_label = QLabel("暂无封面")
        self.preview_label.setObjectName("Preview")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(82)
        self.preview_label.setMaximumHeight(112)
        self.preview_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.preview_label.setWordWrap(True)
        detail_layout.addWidget(self.preview_label)
        self.detail_label = QLabel("选择一条录制查看详情")
        self.detail_label.setObjectName("Secondary")
        self.detail_label.setWordWrap(True)
        self.detail_label.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )
        self.detail_label.setMinimumHeight(0)
        self.detail_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.detail_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        detail_layout.addWidget(self.detail_label, 1)
        note_row = QHBoxLayout()
        note_row.setSpacing(6)
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("添加备注…")
        self.note_edit.setToolTip("为当前选中的录制添加备注")
        note_row.addWidget(self.note_edit, 1)
        self.btn_save_note = QPushButton("保存")
        self.btn_save_note.setToolTip("保存备注")
        self.btn_save_note.setFixedWidth(58)
        self.btn_save_note.setCursor(Qt.CursorShape.PointingHandCursor)
        note_row.addWidget(self.btn_save_note)
        detail_layout.addLayout(note_row)
        detail_actions = QHBoxLayout()
        detail_actions.setSpacing(6)
        self.btn_detail_open_file = QPushButton("打开文件")
        self.btn_detail_open_dir = QPushButton("所在目录")
        for button in (self.btn_detail_open_file, self.btn_detail_open_dir):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            detail_actions.addWidget(button)
        detail_layout.addLayout(detail_actions)
        self.btn_probe = QPushButton("提取媒体信息")
        self.btn_probe.setToolTip("在后台重新读取时长、分辨率与编码，并生成缩略图")
        self.btn_probe.setEnabled(media_service is not None)
        self.btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        detail_layout.addWidget(self.btn_probe)
        body.addWidget(detail)
        layout.addLayout(body, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("Secondary")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.btn_refresh.clicked.connect(self.reload)
        self.btn_search.clicked.connect(self.reload)
        self.keyword_edit.returnPressed.connect(self.reload)
        self.btn_scan.clicked.connect(self._start_scan)
        self.btn_delete.clicked.connect(self._delete_selected)
        self.btn_open_dir.clicked.connect(self._open_selected_folder)
        self.btn_open_file.clicked.connect(self._open_selected_file)
        self.btn_detail_open_file.clicked.connect(self._open_selected_file)
        self.btn_detail_open_dir.clicked.connect(self._open_selected_folder)
        self.btn_probe.clicked.connect(self._probe_selected)
        self.btn_favorite.clicked.connect(self._toggle_favorite)
        self.btn_tags.clicked.connect(self._edit_tags)
        self.btn_profile.clicked.connect(self._edit_profile)
        self.btn_save_note.clicked.connect(self._save_note)
        self.table.itemSelectionChanged.connect(self._update_detail)
        self.scan_finished.connect(self._on_scan_finished)
        self.empty_state.action_requested.connect(self._on_empty_action)
        if self._media_service is not None:
            self._media_service.media_updated.connect(self._on_media_updated)
        self._apply_responsive_layout(self.width() or 1120)

    # ---------- 布局 ----------
    @staticmethod
    def _preferred_filter_columns() -> int:
        target = 0
        screen = QApplication.primaryScreen()
        if screen is not None:
            target = screen.availableGeometry().width() - 260
        return 5 if target >= 780 else 3

    def _apply_filter_layout(self) -> None:
        host = self.window()
        width = host.width() if host is not None and host is not self else self.width()
        columns = 5 if width >= 1000 else 3
        self._set_filter_columns(columns)
        self._apply_responsive_layout(width)

    def _apply_responsive_layout(self, width: int) -> None:
        compact = width < 1080
        self._detail_card.setMaximumWidth(196 if compact else 240)
        self._detail_card.setMinimumWidth(180 if compact else 208)
        self.table.setColumnHidden(7, compact)
        self.table.setColumnHidden(0, True)
        self.table.setColumnHidden(2, True)
        self.table.setColumnHidden(9, True)

    def _set_filter_columns(self, columns: int) -> None:
        if columns == self._filter_columns:
            return
        self._filter_columns = columns
        for combo in self._filter_combos:
            self._filter_grid.removeWidget(combo)
        for index, combo in enumerate(self._filter_combos):
            self._filter_grid.addWidget(combo, index // columns, index % columns)
        for column in range(5):
            self._filter_grid.setColumnStretch(column, 1 if column < columns else 0)
        self.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().resizeEvent(event)
        self._apply_filter_layout()

    def _update_empty_state(self) -> None:
        has_rows = bool(self._rows)
        self.stack.setCurrentWidget(self.table if has_rows else self.empty_state)
        if has_rows:
            return
        filtered = bool(
            self.keyword_edit.text().strip()
            or self.date_from_edit.text().strip()
            or self.date_to_edit.text().strip()
            or self.status_combo.currentData()
            or self.archive_combo.currentData()
            or self.favorite_combo.currentData()
            or int(self.tag_combo.currentData() or 0)
        )
        if filtered:
            self.empty_state.set_text(
                "没有符合筛选条件的录制",
                "调整关键字、日期或筛选条件后重试。",
                "清空筛选",
            )
        else:
            self.empty_state.set_text(
                "还没有录制记录",
                "录制完成后，文件与元数据会自动出现在这里。",
                "刷新列表",
            )

    def _on_empty_action(self) -> None:
        if self._rows:
            self.reload()
            return
        filtered = bool(
            self.keyword_edit.text().strip()
            or self.date_from_edit.text().strip()
            or self.date_to_edit.text().strip()
            or self.status_combo.currentData()
            or self.archive_combo.currentData()
            or self.favorite_combo.currentData()
            or int(self.tag_combo.currentData() or 0)
        )
        if filtered:
            self.keyword_edit.clear()
            self.date_from_edit.clear()
            self.date_to_edit.clear()
            self.status_combo.setCurrentIndex(0)
            self.archive_combo.setCurrentIndex(0)
            self.favorite_combo.setCurrentIndex(0)
            self.tag_combo.setCurrentIndex(0)
            self.reload()
        else:
            self.reload()

    # ---------- 查询 ----------
    def current_query(self) -> RecordingQuery:
        favorite_value = str(self.favorite_combo.currentData() or "")
        favorite = None
        if favorite_value == "yes":
            favorite = True
        elif favorite_value == "no":
            favorite = False
        tag_id = int(self.tag_combo.currentData() or 0)
        return RecordingQuery(
            keyword=self.keyword_edit.text().strip(),
            date_from=self.date_from_edit.text().strip(),
            date_to=self.date_to_edit.text().strip(),
            status=str(self.status_combo.currentData() or ""),
            archive_status=str(self.archive_combo.currentData() or ""),
            favorite=favorite,
            tag_ids=(tag_id,) if tag_id > 0 else (),
            sort_by=str(self.sort_combo.currentData() or "newest"),
            limit=1000,
        )

    def _reload_tag_filter(self) -> None:
        current = int(self.tag_combo.currentData() or 0)
        try:
            tags = self._service.list_tags()
        except Exception:  # noqa: BLE001 - 标签读取失败不影响主检索
            logger.warning("读取标签失败", exc_info=True)
            return
        self.tag_combo.blockSignals(True)
        self.tag_combo.clear()
        self.tag_combo.addItem("全部标签", 0)
        for tag in tags:
            self.tag_combo.addItem(str(tag.get("name") or ""), int(tag["id"]))
        index = self.tag_combo.findData(current)
        if index >= 0:
            self.tag_combo.setCurrentIndex(index)
        self.tag_combo.blockSignals(False)

    def reload(self) -> None:
        self._reload_tag_filter()
        query = self.current_query()
        try:
            self._rows = self._service.search(query)
            total = self._service.count(query)
            stats = self._service.storage_stats()
            disks = self._service.disk_usage()
        except Exception as exc:  # noqa: BLE001 - 查询失败不得导致崩溃
            logger.exception("录制库查询失败")
            self.status_label.setText(f"查询失败：{exc}")
            return
        self._populate(self._rows)
        self._update_empty_state()
        used_text = human_size(stats.get("total_bytes"))
        summary = (
            f"匹配 {total} 条，当前显示 {len(self._rows)} 条；"
            f"库内共 {stats.get('total_count', 0)} 条 / {used_text}。"
        )
        recordings_disk = disks.get("recordings")
        if recordings_disk:
            summary += (
                f" 录制卷可用 {human_size(recordings_disk['free'])}"
                f" / {human_size(recordings_disk['total'])}；"
            )
        archive_disk = disks.get("archive")
        if archive_disk:
            summary += f" 归档卷可用 {human_size(archive_disk['free'])}。"
        self.summary_label.setText(summary)
        self.status_label.setText("")
        self._update_detail()

    def _populate(self, rows: list[dict]) -> None:
        try:
            tag_map = self._service.recording_tag_map(
                [int(row["id"]) for row in rows if row.get("id") is not None]
            )
        except Exception:  # noqa: BLE001 - 标签展示失败不影响录制列表
            logger.warning("读取录制标签失败", exc_info=True)
            tag_map = {}
        tokens = self._tokens or LIGHT
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(rows))
            for row_index, row in enumerate(rows):
                values = (
                    str(row.get("id", "")),
                    str(row.get("display_name_snapshot") or "--"),
                    str(row.get("web_rid_snapshot") or "--"),
                    _format_time(row.get("started_at")),
                    _duration_text(
                        row.get("started_at"), row.get("ended_at"), row.get("status") or ""
                    ),
                    human_size(row.get("file_size")),
                    _STATUS_LABELS.get(row.get("status") or "", row.get("status") or "--"),
                    _ARCHIVE_LABELS.get(
                        row.get("archive_status") or "", row.get("archive_status") or "--"
                    ),
                    "★" if row.get("favorite") else "",
                    str(row.get("archive_path") or row.get("file_path") or "--"),
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    if column == 0:
                        item.setData(Qt.ItemDataRole.UserRole, row.get("id"))
                    elif column == 6:
                        item.setData(
                            PILL_TONE_ROLE,
                            _STATUS_TONES.get(row.get("status") or "", "neutral"),
                        )
                    elif column == 7:
                        item.setData(
                            PILL_TONE_ROLE,
                            _ARCHIVE_TONES.get(
                                row.get("archive_status") or "", "neutral"
                            ),
                        )
                    elif column == 8 and text:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                        item.setForeground(QColor(tokens.accent_fg))
                        item.setToolTip("已收藏")
                    self.table.setItem(row_index, column, item)
                names = tag_map.get(int(row["id"])) if row.get("id") is not None else None
                if names:
                    self.table.item(row_index, 1).setToolTip("标签：" + "、".join(names))
        finally:
            self.table.setUpdatesEnabled(True)

    def selected_recording_ids(self) -> list[int]:
        ids: list[int] = []
        for index in self.table.selectionModel().selectedRows():
            item = self.table.item(index.row(), 0)
            if item is not None:
                value = item.data(Qt.ItemDataRole.UserRole)
                if value is not None:
                    ids.append(int(value))
        return ids

    def _selected_row(self) -> Optional[dict]:
        ids = set(self.selected_recording_ids())
        for row in self._rows:
            if int(row.get("id", -1)) in ids:
                return row
        return None

    # ---------- 详情与媒体信息 ----------
    def _update_detail(self) -> None:
        row = self._selected_row()
        has_selection = row is not None
        self.btn_favorite.setEnabled(has_selection)
        self.btn_tags.setEnabled(has_selection)
        self.btn_profile.setEnabled(has_selection)
        self.note_edit.setEnabled(has_selection)
        self.btn_save_note.setEnabled(has_selection)
        self.btn_detail_open_file.setEnabled(has_selection)
        self.btn_detail_open_dir.setEnabled(has_selection)
        if row is None:
            self.preview_label.clear()
            self.preview_label.setText("暂无封面")
            self.detail_label.setText("选择一条录制查看详情")
            self.note_edit.clear()
            return

        resolution = "--"
        if row.get("width") and row.get("height"):
            resolution = f"{int(row['width'])}×{int(row['height'])}"
        codecs = " / ".join(
            value for value in (row.get("video_codec"), row.get("audio_codec")) if value
        ) or "--"
        duration = row.get("duration_s")
        if duration is None:
            duration_text = _duration_text(
                row.get("started_at"), row.get("ended_at"), row.get("status") or ""
            )
        else:
            total = max(0, int(float(duration)))
            hours, remainder = divmod(total, 3600)
            minutes, secs = divmod(remainder, 60)
            duration_text = (
                f"{hours}:{minutes:02d}:{secs:02d}"
                if hours
                else f"{minutes}:{secs:02d}"
            )
        meta_status = _METADATA_LABELS.get(
            row.get("metadata_status") or "none", row.get("metadata_status") or "--"
        )
        lines = [
            f"主播：{row.get('display_name_snapshot') or '--'}",
            f"房间号：{row.get('web_rid_snapshot') or '--'}",
            f"开始：{_format_time(row.get('started_at'))}",
            f"时长：{duration_text}",
            f"分辨率：{resolution}",
            f"编码：{codecs}",
            f"大小：{human_size(row.get('file_size'))}",
            f"状态：{_STATUS_LABELS.get(row.get('status') or '', row.get('status') or '--')}",
            f"归档：{_ARCHIVE_LABELS.get(row.get('archive_status') or '', row.get('archive_status') or '--')}",
            f"媒体信息：{meta_status}",
        ]
        if row.get("metadata_error"):
            lines.append(f"提示：{row['metadata_error']}")
        try:
            tags = self._service.get_recording_tags(int(row["id"]))
        except Exception:  # noqa: BLE001 - 标签读取失败不影响详情
            logger.warning("读取录制标签失败", exc_info=True)
            tags = []
        lines.append("标签：" + ("、".join(str(tag.get("name")) for tag in tags) or "--"))
        room_id = row.get("room_id")
        if room_id is not None:
            try:
                profile = self._service.get_anchor_profile(int(room_id))
            except Exception:  # noqa: BLE001
                profile = None
            if profile and (profile.get("bio") or profile.get("note")):
                lines.append(
                    "主播档案：" + "；".join(
                        value for value in (profile.get("bio"), profile.get("note")) if value
                    )
                )
        self.detail_label.setText("\n".join(lines))

        self.note_edit.setText(str(row.get("note") or ""))
        self.preview_label.clear()
        self.preview_label.setText("暂无封面")
        thumbnail = row.get("thumbnail_path")
        if thumbnail:
            pixmap = QPixmap(str(thumbnail))
            if not pixmap.isNull():
                self.preview_label.setPixmap(
                    pixmap.scaled(
                        220,
                        124,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                self.preview_label.setText("")

    def _on_media_updated(self, recording_id: int, payload: dict) -> None:
        for row in self._rows:
            if int(row.get("id", -1)) != int(recording_id):
                continue
            row.update(payload)
            break
        self._update_detail()
        if payload.get("metadata_status") == "ready":
            self.status_label.setText(f"媒体信息已更新：#{recording_id}")
        elif payload.get("metadata_status") == "failed":
            self.status_label.setText(
                f"媒体信息提取失败：#{recording_id}（{payload.get('error') or '未知原因'}）"
            )

    def _probe_selected(self) -> None:
        if self._media_service is None:
            self.status_label.setText("当前运行方式未启用媒体信息提取")
            return
        row = self._selected_row()
        if row is None:
            self.status_label.setText("请先选择一条录制记录")
            return
        if row.get("status") == "recording":
            self.status_label.setText("录制进行中，结束后再提取媒体信息")
            return
        recording_id = int(row.get("id"))
        if self._media_service.enqueue(recording_id, force=True):
            self.status_label.setText(f"已提交媒体信息提取：#{recording_id}")
        else:
            self.status_label.setText(f"#{recording_id} 已在提取队列中")

    # ---------- 资产组织 ----------
    def _row_index(self, recording_id: int) -> int:
        for index in range(self.table.rowCount()):
            item = self.table.item(index, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == recording_id:
                return index
        return -1

    def _toggle_favorite(self) -> None:
        row = self._selected_row()
        if row is None:
            self.status_label.setText("请先选择一条录制记录")
            return
        recording_id = int(row["id"])
        favorite = not bool(row.get("favorite"))
        try:
            updated = self._service.set_favorite(recording_id, favorite)
        except Exception as exc:  # noqa: BLE001 - 失败必须可见
            logger.exception("更新收藏状态失败")
            self.status_label.setText(f"收藏状态更新失败：{exc}")
            return
        if not updated:
            self.status_label.setText("收藏状态更新失败：记录不存在")
            return
        row["favorite"] = 1 if favorite else 0
        index = self._row_index(recording_id)
        if index >= 0:
            item = self.table.item(index, 8)
            if item is not None:
                item.setText("★" if favorite else "")
        self.status_label.setText(
            f"#{recording_id} 已{'收藏' if favorite else '取消收藏'}"
        )

    def _save_note(self) -> None:
        row = self._selected_row()
        if row is None:
            self.status_label.setText("请先选择一条录制记录")
            return
        recording_id = int(row["id"])
        note = self.note_edit.text().strip()
        try:
            updated = self._service.set_note(recording_id, note)
        except Exception as exc:  # noqa: BLE001
            logger.exception("保存备注失败")
            self.status_label.setText(f"备注保存失败：{exc}")
            return
        if not updated:
            self.status_label.setText("备注保存失败：记录不存在")
            return
        row["note"] = note
        self.status_label.setText(f"#{recording_id} 备注已保存")

    def _edit_tags(self) -> None:
        row = self._selected_row()
        if row is None:
            self.status_label.setText("请先选择一条录制记录")
            return
        recording_id = int(row["id"])
        try:
            tags = self._service.list_tags()
            selected = [
                int(tag["id"]) for tag in self._service.get_recording_tags(recording_id)
            ]
        except Exception as exc:  # noqa: BLE001
            logger.exception("读取标签失败")
            self.status_label.setText(f"读取标签失败：{exc}")
            return
        dialog = _TagDialog(self._service, tags, selected, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self._service.set_recording_tags(recording_id, dialog.selected_tag_ids())
        except Exception as exc:  # noqa: BLE001
            logger.exception("保存标签失败")
            self.status_label.setText(f"保存标签失败：{exc}")
            return
        self._reload_tag_filter()
        self._update_detail()
        self.status_label.setText(f"#{recording_id} 标签已更新")

    def _edit_profile(self) -> None:
        row = self._selected_row()
        if row is None or row.get("room_id") is None:
            self.status_label.setText("请先选择一条有房间信息的录制记录")
            return
        room_id = int(row["room_id"])
        try:
            profile = self._service.get_anchor_profile(room_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("读取主播档案失败")
            self.status_label.setText(f"读取主播档案失败：{exc}")
            return
        dialog = _AnchorProfileDialog(profile, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        avatar, bio, note = dialog.values()
        try:
            self._service.set_anchor_profile(
                room_id, avatar_path=avatar, bio=bio, note=note
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("保存主播档案失败")
            self.status_label.setText(f"保存主播档案失败：{exc}")
            return
        self._update_detail()
        self.status_label.setText("主播档案已保存")

    # ---------- 打开文件 ----------
    def _open_selected_folder(self) -> None:
        row = self._selected_row()
        if row is None:
            self.status_label.setText("请先选择一条录制记录")
            return
        path = Path(row.get("file_path") or "")
        target = path.parent if path.name else path
        if not target.is_dir():
            self.status_label.setText(f"目录不存在：{target}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _open_selected_file(self) -> None:
        row = self._selected_row()
        if row is None:
            self.status_label.setText("请先选择一条录制记录")
            return
        path = Path(row.get("file_path") or "")
        if not path.is_file():
            archived = row.get("archive_path")
            if archived and Path(archived).is_file():
                path = Path(archived)
        if not path.is_file():
            self.status_label.setText(f"文件不存在：{path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ---------- 一致性检查 ----------
    def _start_scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.status_label.setText("正在检查数据库与磁盘一致性…")

        def worker() -> None:
            try:
                report = self._service.scan_consistency()
            except Exception as exc:  # noqa: BLE001
                logger.exception("一致性检查失败")
                report = exc
            self.scan_finished.emit(report)

        threading.Thread(target=worker, name="dlr-library-scan", daemon=True).start()

    def _on_scan_finished(self, report: object) -> None:
        self.btn_scan.setEnabled(True)
        if not isinstance(report, ConsistencyReport):
            self.status_label.setText(f"一致性检查失败：{report}")
            return
        counts = report.counts()
        if not counts:
            self.status_label.setText(
                f"一致性检查通过：{report.checked_records} 条记录与磁盘一致。"
            )
            return
        details = "；".join(
            f"{_ISSUE_LABELS.get(kind, kind)} {count} 条"
            for kind, count in sorted(counts.items())
        )
        self.status_label.setText(f"发现不一致：{details}。详见弹窗。")
        lines = [
            f"{_ISSUE_LABELS.get(issue.kind, issue.kind)}：{issue.path}"
            f"（{issue.detail}）"
            for issue in report.issues[:20]
        ]
        if len(report.issues) > 20:
            lines.append(f"……其余 {len(report.issues) - 20} 条未显示")
        show_warning(
            self,
            "一致性检查",
            f"已检查 {report.checked_records} 条记录，发现 {len(report.issues)} 个问题：\n\n"
            + "\n".join(lines),
        )

    # ---------- 删除 ----------
    def _delete_selected(self) -> None:
        ids = self.selected_recording_ids()
        if not ids:
            self.status_label.setText("请先选择要清理的录制记录")
            return
        selected_rows = [
            row for row in self._rows if int(row.get("id", -1)) in set(ids)
        ]
        total_bytes = sum(int(row.get("file_size") or 0) for row in selected_rows)
        archived = sum(
            1 for row in selected_rows if row.get("archive_status") == "archived"
        )
        warning = (
            f"将把 {len(ids)} 个录制文件（约 {human_size(total_bytes)}）移入回收站。"
            "录制中的任务不会被删除。"
        )
        if archived:
            warning += f"\n其中 {archived} 条已有归档副本，本次只清理录制目录中的源文件。"
        if not ask_confirm(
            self,
            "确认清理录制文件",
            warning,
            ok_text="移入回收站",
            cancel_text="取消",
            danger=True,
        ):
            return
        try:
            report = self._service.delete_recordings(ids)
        except SafeFileOpsError as exc:
            show_warning(self, "删除失败", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("删除录制文件失败")
            show_warning(self, "删除失败", str(exc))
            return
        self._show_delete_result(report)
        self.reload()

    def _show_delete_result(self, report: DeleteReport) -> None:
        parts = [
            f"已移入回收站 {len(report.deleted)} 个文件，"
            f"释放约 {human_size(report.freed_bytes)}。"
        ]
        if report.archived_copies:
            parts.append(f"其中 {len(report.archived_copies)} 条保留了归档副本。")
        if report.skipped:
            detail = "；".join(
                f"#{recording_id}: {reason}" for recording_id, reason in report.skipped[:5]
            )
            parts.append(f"跳过 {len(report.skipped)} 条（{detail}）。")
        self.status_label.setText(" ".join(parts))

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._status_delegate.set_theme_tokens(tokens)
        self._archive_delegate.set_theme_tokens(tokens)
        self.empty_state.set_theme_tokens(tokens)
        self.btn_refresh.setIcon(icons.icon("refresh", tokens.text_secondary, 16))
        self.btn_scan.setIcon(icons.icon("shield-check", tokens.text_secondary, 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        self.btn_search.setIcon(icons.icon("search", "#FFFFFF", 16))
        self.btn_save_note.setIcon(icons.icon("check", tokens.text_secondary, 16))
        self.btn_probe.setIcon(icons.icon("activity", tokens.text_secondary, 16))
        self.btn_detail_open_file.setIcon(
            icons.icon("external", tokens.text_secondary, 15)
        )
        self.btn_detail_open_dir.setIcon(
            icons.icon("folder", tokens.text_secondary, 15)
        )
        self.keyword_edit.actions()[0].setIcon(
            icons.icon("search", tokens.text_muted, 15)
        )
        menu = self.btn_more.menu()
        if menu is not None:
            for action, icon_name in zip(
                menu.actions(),
                ("folder", "star", "edit", "rooms", "delete"),
            ):
                action.setIcon(
                    icons.icon(
                        icon_name,
                        tokens.danger if icon_name == "delete" else tokens.text_secondary,
                        15,
                    )
                )
        # 刷新收藏星标颜色
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 8)
            if item is not None and item.text():
                item.setForeground(QColor(tokens.accent_fg))


class _LibraryEmpty(QWidget):
    """录制库空状态（紧凑版，带引导按钮）。"""

    action_requested = Signal()

    def __init__(self, title: str, text: str, parent=None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = LIGHT
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 36, 24, 36)
        layout.setSpacing(8)
        layout.addStretch(1)
        self.icon_box = QFrame()
        self.icon_box.setObjectName("EmptyIcon")
        self.icon_box.setFixedSize(58, 58)
        icon_layout = QHBoxLayout(self.icon_box)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_layout.addWidget(self.icon_label)
        layout.addWidget(self.icon_box, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("EmptyTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)
        self.text_label = QLabel(text)
        self.text_label.setObjectName("EmptyText")
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label.setWordWrap(True)
        self.text_label.setFixedWidth(460)
        self.text_label.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum
        )
        layout.addWidget(self.text_label)
        self.action_button = QPushButton("刷新列表")
        self.action_button.setProperty("variant", "secondary")
        self.action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_button.clicked.connect(self.action_requested.emit)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.action_button)
        row.addStretch(1)
        layout.addSpacing(4)
        layout.addLayout(row)
        layout.addStretch(1)
        self._sync_text_layout()
        self.set_theme_tokens(LIGHT)

    def _sync_text_layout(self) -> None:
        sync_wrapped_label_height(self.text_label, max_width=460, horizontal_margins=48)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().resizeEvent(event)
        self._sync_text_layout()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        self._sync_text_layout()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._sync_text_layout()

    def set_text(self, title: str, text: str, action_text: str) -> None:
        self.title_label.setText(title)
        self.text_label.setText(text)
        self.action_button.setText(action_text)
        self._sync_text_layout()

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.icon_label.setPixmap(icons.pixmap("library", tokens.accent_fg, 26))
        self.action_button.setIcon(icons.icon("refresh", tokens.text_secondary, 15))
        self._sync_text_layout()
