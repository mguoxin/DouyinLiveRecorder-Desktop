"""GUI 组件：房间列表、日志、对话框与设置面板。

所有视觉颜色来自 :mod:`theme` 的语义令牌，不在控件内写死主题色。
"""
from __future__ import annotations

import html
import logging
import re
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..application.settings_service import (
    MAX_MIN_FREE_MB,
    MIN_MONITOR_INTERVAL_S,
    MAX_MONITOR_INTERVAL_S,
    QUALITY_OPTIONS,
    AppSettings,
    SettingsService,
)
from ..domain.models import (
    is_user_profile_input,
    validate_display_name,
    validate_web_rid,
)
from ..infrastructure.ffmpeg import probe_ffmpeg
from ..infrastructure.redaction import RedactingFormatter
from . import icons
from .components import (
    PILL_TONE_ROLE,
    ConfirmDialog,
    Spinner,
    StatusPillDelegate,
    ThemedDialog as _BaseThemedDialog,
    repolish,
    show_message_dialog,
    tone_colors,
)
from .theme import (
    LAYOUT,
    LIGHT,
    MODE_LABELS,
    MODE_SYSTEM,
    ThemeManager,
    ThemeTokens,
    app_is_dark,
    apply_title_bar,
)

logger = logging.getLogger(__name__)


COLUMNS = (
    "ID",
    "房间号",
    "主播名称",
    "直播状态",
    "最近解析",
    "监控",
    "录制",
    "自动监控",
    "自动录制",
)

_ROOM_STATE_LABELS = {
    "LIVE": "直播中",
    "OFFLINE_CONFIRMED": "等待开播",
    "OFFLINE": "等待开播",
    "UNKNOWN": "未知",
}
_PARSE_LABELS = {
    "SUCCESS": "解析正常",
    "FAILED": "解析失败",
    "RISK_CONTROL": "风控限制",
    "TIMEOUT": "超时",
    "OFFLINE": "等待开播",
}


# ---------------------------------------------------------------------------
# 通用对话框辅助：中文按钮、非原生文件选择、统一消息框
# ---------------------------------------------------------------------------
def localize_dialog_buttons(box: QDialogButtonBox) -> None:
    mapping = {
        QDialogButtonBox.StandardButton.Ok: "确定",
        QDialogButtonBox.StandardButton.Cancel: "取消",
        QDialogButtonBox.StandardButton.Close: "关闭",
        QDialogButtonBox.StandardButton.Save: "保存",
        QDialogButtonBox.StandardButton.Yes: "是",
        QDialogButtonBox.StandardButton.No: "否",
        QDialogButtonBox.StandardButton.Apply: "应用",
    }
    for standard, text in mapping.items():
        button = box.button(standard)
        if button is not None:
            button.setText(text)


def show_info(parent: Optional[QWidget], title: str, text: str) -> None:
    show_message_dialog(parent, title, text, tone="info", ok_text="确定")


def show_warning(parent: Optional[QWidget], title: str, text: str) -> None:
    show_message_dialog(parent, title, text, tone="warning", ok_text="知道了")


def ask_confirm(
    parent: Optional[QWidget],
    title: str,
    text: str,
    *,
    ok_text: str = "继续",
    cancel_text: str = "取消",
    danger: bool = False,
    informative: str = "",
) -> bool:
    dialog = ConfirmDialog(
        parent,
        title,
        text,
        informative=informative,
        ok_text=ok_text,
        cancel_text=cancel_text,
        danger=danger,
        tone="danger" if danger else "question",
    )
    return dialog.exec() == QDialog.DialogCode.Accepted


def _prepare_file_dialog(dialog: QFileDialog, accept_text: str) -> QFileDialog:
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setLabelText(QFileDialog.DialogLabel.Accept, accept_text)
    dialog.setLabelText(QFileDialog.DialogLabel.Reject, "取消")
    apply_title_bar(dialog, app_is_dark())
    return dialog


def choose_existing_file(
    parent: Optional[QWidget],
    title: str,
    directory: str,
    filters: list[str],
) -> str:
    dialog = _prepare_file_dialog(
        QFileDialog(parent, title, str(directory or "")), "选择"
    )
    dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    dialog.setNameFilters(filters)
    if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selectedFiles():
        return dialog.selectedFiles()[0]
    return ""


def choose_save_file(
    parent: Optional[QWidget],
    title: str,
    path: str,
    filters: list[str],
) -> str:
    dialog = _prepare_file_dialog(
        QFileDialog(parent, title, str(path or "")), "保存"
    )
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
    dialog.setFileMode(QFileDialog.FileMode.AnyFile)
    dialog.setNameFilters(filters)
    if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selectedFiles():
        return dialog.selectedFiles()[0]
    return ""


def choose_directory(
    parent: Optional[QWidget],
    title: str,
    directory: str,
) -> str:
    dialog = _prepare_file_dialog(
        QFileDialog(parent, title, str(directory or "")), "选择文件夹"
    )
    dialog.setFileMode(QFileDialog.FileMode.Directory)
    dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
    if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selectedFiles():
        return dialog.selectedFiles()[0]
    return ""


# ---------------------------------------------------------------------------
# 房间列表
# ---------------------------------------------------------------------------
# 录制列的结构化状态，避免用文本反推“录制中/重连中/失败”。
_RECORD_STATE_ROLE = int(Qt.ItemDataRole.UserRole) + 11
_RECORD_ATTEMPT_ROLE = int(Qt.ItemDataRole.UserRole) + 12
_RECORD_MAX_ATTEMPT_ROLE = int(Qt.ItemDataRole.UserRole) + 13
_LIVE_STATE_ROLE = int(Qt.ItemDataRole.UserRole) + 14
_ROOM_NICKNAME_ROLE = int(Qt.ItemDataRole.UserRole) + 15
_ROOM_RID_ROLE = int(Qt.ItemDataRole.UserRole) + 16
_RECORD_SOURCE_ROLE = int(Qt.ItemDataRole.UserRole) + 17
_ROOM_AVATAR_ROLE = int(Qt.ItemDataRole.UserRole) + 18
_RECORD_COVER_ROLE = int(Qt.ItemDataRole.UserRole) + 19


class HistoryAnchorDelegate(QStyledItemDelegate):
    """录制历史“主播”列：显示录制开始时的真实封面快照；旧记录统一占位。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = LIGHT

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def paint(self, painter: QPainter, option, index) -> None:  # type: ignore[override]
        tokens = self._tokens
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(tokens.selection))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(tokens.hover))
        else:
            painter.fillRect(rect, QColor(tokens.surface))
        painter.setPen(QPen(QColor(tokens.border), 1))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        thumb = QRectF(rect.left() + 10, rect.center().y() - 15, 52, 30)
        path = str(index.data(_RECORD_COVER_ROLE) or "")
        pixmap = QPixmap(path) if path else QPixmap()
        clip = QPainterPath()
        clip.addRoundedRect(thumb, 5, 5)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(thumb, QColor(tokens.surface_alt))
        if not pixmap.isNull():
            scaled = pixmap.scaled(
                104, 60,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - 104) // 2)
            sy = max(0, (scaled.height() - 60) // 2)
            painter.drawPixmap(thumb.toRect(), scaled, QRect(sx, sy, 104, 60))
        else:
            painter.setPen(QColor(tokens.text_muted))
            font = QFont(option.font)
            font.setPixelSize(10)
            painter.setFont(font)
            painter.drawText(thumb, int(Qt.AlignmentFlag.AlignCenter), "无快照")
        painter.restore()
        painter.setPen(QPen(QColor(tokens.border), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(thumb, 5, 5)

        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        font = QFont(option.font)
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(tokens.text))
        text_rect = QRectF(
            thumb.right() + 9,
            rect.top(),
            max(20, rect.right() - thumb.right() - 17),
            rect.height(),
        )
        elided = painter.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, int(text_rect.width())
        )
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            elided,
        )
        painter.restore()


class _RoomNameDelegate(QStyledItemDelegate):
    """主播列：圆形首字头像 + 昵称/房间号两级信息，保持原始文本不变。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = LIGHT

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def paint(self, painter: QPainter, option, index) -> None:  # type: ignore[override]
        tokens = self._tokens
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            background = QColor(tokens.selection)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            background = QColor(tokens.hover)
        else:
            background = QColor(tokens.surface)
        painter.fillRect(rect, background)
        painter.setPen(QPen(QColor(tokens.border), 1))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        name = str(index.data(Qt.ItemDataRole.DisplayRole) or "(未命名)")
        nickname = str(index.data(_ROOM_NICKNAME_ROLE) or "")
        rid = str(index.data(_ROOM_RID_ROLE) or "")
        sub_parts = []
        if nickname and nickname != name:
            sub_parts.append(f"@{nickname}")
        if rid:
            sub_parts.append(f"房间 {rid}")
        sub = "  ·  ".join(sub_parts)

        avatar_size = 30.0
        avatar = QRectF(
            rect.left() + 12,
            rect.center().y() - avatar_size / 2,
            avatar_size,
            avatar_size,
        )
        palette = [
            tokens.accent,
            tokens.info,
            tokens.success,
            tokens.warning,
            tokens.chart_5,
        ]
        avatar_path = str(index.data(_ROOM_AVATAR_ROLE) or "")
        avatar_pixmap = QPixmap(avatar_path) if avatar_path else QPixmap()
        color = QColor(palette[sum(ord(ch) for ch in name) % len(palette)])
        if not avatar_pixmap.isNull():
            # 真实主播头像：裁剪为圆形，不再叠加首字底色。
            clip = QPainterPath()
            clip.addEllipse(avatar)
            painter.save()
            painter.setClipPath(clip)
            scaled = avatar_pixmap.scaled(
                int(avatar_size * 2),
                int(avatar_size * 2),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - int(avatar_size * 2)) // 2)
            sy = max(0, (scaled.height() - int(avatar_size * 2)) // 2)
            painter.drawPixmap(avatar.toRect(), scaled, QRect(sx, sy, int(avatar_size * 2), int(avatar_size * 2)))
            painter.restore()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens.border), 1))
            painter.drawEllipse(avatar)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            soft = QColor(color)
            soft.setAlpha(46)
            painter.setBrush(soft)
            painter.drawEllipse(avatar)
            painter.setBrush(color)
            initial = next((ch for ch in name if not ch.isspace()), "?")
            initial_font = QFont(option.font)
            initial_font.setPixelSize(13)
            initial_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(initial_font)
            painter.setPen(QColor(color))
            painter.drawText(avatar, int(Qt.AlignmentFlag.AlignCenter), initial.upper())

        text_left = rect.left() + 50
        text_width = max(20, rect.width() - 60)
        name_font = QFont(option.font)
        name_font.setPixelSize(13)
        name_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(name_font)
        name_metrics = painter.fontMetrics()
        if sub:
            name_rect = QRectF(text_left, rect.top() + 7, text_width, 20)
        else:
            name_rect = QRectF(text_left, rect.top(), text_width, rect.height())
        elided = name_metrics.elidedText(
            name, Qt.TextElideMode.ElideRight, int(text_width)
        )
        painter.setPen(QColor(tokens.text))
        painter.drawText(
            name_rect,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            elided,
        )
        if sub:
            sub_font = QFont(option.font)
            sub_font.setPixelSize(11)
            painter.setFont(sub_font)
            sub_metrics = painter.fontMetrics()
            sub_elided = sub_metrics.elidedText(
                sub, Qt.TextElideMode.ElideRight, int(text_width)
            )
            painter.setPen(QColor(tokens.text_muted))
            painter.drawText(
                QRectF(text_left, rect.top() + 26, text_width, 18),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                sub_elided,
            )
        painter.restore()


class _LiveStateDelegate(QStyledItemDelegate):
    """直播状态胶囊：颜色 + 文案双重表达，避免仅靠颜色区分。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = LIGHT

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def paint(self, painter: QPainter, option, index) -> None:  # type: ignore[override]
        tokens = self._tokens
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            background = QColor(tokens.selection)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            background = QColor(tokens.hover)
        else:
            background = QColor(tokens.surface)
        painter.fillRect(rect, background)
        painter.setPen(QPen(QColor(tokens.border), 1))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        raw = str(index.data(_LIVE_STATE_ROLE) or "UNKNOWN")
        if raw == "LIVE":
            label, foreground, soft = "直播中", tokens.success, tokens.success_soft
        elif raw in ("OFFLINE_CONFIRMED", "OFFLINE"):
            label, foreground, soft = "等待开播", tokens.warning, tokens.warning_soft
        else:
            label, foreground, soft = "状态未知", tokens.text_secondary, tokens.surface_alt

        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(label) + 36
        height = 24
        pill = QRectF(
            rect.left() + 10,
            rect.center().y() - height / 2 + 0.5,
            width,
            height,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(soft))
        painter.drawRoundedRect(pill, height / 2, height / 2)
        painter.setBrush(QColor(foreground))
        painter.drawEllipse(QPointF(pill.left() + 11, pill.center().y()), 3.0, 3.0)
        painter.setPen(QColor(foreground))
        painter.drawText(
            QRectF(pill.left() + 19, pill.top(), pill.width() - 23, pill.height()),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            label,
        )
        painter.restore()


class _StatusPillDelegate(QStyledItemDelegate):
    """把“是/否”绘制成状态胶囊，同时保留原始单元格文本供逻辑使用。"""

    def __init__(self, kind: str, parent=None) -> None:
        super().__init__(parent)
        self._kind = kind
        self._tokens: ThemeTokens = LIGHT

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def paint(self, painter: QPainter, option, index) -> None:  # type: ignore[override]
        tokens = self._tokens
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            background = QColor(tokens.selection)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            background = QColor(tokens.hover)
        else:
            background = QColor(tokens.surface)
        painter.fillRect(rect, background)
        painter.setPen(QPen(QColor(tokens.border), 1))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        active = index.data(Qt.ItemDataRole.DisplayRole) == "是"
        if self._kind == "monitor":
            label = "监控中" if active else "未监控"
            foreground = tokens.success if active else tokens.text_muted
            soft = tokens.success_soft if active else tokens.surface_alt
        elif self._kind in ("auto_monitor", "auto_record"):
            label = "已开启" if active else "已关闭"
            if active:
                foreground = tokens.accent_fg
                soft = tokens.accent_soft
            else:
                foreground = tokens.text_muted
                soft = tokens.surface_alt
        else:
            state = index.data(_RECORD_STATE_ROLE)
            if state is None:
                state = "recording" if active else "idle"
            source = str(index.data(_RECORD_SOURCE_ROLE) or "")
            if state == "recording":
                if source == "manual":
                    label = "手动录制"
                    foreground = tokens.info
                    soft = tokens.info_soft
                elif source == "auto":
                    label = "自动录制"
                    foreground = tokens.accent_fg
                    soft = tokens.accent_soft
                else:
                    label = "录制中"
                    foreground = tokens.accent_fg
                    soft = tokens.accent_soft
            elif state == "reconnecting":
                attempt = index.data(_RECORD_ATTEMPT_ROLE) or 0
                max_attempts = index.data(_RECORD_MAX_ATTEMPT_ROLE) or 0
                label = (
                    f"续录 {attempt}/{max_attempts}"
                    if attempt and max_attempts
                    else "自动续录"
                )
                foreground = tokens.warning
                soft = tokens.warning_soft
            elif state == "failed":
                label = "录制失败"
                foreground = tokens.danger
                soft = tokens.danger_soft
            else:
                label = "未录制"
                foreground = tokens.text_muted
                soft = tokens.surface_alt

        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(label) + 36
        height = 24
        pill = QRectF(
            rect.left() + 10,
            rect.center().y() - height / 2 + 0.5,
            width,
            height,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(soft))
        painter.drawRoundedRect(pill, height / 2, height / 2)
        painter.setBrush(QColor(foreground))
        painter.drawEllipse(
            QPointF(pill.left() + 11, pill.center().y()), 3.0, 3.0
        )
        painter.setPen(QColor(foreground))
        painter.drawText(
            QRectF(
                pill.left() + 19,
                pill.top(),
                pill.width() - 23,
                pill.height(),
            ),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            label,
        )
        painter.restore()


class RoomListWidget(QTableWidget):
    """直播间列表表格。列结构与对外方法保持兼容。"""

    def __init__(self, parent=None) -> None:
        super().__init__(0, len(COLUMNS), parent)
        self.setObjectName("RoomTable")
        self.setHorizontalHeaderLabels(COLUMNS)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(False)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(56)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.horizontalHeader().setFixedHeight(LAYOUT.HEADER_HEIGHT)

        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        header.setStretchLastSection(False)
        header.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(0, 0)
        self.setColumnWidth(1, 96)
        self.setColumnWidth(3, 78)
        self.setColumnWidth(4, 80)
        self.setColumnWidth(5, 68)
        self.setColumnWidth(6, 90)
        self.setColumnWidth(7, 74)
        self.setColumnWidth(8, 74)
        self.hideColumn(0)

        self._name_delegate = _RoomNameDelegate(self)
        self._monitor_delegate = _StatusPillDelegate("monitor", self)
        self._record_delegate = _StatusPillDelegate("record", self)
        self._live_delegate = _LiveStateDelegate(self)
        self._auto_monitor_delegate = _StatusPillDelegate("auto_monitor", self)
        self._auto_record_delegate = _StatusPillDelegate("auto_record", self)
        self.setItemDelegateForColumn(2, self._name_delegate)
        self.setItemDelegateForColumn(3, self._live_delegate)
        self.setItemDelegateForColumn(5, self._monitor_delegate)
        self.setItemDelegateForColumn(6, self._record_delegate)
        self.setItemDelegateForColumn(7, self._auto_monitor_delegate)
        self.setItemDelegateForColumn(8, self._auto_record_delegate)

        self._tokens: ThemeTokens = LIGHT
        self._room_rows: dict[int, int] = {}  # room_id -> row index
        self._last_record_results: dict[int, str] = {}

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._name_delegate.set_theme_tokens(tokens)
        self._monitor_delegate.set_theme_tokens(tokens)
        self._record_delegate.set_theme_tokens(tokens)
        self._auto_monitor_delegate.set_theme_tokens(tokens)
        self._auto_record_delegate.set_theme_tokens(tokens)
        self._live_delegate.set_theme_tokens(tokens)
        for row in range(self.rowCount()):
            self._style_row(row)
        self.viewport().update()

    def _style_row(self, row: int) -> None:
        """按主题刷新行内文字颜色与字重（不改变用于逻辑/测试的文本）。"""
        tokens = self._tokens
        bold = QFont(self.font())
        bold.setBold(True)
        for column in range(self.columnCount()):
            item = self.item(row, column)
            if item is None:
                continue
            if column == 2:
                item.setFont(bold)
                item.setForeground(QColor(tokens.text))
            elif column == 3:
                item.setForeground(QColor(tokens.text_secondary))
            else:
                item.setForeground(QColor(tokens.text_secondary))

    def add_room(
        self,
        room_id: int,
        web_rid: str,
        display_name: str,
        *,
        nickname: str = "",
        auto_monitor: bool = True,
        auto_record: bool = True,
    ) -> None:
        if room_id in self._room_rows:
            return
        row = self.rowCount()
        self.insertRow(row)
        self._room_rows[room_id] = row
        self.setItem(row, 0, QTableWidgetItem(str(room_id)))
        self.setItem(row, 1, QTableWidgetItem(web_rid))
        name_item = QTableWidgetItem(display_name or "(未命名)")
        name_item.setData(_ROOM_NICKNAME_ROLE, nickname or "")
        name_item.setData(_ROOM_RID_ROLE, web_rid or "")
        name_item.setToolTip(
            f"{display_name or '(未命名)'}"
            + (f"\n昵称：{nickname}" if nickname and nickname != display_name else "")
            + f"\n房间号：{web_rid}"
        )
        self.setItem(row, 2, name_item)
        self.setItem(row, 3, QTableWidgetItem("未知"))
        self.setItem(row, 4, QTableWidgetItem("—"))
        self.setItem(row, 5, QTableWidgetItem("否"))
        self.setItem(row, 6, QTableWidgetItem("否"))
        self.setItem(row, 7, QTableWidgetItem("是" if auto_monitor else "否"))
        self.setItem(row, 8, QTableWidgetItem("是" if auto_record else "否"))
        self.item(row, 7).setToolTip("主播级自动监控开关（独立于自动录制）")
        self.item(row, 8).setToolTip("主播级开播自动录制开关")
        self.item(row, 0).setToolTip("内部房间 ID")
        self.item(row, 1).setToolTip(web_rid)
        self._style_row(row)

    def set_avatar_path(self, room_id: int, path: str) -> None:
        """设置真实主播头像缓存路径；不存在时保持首字占位。"""
        row = self._room_rows.get(room_id)
        if row is None:
            return
        item = self.item(row, 2)
        if item is None:
            return
        current = str(item.data(_ROOM_AVATAR_ROLE) or "")
        if current == (path or ""):
            return
        item.setData(_ROOM_AVATAR_ROLE, path or "")
        self.viewport().update()

    # ---------- 行状态 ----------
    def update_room(
        self, room_id: int, web_rid: str, display_name: str, *, nickname: str = ""
    ) -> None:
        row = self._room_rows.get(room_id)
        if row is None:
            return
        self.item(row, 1).setText(web_rid)
        self.item(row, 1).setToolTip(web_rid)
        name_item = self.item(row, 2)
        name_item.setText(display_name or "(未命名)")
        if nickname:
            name_item.setData(_ROOM_NICKNAME_ROLE, nickname)
        name_item.setData(_ROOM_RID_ROLE, web_rid or "")
        name_item.setToolTip(
            f"{display_name or '(未命名)'}"
            + (
                f"\n昵称：{name_item.data(_ROOM_NICKNAME_ROLE)}"
                if name_item.data(_ROOM_NICKNAME_ROLE)
                and name_item.data(_ROOM_NICKNAME_ROLE) != display_name
                else ""
            )
            + f"\n房间号：{web_rid}"
        )
        self._style_row(row)

    def remove_room(self, room_id: int) -> None:
        row = self._room_rows.pop(room_id, None)
        if row is not None:
            self.removeRow(row)
            # 重新映射后续行号
            for rid, r in list(self._room_rows.items()):
                if r > row:
                    self._room_rows[rid] = r - 1

    def update_state(self, room_id: int, snapshot: dict) -> None:
        row = self._room_rows.get(room_id)
        if row is None:
            return
        confirmed_raw = str(snapshot.get("last_confirmed_room_state") or "UNKNOWN")
        parse_raw = str(snapshot.get("last_parse_result") or "")
        confirmed_item = self.item(row, 3)
        confirmed_item.setText(
            _ROOM_STATE_LABELS.get(confirmed_raw, confirmed_raw or "未知")
        )
        confirmed_item.setData(_LIVE_STATE_ROLE, confirmed_raw)
        last_checked = str(
            snapshot.get("last_parse_success_at")
            or snapshot.get("last_state_at")
            or ""
        )
        confirmed_item.setToolTip(
            confirmed_raw + (f"\n最近检测：{last_checked}" if last_checked else "")
        )

        parse_item = self.item(row, 4)
        if parse_raw == "RISK_CONTROL":
            parse_item.setText("风控限制")
            parse_item.setToolTip(
                "抖音返回安全验证页面，暂时无法获取直播状态；监控会按间隔自动重试。"
                "可先在浏览器中打开抖音完成验证，稍后恢复。"
            )
        else:
            parse_item.setText(_PARSE_LABELS.get(parse_raw, parse_raw or "—"))
            parse_item.setToolTip(
                parse_raw + (f"\n最近检测：{last_checked}" if last_checked else "")
            )

    def set_auto_monitor(self, room_id: int, enabled: bool) -> None:
        row = self._room_rows.get(room_id)
        if row is not None and self.item(row, 7) is not None:
            text = "是" if enabled else "否"
            if self.item(row, 7).text() != text:
                self.item(row, 7).setText(text)

    def set_auto_record(self, room_id: int, enabled: bool) -> None:
        row = self._room_rows.get(room_id)
        if row is not None and self.item(row, 8) is not None:
            text = "是" if enabled else "否"
            if self.item(row, 8).text() != text:
                self.item(row, 8).setText(text)

    def auto_monitor(self, room_id: int) -> bool:
        row = self._room_rows.get(room_id)
        return bool(
            row is not None
            and self.item(row, 7) is not None
            and self.item(row, 7).text() == "是"
        )

    def auto_record(self, room_id: int) -> bool:
        row = self._room_rows.get(room_id)
        return bool(
            row is not None
            and self.item(row, 8) is not None
            and self.item(row, 8).text() == "是"
        )

    def set_last_recording_result(self, room_id: int, text: str) -> None:
        self._last_record_results[room_id] = text
        row = self._room_rows.get(room_id)
        if row is None or self.item(row, 6) is None:
            return
        base = self.item(row, 6).toolTip()
        marker = "\n最近录制："
        if marker in base:
            base = base.split(marker, 1)[0]
        self.item(row, 6).setToolTip(base + marker + text)

    def set_monitoring(self, room_id: int, monitoring: bool) -> None:
        row = self._room_rows.get(room_id)
        if row is not None and self.item(row, 5) is not None:
            text = "是" if monitoring else "否"
            if self.item(row, 5).text() != text:
                self.item(row, 5).setText(text)

    def set_recording(
        self, room_id: int, recording: bool, *, source: Optional[str] = None
    ) -> None:
        self.set_recording_state(
            room_id,
            "recording" if recording else "idle",
            source="auto" if (recording and source is None) else source,
        )

    def set_recording_state(
        self,
        room_id: int,
        state: str,
        *,
        attempt: int = 0,
        max_attempts: int = 0,
        source: Optional[str] = None,
    ) -> None:
        """更新录制列：idle / recording / reconnecting / failed。

        ``source`` 区分 ``auto``（自动/规则录制）与 ``manual``（用户手动录制）；
        仅影响胶囊标签显示，不改变录制引擎逻辑。
        """
        row = self._room_rows.get(room_id)
        if row is None:
            return
        item = self.item(row, 6)
        if item is None:
            return
        item.setText("是" if state == "recording" else "否")
        item.setData(_RECORD_STATE_ROLE, state)
        if source is not None:
            item.setData(_RECORD_SOURCE_ROLE, source)
        elif state == "idle":
            item.setData(_RECORD_SOURCE_ROLE, None)
        item.setData(_RECORD_ATTEMPT_ROLE, attempt if state == "reconnecting" else 0)
        item.setData(
            _RECORD_MAX_ATTEMPT_ROLE, max_attempts if state == "reconnecting" else 0
        )
        effective_source = item.data(_RECORD_SOURCE_ROLE)
        if state == "recording":
            if effective_source == "manual":
                tip = "正在手动录制（用户主动启动）"
            elif effective_source == "auto":
                tip = "正在自动录制（开播自动录制或规则触发）"
            else:
                tip = "正在录制"
        elif state == "reconnecting":
            tip = (
                f"录制中断，正在第 {attempt}/{max_attempts} 次自动续录"
                if attempt and max_attempts
                else "录制中断，正在自动续录"
            )
        elif state == "failed":
            tip = "录制失败，详情见日志页"
        else:
            tip = "当前未录制"
        last_result = self._last_record_results.get(room_id)
        if last_result:
            tip += f"\n最近录制：{last_result}"
        item.setToolTip(tip)

    def recording_source(self, room_id: int) -> str:
        row = self._room_rows.get(room_id)
        if row is None:
            return ""
        item = self.item(row, 6)
        if item is None:
            return ""
        return str(item.data(_RECORD_SOURCE_ROLE) or "")

    def monitoring(self, room_id: int) -> bool:
        row = self._room_rows.get(room_id)
        return bool(row is not None and self.item(row, 5).text() == "是")

    def recording(self, room_id: int) -> bool:
        row = self._room_rows.get(room_id)
        return bool(row is not None and self.item(row, 6).text() == "是")

    def recording_state(self, room_id: int) -> str:
        """返回录制列的结构化状态：idle / recording / reconnecting / failed。"""
        row = self._room_rows.get(room_id)
        if row is None:
            return "idle"
        item = self.item(row, 6)
        if item is None:
            return "idle"
        state = item.data(_RECORD_STATE_ROLE)
        if state:
            return str(state)
        return "recording" if item.text() == "是" else "idle"

    def selected_room_id(self) -> Optional[int]:
        rows = self.selectionModel().selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        item = self.item(row, 0)
        return int(item.text()) if item else None

    def selected_display_name(self) -> str:
        rows = self.selectionModel().selectedRows()
        if not rows:
            return ""
        item = self.item(rows[0].row(), 2)
        return item.text() if item else ""


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------
_STRUCTURED_LOG_RE = re.compile(
    r"^(\d{2}:\d{2}:\d{2})\|(DEBUG|INFO|WARNING|ERROR|CRITICAL)\|([^|]*)\|(.*)$",
    re.DOTALL,
)


class LogWidget(QPlainTextEdit):
    """日志展示区，限制最大行数并按级别着色，支持按级别过滤与复制错误。"""

    stats_changed = Signal()

    def __init__(self, max_blocks: int = 500, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("LogView")
        self.setReadOnly(True)
        self.setMaximumBlockCount(max_blocks)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        font = self.font()
        font.setFamily("Cascadia Mono")
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)
        self._messages: deque[tuple[Optional[int], str]] = deque()
        # 键为过滤等级：0=普通，2=警告，3=错误；不能直接作为列表下标。
        self._level_counts = {0: 0, 2: 0, 3: 0}
        self._tokens: ThemeTokens = LIGHT
        self._filter_level = 0
        self._max_blocks = max_blocks

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self._rerender()

    @staticmethod
    def _rank(levelno: Optional[int], message: str) -> int:
        if levelno is not None:
            if levelno >= logging.ERROR:
                return 3
            if levelno >= logging.WARNING:
                return 2
            return 0
        upper = message.upper()
        if "CRITICAL" in upper or "ERROR" in upper:
            return 3
        if "WARNING" in upper or " WARN " in upper:
            return 2
        return 0

    @staticmethod
    def _parse(message: str, levelno: Optional[int]) -> tuple[str, str, str, str]:
        """解析结构化日志前缀（时间|级别|来源|内容），兼容纯文本调用。"""
        match = _STRUCTURED_LOG_RE.match(message)
        if match:
            return match.group(1), match.group(2), match.group(3), match.group(4)
        rank = LogWidget._rank(levelno, message)
        stamp = time.strftime("%H:%M:%S")
        label = {3: "ERROR", 2: "WARN", 0: "INFO"}[rank]
        return stamp, label, "应用", message

    def counts(self) -> tuple[int, int, int]:
        return (
            self._level_counts[0],
            self._level_counts[2],
            self._level_counts[3],
        )

    def error_text(self) -> str:
        lines = []
        for levelno, message in self._messages:
            if self._rank(levelno, message) >= 3:
                stamp, label, source, body = self._parse(message, levelno)
                lines.append(f"{stamp} [{label}] {source} {body}")
        return "\n".join(lines)

    def set_level_filter(self, level: int) -> None:
        self._filter_level = int(level)
        self._rerender()

    def append_log(self, levelno_or_message, message: Optional[str] = None) -> None:
        """兼容两种调用：``append_log(text)`` 与信号 ``(levelno, text)``。"""
        if message is None:
            levelno: Optional[int] = None
            text = str(levelno_or_message)
        else:
            levelno = int(levelno_or_message)
            text = message
        if len(self._messages) >= self._max_blocks:
            old_level, old_text = self._messages.popleft()
            self._level_counts[self._rank(old_level, old_text)] -= 1
        self._messages.append((levelno, text))
        self._level_counts[self._rank(levelno, text)] += 1
        if self._rank(levelno, text) >= self._filter_level:
            self._append_rendered(levelno, text)
        self.stats_changed.emit()

    def clear_log(self) -> None:
        self._messages.clear()
        self._level_counts = {0: 0, 2: 0, 3: 0}
        self.clear()
        self.stats_changed.emit()

    def _level_color(self, levelno: Optional[int], message: str) -> str:
        rank = self._rank(levelno, message)
        if rank >= 3:
            return self._tokens.danger
        if rank >= 2:
            return self._tokens.warning
        return self._tokens.text_secondary

    def _render_html(self, levelno: Optional[int], message: str) -> str:
        tokens = self._tokens
        stamp, label, source, body = self._parse(message, levelno)
        rank = self._rank(levelno, message)
        if rank >= 3:
            level_fg, level_bg = tokens.danger, tokens.danger_soft
            body_fg = tokens.danger
        elif rank >= 2:
            level_fg, level_bg = tokens.warning, tokens.warning_soft
            body_fg = tokens.text
        else:
            level_fg, level_bg = tokens.info, tokens.info_soft
            body_fg = tokens.text_secondary
        pad_label = label.ljust(5)
        source_short = (source or "-")[:18]
        pad_source = source_short.ljust(18).replace(" ", "&nbsp;")
        stamp_escaped = html.escape(stamp)
        label_escaped = html.escape(pad_label).replace(" ", "&nbsp;")
        body_escaped = html.escape(body)
        return (
            f'<span style="color:{tokens.text_muted};">{stamp_escaped}</span>'
            f'<span style="color:{tokens.border_strong};">&nbsp;│&nbsp;</span>'
            f'<span style="color:{level_fg}; background-color:{level_bg};">&nbsp;'
            f"{label_escaped}&nbsp;</span>"
            f'<span style="color:{tokens.border_strong};">&nbsp;│&nbsp;</span>'
            f'<span style="color:{tokens.text_muted};">{pad_source}</span>'
            f'<span style="color:{tokens.border_strong};">&nbsp;│&nbsp;</span>'
            f'<span style="color:{body_fg};">{body_escaped}</span>'
        )

    def _append_rendered(self, levelno: Optional[int], message: str) -> None:
        self.appendHtml(self._render_html(levelno, message))

    def _rerender(self) -> None:
        self.clear()
        for levelno, message in self._messages:
            if self._rank(levelno, message) >= self._filter_level:
                self._append_rendered(levelno, message)


class QtLogBridge(QObject):  # type: ignore[name-defined]
    """将 logging 记录桥接到 Qt 信号，供 GUI 展示。

    处理器会挂到全局 root logger；窗口销毁前必须调用 ``close`` 解除挂载，
    否则后续日志会向已销毁的 QObject 发信号，导致进程崩溃。
    """

    log_emitted = Signal(int, str)

    def __init__(self, *, user_home: str = "", data_dir: str = "") -> None:
        super().__init__()
        self._closed = False
        self._handler = _QtLogHandler(self)
        # 界面日志与文件/控制台使用同一套脱敏规则，避免 GUI 成为脱敏旁路。
        self._handler.setFormatter(
            RedactingFormatter(
                "%(asctime)s|%(levelname)s|%(name)s|%(message)s",
                datefmt="%H:%M:%S",
                user_home=user_home,
                data_dir=data_dir,
            )
        )
        logging.getLogger().addHandler(self._handler)

    @property
    def handler(self) -> logging.Handler:
        return self._handler

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        logging.getLogger().removeHandler(self._handler)


class _QtLogHandler(logging.Handler):
    def __init__(self, bridge: "QtLogBridge") -> None:
        super().__init__()
        self._bridge = bridge

    def emit(self, record: logging.LogRecord) -> None:
        bridge = self._bridge
        if bridge._closed or not shiboken6.isValid(bridge):
            return
        try:
            msg = self.format(record)
            bridge.log_emitted.emit(record.levelno, msg)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# 录制历史
# ---------------------------------------------------------------------------
_STATUS_LABELS = {
    "recording": "录制中",
    "completed": "已完成",
    "failed": "失败",
    "interrupted": "已中断",
}


def _format_size(size: object) -> str:
    try:
        value = int(size or 0)
    except (TypeError, ValueError):
        return "—"
    if value <= 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} GB"


def status_label(status: object) -> str:
    text = str(status or "")
    return _STATUS_LABELS.get(text, text or "—")


_POSTPROCESS_LABELS = {
    "pending": "正在封装",
    "processing": "正在封装",
    "completed": "封装完成",
    "failed": "封装失败",
}
_POSTPROCESS_TONES = {
    "pending": "accent",
    "processing": "accent",
    "completed": "success",
    "failed": "danger",
}


def postprocess_status_text(record: dict) -> str:
    """后处理状态文案；录制成功但封装失败时明确区分为“录制已完成，格式封装失败”。"""
    status = str(record.get("postprocess_status") or "")
    if not status:
        return "—"
    if status == "failed":
        if str(record.get("status") or "") == "completed":
            return "录制已完成，格式封装失败"
        return "格式封装失败"
    return _POSTPROCESS_LABELS.get(status, status)


def postprocess_status_tone(record: dict) -> str:
    status = str(record.get("postprocess_status") or "")
    return _POSTPROCESS_TONES.get(status, "neutral")


def _format_time(value: object) -> str:
    """数据库存 UTC ISO 时间，界面按本机时区展示。"""
    text = str(value or "").strip()
    if not text:
        return "—"
    try:
        parsed = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return text
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _format_duration(started: object, ended: object) -> str:
    """把开始/结束时间换算为可读时长；缺失时显示占位符。"""
    start_text = str(started or "").strip()
    end_text = str(ended or "").strip()
    if not start_text or not end_text:
        return "—"
    try:
        start = datetime.strptime(start_text, "%Y-%m-%dT%H:%M:%SZ")
        end = datetime.strptime(end_text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return "—"
    total = int((end - start).total_seconds())
    if total <= 0:
        return "—"
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours} 小时 {minutes:02d} 分"
    if minutes:
        return f"{minutes} 分 {seconds:02d} 秒"
    return f"{seconds} 秒"


def _end_time_with_duration(record: dict) -> str:
    """结束时间单元格附带推算时长，避免增加列破坏既有列序。"""
    ended = _format_time(record.get("ended_at"))
    duration = _format_duration(record.get("started_at"), record.get("ended_at"))
    if duration == "—":
        return ended
    return f"{ended} · {duration.replace(' ', '')}"


def _format_time_compact(value: object) -> str:
    """历史主表紧凑时间（月-日 时:分:秒），完整年份见单元格提示。"""
    full = _format_time(value)
    if full == "—":
        return full
    if len(full) >= 19 and full[4] == "-" and full[7] == "-":
        return full[5:]
    return full


def _history_file_name(path: object) -> str:
    text = str(path or "").strip()
    if not text:
        return "—"
    return Path(text).name or text


def populate_history_table(table: QTableWidget, recordings: list[dict]) -> None:
    """填充只读历史表格。

    9 列为主界面新布局（增加时长、文件名、自动封装，便于区分原始/封装文件）；
    7/8 列为兼容旧历史弹窗/测试契约保留。
    """
    table.setRowCount(len(recordings))
    modern_layout = table.columnCount() >= 9
    status_tone_map = {
        "completed": "success",
        "failed": "danger",
        "interrupted": "warning",
        "recording": "accent",
        "reconnecting": "warning",
    }
    for row, record in enumerate(recordings):
        display_name = record.get("display_name_snapshot") or ""
        web_rid = record.get("web_rid_snapshot") or ""
        room_text = display_name or web_rid
        status_tone = status_tone_map.get(str(record.get("status", "")), "neutral")
        if modern_layout:
            source_path = str(record.get("file_path") or "")
            output_path = str(record.get("postprocess_output_path") or "")
            error = str(record.get("postprocess_error") or "").strip()
            values = (
                str(record.get("id", "")),
                room_text,
                _format_time_compact(record.get("started_at")),
                _format_time_compact(record.get("ended_at")),
                _format_duration(record.get("started_at"), record.get("ended_at")),
                status_label(record.get("status", "")),
                _format_size(record.get("file_size")),
                _history_file_name(source_path),
                postprocess_status_text(record),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 0:
                    item.setToolTip(f"录制记录 #{record.get('id', '')}")
                elif column == 1:
                    item.setData(
                        _RECORD_COVER_ROLE, str(record.get("cover_path") or "")
                    )
                    item.setToolTip(
                        f"{display_name} · 房间号 {web_rid}"
                        if display_name and web_rid
                        else (display_name or web_rid or "—")
                    )
                elif column == 2:
                    item.setToolTip(_format_time(record.get("started_at")))
                elif column == 3:
                    item.setToolTip(_format_time(record.get("ended_at")))
                elif column == 4:
                    duration = _format_duration(
                        record.get("started_at"), record.get("ended_at")
                    )
                    item.setToolTip(f"录制时长：{duration}")
                elif column == 5:
                    item.setData(PILL_TONE_ROLE, status_tone)
                elif column == 6:
                    item.setToolTip(f"{(record.get('file_size') or 0)} 字节")
                elif column == 7:
                    item.setData(Qt.ItemDataRole.UserRole, source_path)
                    if source_path:
                        missing = (
                            "（文件当前不存在）"
                            if not Path(source_path).is_file()
                            else ""
                        )
                        item.setToolTip(f"原始录制文件：{source_path}{missing}")
                    else:
                        item.setToolTip("缺少原始文件路径")
                elif column == 8:
                    item.setData(PILL_TONE_ROLE, postprocess_status_tone(record))
                    tip = value
                    if source_path:
                        tip += f"\n原始文件：{source_path}"
                    if output_path:
                        tip += f"\n封装文件：{output_path}"
                    if error:
                        tip += f"\n失败原因：{error}"
                    item.setToolTip(tip)
                table.setItem(row, column, item)
            continue

        has_postprocess_column = table.columnCount() >= 8
        values = (
            str(record.get("id", "")),
            room_text,
            _format_time(record.get("started_at")),
            _end_time_with_duration(record),
            status_label(record.get("status", "")),
            _format_size(record.get("file_size")),
            str(record.get("file_path") or ""),
        )
        if has_postprocess_column:
            values = values + (postprocess_status_text(record),)
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            if column == 1 and web_rid:
                item.setToolTip(
                    f"{display_name} · 房间号 {web_rid}" if display_name else web_rid
                )
            if column == 4:
                item.setData(PILL_TONE_ROLE, status_tone)
            if column == 7 and has_postprocess_column:
                item.setData(PILL_TONE_ROLE, postprocess_status_tone(record))
                error = str(record.get("postprocess_error") or "").strip()
                output = str(record.get("postprocess_output_path") or "").strip()
                tip = value
                if error:
                    tip += f"\n错误: {error}"
                if output:
                    tip += f"\n输出文件: {output}"
                item.setToolTip(tip)
            table.setItem(row, column, item)


def style_history_table(table: QTableWidget) -> None:
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(False)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setMouseTracking(True)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(LAYOUT.ROW_HEIGHT)
    header = table.horizontalHeader()
    header.setHighlightSections(False)
    header.setSectionsClickable(False)
    header.setFixedHeight(LAYOUT.HEADER_HEIGHT)
    header.setMinimumSectionSize(36)
    header.setDefaultAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    )
    header.setStretchLastSection(False)
    if table.columnCount() == 7:
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 0)
        table.setColumnWidth(2, 146)
        table.setColumnWidth(3, 236)
        table.setColumnWidth(4, 88)
        table.setColumnWidth(5, 86)
    elif table.columnCount() == 8:
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 0)
        table.setColumnWidth(2, 132)
        table.setColumnWidth(3, 196)
        table.setColumnWidth(4, 76)
        table.setColumnWidth(5, 80)
        table.setColumnWidth(7, 210)
    elif table.columnCount() == 9:
        widths = {
            0: 0,
            1: 188,
            2: 120,
            3: 120,
            4: 84,
            5: 84,
            6: 84,
            8: 104,
        }
        for column in range(9):
            header.setSectionResizeMode(
                column,
                QHeaderView.ResizeMode.Stretch
                if column == 7
                else QHeaderView.ResizeMode.Fixed,
            )
            if column in widths:
                table.setColumnWidth(column, widths[column])
    else:
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
    table.setColumnHidden(0, True)


class ThemedDialog(_BaseThemedDialog):
    """显示时同步原生标题栏深浅色并淡入的对话框基类。"""


class RecordingHistoryDialog(ThemedDialog):
    """只读录制历史列表。不提供删除操作，避免误删用户文件。"""

    def __init__(self, recordings: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("录制历史")
        self.resize(980, 480)

        headers = (
            "ID",
            "房间",
            "开始时间",
            "结束时间",
            "状态",
            "大小",
            "文件",
            "后处理",
        )
        self.table = QTableWidget(len(recordings), len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        style_history_table(self.table)
        populate_history_table(self.table, recordings)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        localize_dialog_buttons(buttons)
        buttons.rejected.connect(self.accept)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(1, 1, 1, 1)
        card_layout.addWidget(self.table)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(card)
        layout.addWidget(buttons)


class PostProcessDetailDialog(ThemedDialog):
    """展示单条录制记录的后处理详情与历次尝试记录。"""

    def __init__(
        self,
        record: dict,
        jobs: list[dict],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("封装详情")
        self.resize(760, 560)

        status = str(record.get("status") or "")
        summary = QLabel(
            f"录制状态：{status_label(status)}\n"
            f"后处理状态：{postprocess_status_text(record)}\n"
            f"原始文件：{record.get('file_path') or '—'}\n"
            f"输出文件：{record.get('postprocess_output_path') or '—'}"
        )
        summary.setObjectName("Secondary")
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        detail = QPlainTextEdit()
        detail.setReadOnly(True)
        detail.setPlainText(self._format_jobs(jobs))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        localize_dialog_buttons(buttons)
        buttons.rejected.connect(self.accept)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(1, 1, 1, 1)
        card_layout.addWidget(detail)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(summary)
        layout.addWidget(card, 1)
        layout.addWidget(buttons)

    @staticmethod
    def _format_jobs(jobs: list[dict]) -> str:
        if not jobs:
            return "尚未执行过后处理封装。"
        blocks: list[str] = []
        for job in jobs:
            lines = [
                f"第 {job.get('attempt_no') or '?'} 次 · 状态 {job.get('status') or '—'}"
                f" · 触发 {job.get('trigger') or '—'}",
                f"  源文件：{job.get('source_path') or '—'}",
                f"  输出文件：{job.get('output_path') or '—'}",
                f"  失败产物：{job.get('artifact_path') or '—'}",
                f"  容器：{job.get('container') or '—'}"
                f" · 退出码：{job.get('exit_code') if job.get('exit_code') is not None else '—'}"
                f" · 大小：{job.get('output_size') if job.get('output_size') is not None else '—'}",
                f"  开始：{job.get('started_at') or '—'}"
                f" · 结束：{job.get('finished_at') or '—'}",
                f"  错误：{job.get('error') or '无'}",
                f"  日志：{job.get('log_path') or '—'}",
            ]
            stderr = str(job.get("stderr") or "").strip()
            if stderr:
                lines.append("  完整输出（节选）：")
                lines.extend("    " + line for line in stderr.splitlines()[-20:])
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# 房间编辑 / 添加
# ---------------------------------------------------------------------------
class AddRoomDialog(ThemedDialog):
    """统一「添加主播 / 直播间」入口：同一个输入框识别 13 种抖音入口。

    单击「识别」后由后台线程调用注入的 ``resolver``（``MonitorService.resolve_entry``），
    GUI 线程只负责轮询和渲染结果；支持取消、防重复点击，识别成功后展示资源类型、
    昵称、身份标识、直播状态与建议操作，并由用户确认添加。
    """

    def __init__(self, parent=None, resolver=None, existing_checker=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("添加主播 / 直播间")
        self.setMinimumWidth(660)
        self._resolver = resolver
        self._existing_checker = existing_checker
        self._result = None
        self._result_input = ""
        self._candidates: list = []
        self._running = False
        self._cancel_requested = False
        self._thread = None
        self._timer = None
        self._poll_box: dict = {}
        self._auto_resolve_timer = QTimer(self)
        self._auto_resolve_timer.setSingleShot(True)
        self._auto_resolve_timer.setInterval(480)
        self._auto_resolve_timer.timeout.connect(self._maybe_auto_resolve)

        header = QHBoxLayout()
        header.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(icons.logo_pixmap(44))
        logo.setFixedSize(44, 44)
        header.addWidget(logo)
        header_text = QVBoxLayout()
        header_text.setSpacing(2)
        title = QLabel("添加主播 / 直播间")
        title.setObjectName("DialogTitle")
        lead = QLabel(
            "粘贴抖音 App 分享内容、链接，或输入抖音号 / UID / sec_uid / 房间号，"
            "程序会自动判断类型。"
        )
        lead.setObjectName("DialogLead")
        lead.setWordWrap(True)
        header_text.addWidget(title)
        header_text.addWidget(lead)
        header.addLayout(header_text, 1)

        self.web_rid_edit = QLineEdit()
        self.web_rid_edit.setPlaceholderText(
            "例如：https://v.douyin.com/… 或 https://www.douyin.com/user/…"
        )
        self.web_rid_edit.setClearButtonEnabled(True)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("可选，用于在列表中区分主播")
        self.name_edit.setClearButtonEnabled(True)

        source_label = QLabel("分享内容 / 链接 / 标识")
        source_label.setObjectName("FieldLabel")
        name_label = QLabel("显示名称")
        name_label.setObjectName("FieldLabel")

        self.type_hint = QLabel("")
        self.type_hint.setObjectName("Muted")
        self.type_hint.setWordWrap(True)

        self.error_label = QLabel("")
        self.error_label.setObjectName("ErrorLabel")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        # 识别结果卡片（默认隐藏）
        self.result_card = QFrame()
        self.result_card.setObjectName("Card")
        result_layout = QVBoxLayout(self.result_card)
        result_layout.setContentsMargins(12, 10, 12, 10)
        result_layout.setSpacing(6)
        self.result_title = QLabel("")
        self.result_title.setObjectName("FieldLabel")
        self.result_title.setWordWrap(True)
        result_layout.addWidget(self.result_title)
        self.candidate_combo = QComboBox()
        self.candidate_combo.hide()
        self.candidate_combo.currentIndexChanged.connect(self._on_candidate_changed)
        result_layout.addWidget(self.candidate_combo)
        self.result_detail = QLabel("")
        self.result_detail.setObjectName("Secondary")
        self.result_detail.setWordWrap(True)
        self.result_detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        result_layout.addWidget(self.result_detail)
        self.result_hint = QLabel("")
        self.result_hint.setObjectName("Muted")
        self.result_hint.setWordWrap(True)
        result_layout.addWidget(self.result_hint)
        self.result_card.hide()

        hint = QLabel(
            "短链会自动展开；识别失败会给出具体原因。主播未开播不代表链接无效，"
            "识别后仍可添加并建立长期监控。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        localize_dialog_buttons(buttons)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if self.ok_button is not None:
            self.ok_button.setText("识别")
            self.ok_button.setProperty("variant", "primary")
            self.ok_button.clicked.connect(self._on_primary)
        if self.cancel_button is not None:
            self.cancel_button.clicked.connect(self._on_cancel)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(10)
        layout.addLayout(header)
        layout.addSpacing(6)
        layout.addWidget(source_label)
        layout.addWidget(self.web_rid_edit)
        layout.addWidget(self.type_hint)
        layout.addWidget(self.result_card)
        layout.addSpacing(4)
        layout.addWidget(name_label)
        layout.addWidget(self.name_edit)
        layout.addWidget(self.error_label)
        layout.addSpacing(2)
        layout.addWidget(hint)
        layout.addSpacing(6)
        layout.addWidget(buttons)

        self.web_rid_edit.textChanged.connect(self._on_text_changed)
        self.web_rid_edit.returnPressed.connect(self._on_primary)
        self.name_edit.returnPressed.connect(self._on_primary)
        if self.ok_button is not None:
            self.ok_button.setDefault(True)
            self.ok_button.setAutoDefault(True)
        self._update_type_hint("")
        self.web_rid_edit.setFocus()

    # -- 属性 -------------------------------------------------------------
    @property
    def selected_candidate(self):
        index = self.candidate_combo.currentIndex()
        if 0 <= index < len(self._candidates):
            return self._candidates[index]
        return self._candidates[0] if self._candidates else None

    def values(self) -> tuple[str, str]:
        candidate = self.selected_candidate
        raw = candidate.web_rid if candidate is not None and candidate.web_rid else (
            self.web_rid_edit.text()
        )
        return raw, self.name_edit.text()

    # -- 本地提示 ---------------------------------------------------------
    @staticmethod
    def _looks_auto_resolvable(text: str) -> bool:
        """仅对完整抖音链接/分享文案自动触发识别，避免输入抖音号时联网骚扰。"""
        value = (text or "").strip().lower()
        if not value:
            return False
        has_link = "http://" in value or "https://" in value
        if not has_link:
            return False
        return (
            "douyin.com" in value
            or "iesdouyin.com" in value
            or "复制此链接" in value
            or "打开douyin" in value
        )

    def _maybe_auto_resolve(self) -> None:
        if self._running or self._resolver is None:
            return
        text = self.web_rid_edit.text().strip()
        if not text or self._result_input == text:
            return
        if self._result is not None and self._result_input == text:
            return
        if self._looks_auto_resolvable(text):
            self._on_primary()

    def _on_text_changed(self, text: str) -> None:
        self._reset_result()
        self._update_type_hint(text)
        self._auto_resolve_timer.stop()
        if self._resolver is not None and self._looks_auto_resolvable(text):
            self._auto_resolve_timer.start()

    def _reset_result(self) -> None:
        self._result = None
        self._result_input = ""
        self._candidates = []
        self.candidate_combo.clear()
        self.candidate_combo.hide()
        self.result_card.hide()
        self.error_label.hide()
        self.name_edit.setEnabled(True)
        if self.ok_button is not None and not self._running:
            self.ok_button.setText("识别")
            self.ok_button.setEnabled(True)

    def _update_type_hint(self, text: str) -> None:
        value = (text or "").strip()
        if not value:
            self.type_hint.setText("等待输入分享内容、链接或标识…")
            self._set_hint_role("Muted")
            return
        lowered = value.lower()
        if "v.douyin.com" in lowered or "v.iesdouyin.com" in lowered:
            self.type_hint.setText("检测到抖音分享短链：点击「识别」自动展开并判断目标类型。")
            self._set_hint_role("SuccessLabel")
        elif "live.douyin.com" in lowered:
            self.type_hint.setText("已识别：抖音直播间网页链接。")
            self._set_hint_role("SuccessLabel")
        elif "douyin.com/user/" in lowered:
            self.type_hint.setText("已识别：抖音主播主页链接。")
            self._set_hint_role("SuccessLabel")
        elif "/follow/live/" in lowered or "/live/" in lowered:
            self.type_hint.setText("已识别：抖音直播间网页链接。")
            self._set_hint_role("SuccessLabel")
        elif lowered.startswith("uid:") or lowered.startswith("uid："):
            self.type_hint.setText("已识别：主播 UID（将联网反查主播身份）。")
            self._set_hint_role("SuccessLabel")
        elif lowered.startswith("sec_uid:") or lowered.startswith("sec_uid："):
            self.type_hint.setText("已识别：主播 sec_uid。")
            self._set_hint_role("SuccessLabel")
        elif value.isdigit():
            self.type_hint.setText("已识别：纯数字标识（将联网确认是直播间还是 UID）。")
            self._set_hint_role("SuccessLabel")
        elif is_user_profile_input(value):
            self.type_hint.setText("已识别：主播主页链接。")
            self._set_hint_role("SuccessLabel")
        else:
            self.type_hint.setText("将按抖音号 / 分享文本识别，点击「识别」继续。")
            self._set_hint_role("Muted")

    def _set_hint_role(self, object_name: str) -> None:
        self.type_hint.setObjectName(object_name)
        self.type_hint.style().unpolish(self.type_hint)
        self.type_hint.style().polish(self.type_hint)

    # -- 识别流程 ---------------------------------------------------------
    def _on_primary(self) -> None:
        if self._running:
            return
        text = self.web_rid_edit.text().strip()
        # 已识别且输入未变化：直接确认添加。
        if self._result is not None and self._result_input == text:
            candidate = self.selected_candidate
            if candidate is not None and candidate.is_addable:
                if self._duplicate_message(candidate):
                    return
                self.accept()
            return
        if not text:
            self._show_error("请先粘贴分享内容、链接或输入标识")
            return
        try:
            validate_display_name(self.name_edit.text())
        except ValueError as e:
            self._show_error(str(e))
            return
        if self._resolver is None:
            # 无解析器时保留本地校验行为（兼容旧调用）。
            try:
                if not is_user_profile_input(text):
                    validate_web_rid(text)
            except ValueError as e:
                self._show_error(str(e))
                return
            duplicate = self._duplicate_message_for_identity(text)
            if duplicate:
                self._show_error(duplicate)
                return
            self.accept()
            return
        self._auto_resolve_timer.stop()
        self._start_resolve(text)

    def _start_resolve(self, text: str) -> None:
        from PySide6.QtCore import QTimer
        import threading

        self.error_label.hide()
        self.result_card.hide()
        self._candidates = []
        self._result = None
        self._result_input = ""
        self._running = True
        self._cancel_requested = False
        self._poll_box = {}
        if self.ok_button is not None:
            self.ok_button.setEnabled(False)
            self.ok_button.setText("识别中…")
        if self.cancel_button is not None:
            self.cancel_button.setText("取消识别")
        self.type_hint.setText("正在识别，请稍候…")
        self._set_hint_role("Muted")
        box = self._poll_box

        def work() -> None:
            try:
                box["value"] = self._resolver(text)
            except Exception as exc:  # noqa: BLE001 - 后台异常回到界面提示
                logger.exception("统一入口识别失败")
                box["error"] = str(exc)

        timer = QTimer(self)
        timer.setInterval(100)

        def poll() -> None:
            if thread is not None and thread.is_alive():
                return
            timer.stop()
            self._timer = None
            self._thread = None
            if self._cancel_requested:
                self._restore_buttons("识别")
                self.type_hint.setText("已取消识别")
                self._set_hint_role("Muted")
                self._running = False
                return
            self._running = False
            self._restore_buttons("识别")
            error = box.get("error", "")
            if error:
                self._show_error(f"识别失败：{error}")
                return
            result = box.get("value")
            if result is None:
                self._show_error("识别失败：未返回结果")
                return
            self._display_result(result, text)

        thread = threading.Thread(
            target=work, name="dlr-entry-resolve", daemon=True
        )
        self._thread = thread
        self._timer = timer
        timer.timeout.connect(poll)
        thread.start()
        timer.start()

    def _on_cancel(self) -> None:
        if self._running:
            self._cancel_requested = True
            if self._timer is not None:
                self._timer.stop()
                self._timer = None
            self._running = False
            self._restore_buttons("识别")
            self.type_hint.setText("已取消识别")
            self._set_hint_role("Muted")
            return
        self.reject()

    def _restore_buttons(self, text: str) -> None:
        if self.ok_button is not None:
            self.ok_button.setEnabled(True)
            self.ok_button.setText(text)
        if self.cancel_button is not None:
            self.cancel_button.setText("取消")

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()
        if not self._running:
            self.type_hint.setText("识别失败，请查看下方具体原因")
            self._set_hint_role("WarningLabel")
        if self.ok_button is not None and not self._running:
            self.ok_button.setText("重新识别")
            self.ok_button.setEnabled(True)

    def _display_result(self, result, text: str) -> None:
        from ..douyin.entry_resolver import STATUS_ERROR, STATUS_LIMITED, kind_label

        self._result = result
        self._result_input = text
        self._candidates = list(result.candidates)
        self.type_hint.setText(f"识别完成：{result.status_label}")
        self._set_hint_role(
            "WarningLabel"
            if result.status in (STATUS_ERROR, STATUS_LIMITED)
            else "SuccessLabel"
        )
        if result.status == STATUS_ERROR:
            details = "；".join(result.errors) or "未能识别该输入"
            self._show_error(details + (f"\n建议：{result.suggestion}" if result.suggestion else ""))
            return
        if not self._candidates:
            details = "；".join(result.errors) or "未解析出可添加的目标"
            self.result_card.show()
            self.result_title.setText(f"{kind_label(result.kind)} · {result.status_label}")
            self.result_detail.setText(details)
            self.result_hint.setText(result.suggestion)
            if self.ok_button is not None:
                self.ok_button.setText("重新识别")
            return

        self.result_card.show()
        self.candidate_combo.blockSignals(True)
        self.candidate_combo.clear()
        for candidate in self._candidates:
            self.candidate_combo.addItem(candidate.label())
        self.candidate_combo.setCurrentIndex(0)
        self.candidate_combo.blockSignals(False)
        self.candidate_combo.setVisible(len(self._candidates) > 1)
        self._render_candidate()

        candidate = self.selected_candidate
        if candidate is not None and candidate.is_addable:
            if self.ok_button is not None:
                self.ok_button.setText("添加并监控")
                self.ok_button.setEnabled(True)
            self.name_edit.setEnabled(True)
            if self.name_edit.text().strip() == "" and candidate.nickname:
                self.name_edit.setText(candidate.nickname)
        else:
            if self.ok_button is not None:
                self.ok_button.setText("无法添加")
                self.ok_button.setEnabled(False)
            self.name_edit.setEnabled(False)
            from ..douyin.entry_resolver import EntryKind

            if (
                candidate is not None
                and candidate.kind is EntryKind.ROOM_ID
                and not candidate.verified
            ):
                self.result_hint.setText(
                    "纯数字房间号未能通过真实接口确认，不会直接添加，避免把任意数字"
                    "误判为有效直播间；请改用直播间链接或确认房间号后重试。"
                )
        if result.status == STATUS_LIMITED and self._candidates:
            self.result_hint.setText(
                "已识别主播身份，但缺少可监控的抖音号；不会伪造房间号。"
                + (result.suggestion or "")
            )
        elif candidate is not None and candidate.is_monitorable:
            self.result_hint.setText(
                "推荐操作：添加并监控。未开播时会持续监控，开播后按现有自动录制配置处理；"
                "添加后可在主播列表中随时停止或删除。"
            )
        self._apply_duplicate_guard()

    def _on_candidate_changed(self, _index: int) -> None:
        self._render_candidate()
        candidate = self.selected_candidate
        if candidate is not None and candidate.is_addable:
            if self.ok_button is not None:
                self.ok_button.setEnabled(True)
                self.ok_button.setText("添加并监控")
            self.name_edit.setEnabled(True)
            self.result_hint.setText(
                "推荐操作：添加并监控。未开播时会持续监控，开播后按现有自动录制配置处理。"
            )
        else:
            if self.ok_button is not None:
                self.ok_button.setEnabled(False)
                self.ok_button.setText("无法添加")
            self.name_edit.setEnabled(False)
            from ..douyin.entry_resolver import EntryKind

            if (
                candidate is not None
                and candidate.kind is EntryKind.ROOM_ID
                and not candidate.verified
            ):
                self.result_hint.setText(
                    "纯数字房间号未能通过真实接口确认，不会直接添加；请改用直播间链接。"
                )
        self._apply_duplicate_guard()

    def _duplicate_message(self, candidate) -> str:
        """添加前检查是否已在监控列表；不改变解析器兼容性。"""
        if self._existing_checker is None or candidate is None:
            return ""
        try:
            return str(
                self._existing_checker(
                    getattr(candidate, "web_rid", ""),
                    getattr(candidate, "sec_uid", ""),
                )
                or ""
            )
        except Exception:  # noqa: BLE001 - 查重失败不阻断正常添加
            logger.debug("添加主播前置查重失败", exc_info=True)
            return ""

    def _duplicate_message_for_identity(self, text: str) -> str:
        if self._existing_checker is None:
            return ""
        raw = (text or "").strip()
        if not raw:
            return ""
        try:
            return str(self._existing_checker(raw, "") or "")
        except Exception:  # noqa: BLE001
            return ""

    def _apply_duplicate_guard(self) -> None:
        candidate = self.selected_candidate
        if candidate is None or not candidate.is_addable or self._result is None:
            return
        from ..douyin.entry_resolver import STATUS_ERROR, STATUS_LIMITED

        if self._result.status in (STATUS_ERROR, STATUS_LIMITED):
            return
        duplicate = self._duplicate_message(candidate)
        if duplicate:
            if self.ok_button is not None:
                self.ok_button.setEnabled(False)
                self.ok_button.setText("已在监控列表")
            self.result_hint.setText(
                f"{duplicate}。该主播已在监控列表中，不会重复添加；"
                "可在主播管理中查看、编辑或查看其监控策略。"
            )
            self.result_hint.setObjectName("WarningLabel")
            repolish(self.result_hint)
        else:
            if self.ok_button is not None and self.ok_button.text() == "已在监控列表":
                self.ok_button.setText("添加并监控")
                self.ok_button.setEnabled(True)
            self.result_hint.setObjectName("Muted")
            repolish(self.result_hint)

    def _render_candidate(self) -> None:
        from ..douyin.entry_resolver import kind_label

        candidate = self.selected_candidate
        if candidate is None:
            self.result_detail.setText("")
            return
        rows = [f"类型：{kind_label(candidate.kind)}"]
        rows.append(f"昵称：{candidate.nickname or '未取得'}")
        if candidate.unique_id:
            rows.append(f"抖音号：{candidate.unique_id}")
        if candidate.sec_uid:
            rows.append(f"sec_uid：{candidate.sec_uid}")
        if candidate.web_rid:
            rows.append(f"直播间 ID：{candidate.web_rid}")
        if candidate.room_id:
            rows.append(f"room_id：{candidate.room_id}")
        rows.append(f"直播状态：{candidate.live_state_text}")
        rows.append(
            "确认方式：{}".format(
                "已通过真实接口确认" if candidate.verified else "未在线确认（仍可添加监控）"
            )
        )
        if candidate.warnings:
            rows.append("提示：" + "；".join(candidate.warnings))
        self.result_title.setText(
            f"{kind_label(candidate.kind)} · {'已识别' if candidate.is_monitorable else '缺少可监控标识'}"
        )
        self.result_detail.setText("\n".join(rows))


class ResolveResultDialog(ThemedDialog):
    """展示主页解析结果，明确区分昵称、抖音号、sec_uid 与房间号。"""

    def __init__(self, profile, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("解析结果")
        self.setMinimumWidth(520)

        title = QLabel("确认添加主播")
        title.setObjectName("DialogTitle")
        lead = QLabel("以下资料来自公开信息；缺失字段会保留已取得的身份信息。")
        lead.setObjectName("DialogLead")
        lead.setWordWrap(True)

        rows = (
            ("昵称", profile.nickname or "未取得"),
            ("抖音号（unique_id）", profile.unique_id or "未取得"),
            ("短 ID（short_id）", profile.short_id or "未取得"),
            ("sec_uid", profile.sec_uid or "未取得"),
            ("直播间房间号（room_id）", profile.web_rid or "未取得"),
            ("直播状态", profile.live_state_text()),
            ("数据来源", profile.source or "直播间链接"),
        )
        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        for label, value in rows:
            key = QLabel(label)
            key.setObjectName("FieldLabel")
            val = QLabel(value)
            val.setObjectName("Secondary")
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(key, val)

        banner = None
        self._banner_icon: Optional[QLabel] = None
        if profile.missing_fields:
            banner = QFrame()
            banner.setObjectName("DialogBanner")
            banner.setProperty("tone", "warning")
            banner_layout = QHBoxLayout(banner)
            banner_layout.setContentsMargins(10, 8, 10, 8)
            icon = QLabel()
            self._banner_icon = icon
            banner_layout.addWidget(icon)
            text = QLabel(
                "未取得：" + "、".join(profile.missing_fields)
                + "。不会影响已取得资料的使用。"
            )
            text.setWordWrap(True)
            banner_layout.addWidget(text, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        localize_dialog_buttons(buttons)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("确认添加")
            ok_button.setProperty("variant", "primary")
        no_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if no_button is not None:
            no_button.setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(lead)
        layout.addSpacing(4)
        layout.addLayout(form)
        if banner is not None:
            layout.addWidget(banner)
        layout.addSpacing(6)
        layout.addWidget(buttons)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if self._banner_icon is not None:
            from .theme import DARK, LIGHT, app_is_dark

            tokens = DARK if app_is_dark() else LIGHT
            self._banner_icon.setPixmap(
                icons.pixmap("warning", tokens.warning, 15)
            )
        super().showEvent(event)


class RoomEditDialog(ThemedDialog):
    """房间信息编辑对话框，提交前做与后端一致的校验。"""

    def __init__(
        self,
        web_rid: str = "",
        display_name: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑直播间")
        self.setMinimumWidth(420)

        self.web_rid_edit = QLineEdit(web_rid)
        self.name_edit = QLineEdit(display_name)
        self.error_label = QLabel("")
        self.error_label.setObjectName("ErrorLabel")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        form = QFormLayout(self)
        form.setContentsMargins(20, 18, 20, 18)
        form.setSpacing(10)
        form.addRow("直播间/用户主页链接或 ID", self.web_rid_edit)
        form.addRow("显示名称", self.name_edit)
        form.addRow(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        localize_dialog_buttons(buttons)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> tuple[str, str]:
        return self.web_rid_edit.text(), self.name_edit.text()

    def _on_accept(self) -> None:
        web_rid, display_name = self.values()
        try:
            # 用户主页链接在提交后联网解析，这里只做本地结构判断。
            if not is_user_profile_input(web_rid):
                validate_web_rid(web_rid)
            validate_display_name(display_name)
        except ValueError as e:
            self.error_label.setText(str(e))
            self.error_label.show()
            return
        self.accept()


# ---------------------------------------------------------------------------
# 自动录制开关
# ---------------------------------------------------------------------------
class ToggleSwitch(QAbstractButton):
    """轻量自绘开关：比默认复选框更清晰地表达全局开关状态。"""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tokens: ThemeTokens = LIGHT
        self.toggled.connect(lambda _checked: self.update())

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def sizeHint(self) -> QSize:  # type: ignore[override]
        metrics = self.fontMetrics()
        return QSize(44 + 8 + metrics.horizontalAdvance(self.text()) + 2, 28)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self._tokens
        checked = self.isChecked()
        enabled = self.isEnabled()
        hovered = self.underMouse()

        track = QRectF(1.0, 4.0, 38.0, 20.0)
        if not enabled:
            track_color = QColor(tokens.surface_alt)
            knob_color = QColor(tokens.text_muted)
            text_color = QColor(tokens.text_muted)
        elif checked:
            track_color = QColor(tokens.accent_hover if hovered else tokens.accent)
            knob_color = QColor("#FFFFFF")
            text_color = QColor(tokens.text)
        else:
            track_color = QColor(
                tokens.text_muted if hovered else tokens.border_strong
            )
            knob_color = QColor(tokens.surface)
            text_color = QColor(tokens.text_secondary)

        if self.hasFocus():
            painter.setPen(QPen(QColor(tokens.accent), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track.adjusted(-2.0, -2.0, 2.0, 2.0), 12.0, 12.0)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, 10.0, 10.0)
        knob_x = 29.0 if checked else 11.0
        painter.setBrush(knob_color)
        painter.drawEllipse(QPointF(knob_x, 14.0), 8.0, 8.0)

        font = self.font()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(text_color)
        painter.drawText(
            QRectF(47.0, 0.0, self.width() - 47.0, self.height()),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self.text(),
        )


# ---------------------------------------------------------------------------
# 设置面板
# ---------------------------------------------------------------------------
class SettingsPanel(QWidget):
    """设置项集合；供设置页与兼容对话框共用。"""

    def __init__(
        self,
        service: SettingsService,
        current: AppSettings,
        *,
        theme_manager: Optional[ThemeManager] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._theme_manager = theme_manager
        self.result_settings: Optional[AppSettings] = None
        self.theme_buttons: dict[str, QPushButton] = {}
        self.theme_note: Optional[QLabel] = None
        self.section_cards: dict[str, QFrame] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)

        if theme_manager is not None:
            appearance = self._build_appearance_card()
            self.section_cards["appearance"] = appearance
            outer.addWidget(appearance)
        self._outer = outer
        self.section_cards["recording"] = self._build_recording_card(current)
        outer.addWidget(self.section_cards["recording"])
        self.section_cards["storage"] = self._build_storage_card(current)
        outer.addWidget(self.section_cards["storage"])
        self.section_cards["archive"] = self._build_archive_card(current)
        outer.addWidget(self.section_cards["archive"])
        self.section_cards["account"] = self._build_account_card(current)
        outer.addWidget(self.section_cards["account"])
        self.section_cards["environment"] = self._build_environment_card()
        outer.addWidget(self.section_cards["environment"])

        self.error_label = QLabel("")
        self.error_label.setObjectName("ErrorLabel")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        outer.addWidget(self.error_label)
        outer.addStretch(1)

        self.btn_browse_ffmpeg.clicked.connect(self._on_browse_ffmpeg)
        self.btn_detect_ffmpeg.clicked.connect(self._on_detect_ffmpeg)
        self.btn_browse_output.clicked.connect(self._on_browse_output)
        self.btn_browse_archive.clicked.connect(self._on_browse_archive)
        self.btn_import_cookie.clicked.connect(self._on_import_cookie)
        self.btn_clear_cookie.clicked.connect(self._on_clear_cookie)
        self.chk_show_cookie.toggled.connect(self._on_toggle_cookie_visible)

    def take_sections(self) -> dict[str, QFrame]:
        """设置页需要分栏导航时，将各卡片移交页面重新布局。"""
        sections = dict(self.section_cards)
        for card in sections.values():
            self._outer.removeWidget(card)
            card.setParent(None)
        return sections

    # ---------- 卡片构建 ----------
    def _card(self, title: str, description: str = "") -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title_label = QLabel(title)
        title_label.setObjectName("SectionTitle")
        layout.addWidget(title_label)
        if description:
            desc = QLabel(description)
            desc.setObjectName("Secondary")
            desc.setWordWrap(True)
            layout.addWidget(desc)
        return card, layout

    def _build_appearance_card(self) -> QFrame:
        card, layout = self._card(
            "外观", "主题会立即生效，并记住下次启动的选择。"
        )
        row = QHBoxLayout()
        row.setSpacing(8)
        group = QButtonGroup(self)
        group.setExclusive(True)
        assert self._theme_manager is not None
        for mode in ("system", "light", "dark"):
            button = QPushButton(MODE_LABELS[mode])
            button.setCheckable(True)
            button.setProperty("segment", True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            if self._theme_manager.mode == mode:
                button.setChecked(True)
            button.clicked.connect(
                lambda _checked=False, value=mode: self._on_theme_selected(value)
            )
            group.addButton(button)
            self.theme_buttons[mode] = button
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)

        self.theme_note = QLabel("")
        self.theme_note.setObjectName("Muted")
        self.theme_note.setWordWrap(True)
        layout.addWidget(self.theme_note)
        self._refresh_theme_note()
        return card

    @staticmethod
    def _sub_title(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("SubSectionTitle", True)
        return label

    def _build_recording_card(self, current: AppSettings) -> QFrame:
        card, layout = self._card(
            "录制与监控",
            "统一管理 FFmpeg、录制质量、监控间隔与录制后处理；修改对之后启动的任务生效。",
        )
        form = QFormLayout()
        form.setSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.ffmpeg_edit = QLineEdit(current.ffmpeg_path)
        self.ffmpeg_edit.setCursorPosition(0)
        self.btn_browse_ffmpeg = QPushButton("浏览...")
        self.btn_detect_ffmpeg = QPushButton("检测")
        ffmpeg_row = QHBoxLayout()
        ffmpeg_row.setSpacing(8)
        ffmpeg_row.addWidget(self.ffmpeg_edit, 1)
        ffmpeg_row.addWidget(self.btn_browse_ffmpeg)
        ffmpeg_row.addWidget(self.btn_detect_ffmpeg)
        self.ffmpeg_status = QLabel("未检测")
        self.ffmpeg_status.setObjectName("Muted")
        self.ffmpeg_status.setWordWrap(True)

        self.quality_combo = QComboBox()
        for code, label in QUALITY_OPTIONS:
            self.quality_combo.addItem(label, code)
        index = self.quality_combo.findData(current.quality)
        self.quality_combo.setCurrentIndex(index if index >= 0 else 0)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(
            int(MIN_MONITOR_INTERVAL_S), int(MAX_MONITOR_INTERVAL_S)
        )
        self.interval_spin.setSuffix(" 秒")
        self.interval_spin.lineEdit().setTextMargins(8, 0, 8, 0)
        self.interval_spin.setValue(int(round(current.monitor_interval_s)))

        self.chk_auto_monitor_default = QCheckBox(
            "新添加主播默认自动监控（独立于自动录制）"
        )
        self.chk_auto_monitor_default.setChecked(current.auto_monitor_default)

        self.chk_postprocess_enabled = QCheckBox(
            "录制完成后自动无损封装（保留原始文件）"
        )
        self.chk_postprocess_enabled.setChecked(current.postprocess_enabled)

        self.chk_keep_source = QCheckBox(
            "始终保留原始录制文件（禁止归档或后处理自动删除）"
        )
        self.chk_keep_source.setChecked(current.keep_source)

        form.addRow(self._sub_title("FFmpeg 与录制质量"))
        form.addRow("FFmpeg 可执行文件", ffmpeg_row)
        form.addRow("", self.ffmpeg_status)
        form.addRow("录制清晰度", self.quality_combo)
        form.addRow(self._sub_title("监控行为"))
        form.addRow("监控间隔", self.interval_spin)
        form.addRow("默认监控", self.chk_auto_monitor_default)
        form.addRow(self._sub_title("录制后处理与文件安全"))
        form.addRow("自动封装", self.chk_postprocess_enabled)
        form.addRow("原始文件", self.chk_keep_source)
        layout.addLayout(form)

        postprocess_hint = QLabel(
            "使用 FFmpeg 流复制转封装为 MP4/MKV，不重新编码；"
            "封装失败不会改变录制完成状态。全局默认仅作用于新添加的主播，"
            "单个主播的监控/自动录制策略可在主播管理中单独调整并优先生效。"
        )
        postprocess_hint.setObjectName("Muted")
        postprocess_hint.setWordWrap(True)
        layout.addWidget(postprocess_hint)
        return card

    def _build_storage_card(self, current: AppSettings) -> QFrame:
        card, layout = self._card(
            "存储位置与磁盘保护",
            "录制目录与磁盘保护阈值；程序不会因磁盘空间不足而静默丢弃原始文件。",
        )
        form = QFormLayout()
        form.setSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.output_edit = QLineEdit(str(current.recordings_dir))
        self.btn_browse_output = QPushButton("浏览...")
        output_row = QHBoxLayout()
        output_row.setSpacing(8)
        output_row.addWidget(self.output_edit, 1)
        output_row.addWidget(self.btn_browse_output)

        self.min_free_spin = QSpinBox()
        self.min_free_spin.setRange(0, MAX_MIN_FREE_MB)
        self.min_free_spin.setSingleStep(128)
        self.min_free_spin.setSuffix(" MB")
        self.min_free_spin.lineEdit().setTextMargins(8, 0, 8, 0)
        self.min_free_spin.setValue(int(current.min_free_mb))

        form.addRow("录制目录", output_row)
        form.addRow("磁盘最低剩余空间", self.min_free_spin)
        layout.addLayout(form)

        hint = QLabel("最低剩余空间为 0 表示不检查。")
        hint.setObjectName("Muted")
        layout.addWidget(hint)
        return card

    def _build_archive_card(self, current: AppSettings) -> QFrame:
        card, layout = self._card(
            "归档",
            "录制结束后可自动整理到归档目录；默认保留源文件，校验通过才写入目标。",
        )
        form = QFormLayout()
        form.setSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.chk_archive_enabled = QCheckBox("录制结束后自动归档")
        self.chk_archive_enabled.setChecked(current.archive_enabled)

        self.archive_root_edit = QLineEdit(str(current.archive_root_dir))
        self.btn_browse_archive = QPushButton("浏览...")
        archive_row = QHBoxLayout()
        archive_row.setSpacing(8)
        archive_row.addWidget(self.archive_root_edit, 1)
        archive_row.addWidget(self.btn_browse_archive)

        self.archive_folder_edit = QLineEdit(current.archive_folder_template)
        self.archive_name_edit = QLineEdit(current.archive_name_template)
        self.archive_folder_edit.setPlaceholderText("{anchor}/{date}")
        self.archive_name_edit.setPlaceholderText(
            "{date}_{time}_{anchor}_{web_rid}"
        )

        self.chk_archive_delete_source = QCheckBox(
            "归档校验通过后删除源文件（不可恢复，默认关闭）"
        )
        self.chk_archive_delete_source.setChecked(current.archive_delete_source)

        form.addRow("自动归档", self.chk_archive_enabled)
        form.addRow("归档目录", archive_row)
        form.addRow("目录模板", self.archive_folder_edit)
        form.addRow("文件名模板", self.archive_name_edit)
        form.addRow("", self.chk_archive_delete_source)
        layout.addLayout(form)

        hint = QLabel(
            "可用占位符：{anchor} 主播、{web_rid} 房间号、{date} 日期、"
            "{time} 时间、{session_id} 会话、{recording_id} 录制编号。"
            "录制中的文件不会被移动。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return card

    def _build_account_card(self, current: AppSettings) -> QFrame:
        del current
        card, layout = self._card(
            "账户", "Cookie 使用 Windows DPAPI 加密保存，仅本机当前用户可解密。"
        )
        form = QFormLayout()
        form.setSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.cookie_edit = QLineEdit()
        self.cookie_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.cookie_edit.setPlaceholderText("留空表示不修改；已保存的 Cookie 不会回显")
        self.btn_import_cookie = QPushButton("导入文件...")
        self.btn_clear_cookie = QPushButton("清除")
        self.btn_clear_cookie.setProperty("variant", "danger")
        self.chk_show_cookie = QCheckBox("显示")
        cookie_row = QHBoxLayout()
        cookie_row.setSpacing(8)
        cookie_row.addWidget(self.cookie_edit, 1)
        cookie_row.addWidget(self.btn_import_cookie)
        cookie_row.addWidget(self.chk_show_cookie)
        cookie_row.addWidget(self.btn_clear_cookie)
        self.cookie_status = QLabel(self._service.cookie_status())
        self.cookie_status.setWordWrap(True)
        self.cookie_status.setObjectName("Secondary")

        form.addRow("抖音 Cookie", cookie_row)
        form.addRow("", self.cookie_status)
        layout.addLayout(form)

        hint = QLabel(
            "未配置时按匿名访问；若 Cookie 损坏或无法解密，状态会显示错误，"
            "不会静默按匿名继续。Cookie 不会写入数据库、日志或发布包。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return card

    def _build_environment_card(self) -> QFrame:
        from .. import __version__

        card, layout = self._card(
            "运行环境与版本信息",
            "程序版本、数据目录与网络代理；环境项来自启动配置，修改后需重启程序才会生效。",
        )
        form = QFormLayout()
        form.setSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.version_label = QLabel(f"v{__version__} · Windows 桌面版")
        self.version_label.setObjectName("Secondary")
        self.data_dir_label = QLabel(self._service.data_dir_description())
        self.data_dir_label.setWordWrap(True)
        self.data_dir_label.setObjectName("Secondary")
        self.proxy_status_label = QLabel(self._service.proxy_status())
        self.proxy_status_label.setWordWrap(True)
        self.proxy_status_label.setObjectName("Secondary")

        form.addRow("程序版本", self.version_label)
        form.addRow("数据目录", self.data_dir_label)
        form.addRow("网络代理", self.proxy_status_label)
        layout.addLayout(form)

        hint = QLabel(
            "诊断信息：可在「诊断与数据安全」导出诊断报告，或在「运行日志」查看错误与警告。"
            "代理仅支持环境变量 HTTP_PROXY / HTTPS_PROXY / NO_PROXY；"
            "源码运行如需固定数据目录，请设置 DLR_DATA_DIR。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return card

    # ---------- 外观 ----------
    def _on_theme_selected(self, mode: str) -> None:
        if self._theme_manager is None:
            return
        try:
            self._theme_manager.set_mode(mode)
        except ValueError as e:
            self._show_error(str(e))
            return
        self._refresh_theme_note()

    def _refresh_theme_note(self) -> None:
        if self._theme_manager is None or self.theme_note is None:
            return
        if self._theme_manager.mode == MODE_SYSTEM:
            actual = "深色" if self._theme_manager.is_dark else "浅色"
            self.theme_note.setText(
                f"当前跟随 Windows 系统，实际使用{actual}主题；系统切换时自动更新。"
            )
        else:
            self.theme_note.setText("已使用手动主题，不随 Windows 系统切换。")
        for mode, button in self.theme_buttons.items():
            button.setChecked(mode == self._theme_manager.mode)

    def sync_theme(self) -> None:
        self._refresh_theme_note()

    # ---------- Cookie ----------
    def _refresh_cookie_status(self) -> None:
        self.cookie_status.setText(self._service.cookie_status())

    def _on_toggle_cookie_visible(self, visible: bool) -> None:
        self.cookie_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )

    def _on_import_cookie(self) -> None:
        path = choose_existing_file(
            self,
            "选择 Cookie 文本文件",
            "",
            ["文本文件 (*.txt *.json)", "所有文件 (*)"],
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            self._show_error(f"读取 Cookie 文件失败: {e}")
            return
        self.cookie_edit.setText(text.strip()[:8192])

    def _on_clear_cookie(self) -> None:
        try:
            self._service.clear_cookie()
        except OSError as e:
            self._show_error(f"清除 Cookie 失败: {e}")
            return
        self.cookie_edit.clear()
        self._refresh_cookie_status()

    def _save_cookie_if_needed(self) -> bool:
        text = self.cookie_edit.text().strip()
        if not text:
            return True
        try:
            self._service.save_cookie(text)
        except (ValueError, OSError, RuntimeError) as e:
            self._show_error(f"Cookie 保存失败: {e}")
            return False
        self.cookie_edit.clear()
        self._refresh_cookie_status()
        return True

    # ---------- 路径 ----------
    def _on_browse_ffmpeg(self) -> None:
        path = choose_existing_file(
            self,
            "选择 FFmpeg 可执行文件",
            self.ffmpeg_edit.text(),
            ["可执行文件 (*.exe)", "所有文件 (*)"],
        )
        if path:
            self.ffmpeg_edit.setText(path)
            self.ffmpeg_status.setText("未检测")
            self._set_status_role(self.ffmpeg_status, "")

    def _on_detect_ffmpeg(self) -> None:
        ok, message = probe_ffmpeg(self.ffmpeg_edit.text())
        self.ffmpeg_status.setText(("可用：" if ok else "不可用：") + message)
        self._set_status_role(
            self.ffmpeg_status, "SuccessLabel" if ok else "ErrorLabel"
        )

    def _on_browse_output(self) -> None:
        path = choose_directory(
            self, "选择录制目录", self.output_edit.text()
        )
        if path:
            self.output_edit.setText(path)

    def _on_browse_archive(self) -> None:
        path = choose_directory(
            self, "选择归档目录", self.archive_root_edit.text()
        )
        if path:
            self.archive_root_edit.setText(path)

    @staticmethod
    def _set_status_role(label: QLabel, object_name: str) -> None:
        label.setObjectName(object_name)
        label.style().unpolish(label)
        label.style().polish(label)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    # ---------- 保存 ----------
    def save(self) -> Optional[AppSettings]:
        self.error_label.hide()
        if not self._save_cookie_if_needed():
            return None
        candidate = AppSettings(
            ffmpeg_path=self.ffmpeg_edit.text(),
            recordings_dir=Path(self.output_edit.text()),
            monitor_interval_s=float(self.interval_spin.value()),
            min_free_mb=self.min_free_spin.value(),
            quality=self.quality_combo.currentData(),
            archive_enabled=self.chk_archive_enabled.isChecked(),
            archive_root_dir=Path(self.archive_root_edit.text()),
            archive_folder_template=self.archive_folder_edit.text(),
            archive_name_template=self.archive_name_edit.text(),
            archive_delete_source=self.chk_archive_delete_source.isChecked(),
            postprocess_enabled=self.chk_postprocess_enabled.isChecked(),
            auto_monitor_default=self.chk_auto_monitor_default.isChecked(),
            keep_source=self.chk_keep_source.isChecked(),
        )
        try:
            saved = self._service.save(candidate)
        except (ValueError, OSError) as e:
            self._show_error(str(e))
            return None
        self.result_settings = saved
        return saved


class SettingsDialog(ThemedDialog):
    """兼容旧入口的设置对话框；设置页复用同一个 :class:`SettingsPanel`。"""

    def __init__(
        self,
        service: SettingsService,
        current: AppSettings,
        parent=None,
        *,
        theme_manager: Optional[ThemeManager] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("软件设置")
        self.resize(700, 780)
        self.setMinimumSize(600, 520)
        self.result_settings: Optional[AppSettings] = None

        self.panel = SettingsPanel(
            service, current, theme_manager=theme_manager, parent=self
        )
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.panel)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        localize_dialog_buttons(buttons)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(scroll)
        layout.addWidget(buttons)

        self.error_label = self.panel.error_label

    # 测试与旧代码依赖的控件别名
    @property
    def ffmpeg_edit(self) -> QLineEdit:
        return self.panel.ffmpeg_edit

    @property
    def ffmpeg_status(self) -> QLabel:
        return self.panel.ffmpeg_status

    @property
    def output_edit(self) -> QLineEdit:
        return self.panel.output_edit

    @property
    def interval_spin(self) -> QSpinBox:
        return self.panel.interval_spin

    @property
    def min_free_spin(self) -> QSpinBox:
        return self.panel.min_free_spin

    @property
    def quality_combo(self) -> QComboBox:
        return self.panel.quality_combo

    @property
    def cookie_edit(self) -> QLineEdit:
        return self.panel.cookie_edit

    @property
    def cookie_status(self) -> QLabel:
        return self.panel.cookie_status

    @property
    def chk_show_cookie(self) -> QCheckBox:
        return self.panel.chk_show_cookie

    def _on_clear_cookie(self) -> None:
        self.panel._on_clear_cookie()

    def _on_accept(self) -> None:
        saved = self.panel.save()
        if saved is None:
            return
        self.result_settings = saved
        self.accept()


# ---------------------------------------------------------------------------
# 空状态
# ---------------------------------------------------------------------------
def sync_wrapped_label_height(
    label: QLabel, max_width: int, horizontal_margins: int
) -> None:
    """为自动换行说明文字预留真实换行高度。

    高 DPI 下中文字体会在固定宽度内折成多行；若 QLabel 以 ``AlignHCenter``
    直接加入 QVBoxLayout，布局只按单行 sizeHint 分配高度，第二行会被下方按钮
    遮挡。这里按当前字体度量计算包含换行的真实高度，并把宽度限制在
    ``max_width`` 内，保证说明文字始终完整可见。
    """
    parent_width = label.parentWidget().width() if label.parentWidget() is not None else 0
    available = parent_width - horizontal_margins if parent_width > 0 else max_width
    target = max(160, min(max_width, available))
    if (
        label.minimumWidth() != target
        or label.maximumWidth() != target
    ):
        label.setFixedWidth(target)
    metrics = label.fontMetrics()
    needed = metrics.boundingRect(
        QRect(0, 0, target, 0), Qt.TextFlag.TextWordWrap, label.text()
    ).height()
    height = max(needed, metrics.lineSpacing()) + 4
    if label.minimumHeight() != height:
        label.setMinimumHeight(height)


class EmptyState(QWidget):
    """列表为空时的引导视图。"""

    action_requested = Signal()

    def __init__(
        self,
        title: str,
        text: str,
        *,
        action_text: str = "",
        action_icon: str = "add",
        icon_name: str = "empty-room",
        compact: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._action_text = action_text
        self._action_icon = action_icon
        self._compact = compact
        self._tokens: ThemeTokens = LIGHT

        layout = QVBoxLayout(self)
        if compact:
            layout.setContentsMargins(18, 20, 18, 20)
        else:
            layout.setContentsMargins(32, 44, 32, 44)
        layout.setSpacing(6 if compact else 8)
        if not compact:
            layout.addStretch(1)

        self.icon_box = QFrame()
        self.icon_box.setObjectName("EmptyIcon")
        icon_size = 46 if compact else 64
        self.icon_box.setFixedSize(icon_size, icon_size)
        icon_layout = QHBoxLayout(self.icon_box)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_layout.addWidget(self.icon_label)
        layout.addWidget(self.icon_box, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(4 if compact else 6)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("EmptyTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.text_label = QLabel(text)
        self.text_label.setObjectName("EmptyText")
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label.setWordWrap(True)
        # 固定宽度 + 真实换行高度：避免高 DPI 下说明文字被按钮遮挡。
        # 不用“带对齐标志加入 QVBoxLayout”，该写法不按 heightForWidth 分配高度。
        self.text_label.setFixedWidth(460)
        self.text_label.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum
        )
        text_row = QHBoxLayout()
        text_row.setContentsMargins(0, 0, 0, 0)
        text_row.setSpacing(0)
        text_row.addStretch(1)
        text_row.addWidget(self.text_label)
        text_row.addStretch(1)
        layout.addLayout(text_row)

        self.action_button = QPushButton(action_text)
        self.action_button.setProperty("variant", "primary")
        self.action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_button.clicked.connect(self.action_requested.emit)
        self.action_button.setVisible(bool(action_text))
        self.action_button.setMinimumHeight(32 if compact else 36)
        layout.addSpacing(4 if compact else 6)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.action_button)
        button_row.addStretch(1)
        layout.addLayout(button_row)
        if not compact:
            layout.addStretch(1)

        self._sync_text_layout()
        self.set_theme_tokens(LIGHT)

    def set_text(self, title: str, text: str, action_text: str = "") -> None:
        """更新文案并重新计算换行高度（空状态由“无数据”切换为“无筛选结果”等场景）。"""
        self.title_label.setText(title)
        self.text_label.setText(text)
        if action_text:
            self._action_text = action_text
            self.action_button.setText(action_text)
            self.action_button.setVisible(True)
        self._sync_text_layout()

    def _sync_text_layout(self) -> None:
        sync_wrapped_label_height(
            self.text_label,
            max_width=460,
            horizontal_margins=36 if self._compact else 64,
        )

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

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        size = 22 if self._compact else 28
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, tokens.accent_fg, size))
        if self._action_text:
            self.action_button.setIcon(icons.icon(self._action_icon, "#FFFFFF", 16))
        self._sync_text_layout()
