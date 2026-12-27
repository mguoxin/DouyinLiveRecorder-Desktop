"""UI 2.0 v2 新增业务视图：直播监控、自动封装、关于。

这些页面只读取服务层/数据库已经提供的数据；直播封面只从 CoverService 的本地缓存
读取，绝不直接访问网络，也不使用模拟图片。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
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
from . import icons
from .components import (
    PILL_TONE_ROLE,
    PageHeader,
    SectionCard,
    StatusPillDelegate,
)
from .theme import LAYOUT, LIGHT, ThemeTokens
from .widgets import EmptyState, style_history_table


def _rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


class CoverView(QWidget):
    """16:9 直播封面：有真实缓存图时裁切填充，否则显示明确的占位说明。"""

    def __init__(self, placeholder: str = "封面暂不可用", parent=None) -> None:
        super().__init__(parent)
        self._pixmap = QPixmap()
        self._placeholder = placeholder
        self._tokens = LIGHT
        self.setMinimumWidth(180)
        self.setFixedHeight(148)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_cover(self, path: str, placeholder: Optional[str] = None) -> None:
        self._pixmap = QPixmap(path) if path else QPixmap()
        if placeholder is not None:
            self._placeholder = placeholder
        self.update()

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = _rounded_path(rect, 9)
        painter.setClipPath(path)
        painter.fillRect(rect, QColor(self._tokens.surface_alt))
        if not self._pixmap.isNull():
            target_w, target_h = int(rect.width()), int(rect.height())
            scaled = self._pixmap.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (scaled.width() - target_w) // 2
            y = (scaled.height() - target_h) // 2
            painter.drawPixmap(0, 0, scaled, x, y, target_w, target_h)
        else:
            painter.setPen(QColor(self._tokens.text_muted))
            font = painter.font()
            font.setPointSizeF(9.0)
            painter.setFont(font)
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._placeholder,
            )
        painter.setClipping(False)
        painter.setPen(QColor(self._tokens.border))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()


class AvatarView(QWidget):
    """圆形主播头像；无缓存或未开播时只显示首字占位。"""

    def __init__(self, size: int = 40, parent=None) -> None:
        super().__init__(parent)
        self._pixmap = QPixmap()
        self._text = ""
        self._tokens = LIGHT
        self.setFixedSize(size, size)

    def set_avatar(self, path: str, name: str = "") -> None:
        self._pixmap = QPixmap(path) if path else QPixmap()
        self._text = (name or "?").strip()[:1] or "?"
        self.update()

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addEllipse(rect)
        painter.setClipPath(path)
        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                self.width(),
                self.height(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (scaled.width() - self.width()) // 2
            y = (scaled.height() - self.height()) // 2
            painter.drawPixmap(0, 0, scaled, x, y, self.width(), self.height())
        else:
            painter.fillRect(rect, QColor(self._tokens.surface_alt))
            painter.setPen(QColor(self._tokens.text_secondary))
            font = painter.font()
            font.setPointSizeF(12.0)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)
        painter.setClipping(False)
        painter.setPen(QColor(self._tokens.border))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(rect)
        painter.end()


class _MonitorTile(QFrame):
    def __init__(self, room: dict, tokens: ThemeTokens, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("MonitorTile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(7)
        is_live = room.get("is_live", False)
        self.cover = CoverView(
            "封面暂不可用" if is_live else "未开播 · 不展示直播封面"
        )
        self.cover.set_cover(room.get("cover_path", "") if is_live else "")
        layout.addWidget(self.cover)

        row = QHBoxLayout()
        row.setSpacing(8)
        avatar = AvatarView(34)
        avatar.set_avatar(room.get("avatar_path", ""), room.get("display_name", ""))
        row.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(1)
        name = QLabel(room.get("display_name") or room.get("web_rid") or "未知主播")
        name.setObjectName("MonitorName")
        name.setToolTip(name.text())
        text.addWidget(name)
        if room.get("is_live"):
            title = (room.get("title") or "").strip() or "直播中"
            meta_text = f"直播中 · {title}" if title else "直播中"
        elif room.get("is_monitoring"):
            meta_text = "离线 · 正在监控"
        else:
            meta_text = "未开播 · 未监控"
        meta = QLabel(meta_text)
        meta.setObjectName("MonitorMeta")
        meta.setToolTip(meta_text)
        text.addWidget(meta)
        row.addLayout(text, 1)
        layout.addLayout(row)
        self.set_theme_tokens(tokens)

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self.cover.set_theme_tokens(tokens)
        for avatar in self.findChildren(AvatarView):
            avatar.set_theme_tokens(tokens)


class MonitorPage(QWidget):
    """直播监控：直播中展示真实直播封面；离线只展示头像与状态，不显示封面。"""

    open_rooms_requested = Signal()

    def __init__(self, cover_service=None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens = LIGHT
        self._cover_service = cover_service
        self._rooms: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            LAYOUT.PAGE_MARGIN_X,
            LAYOUT.PAGE_MARGIN_TOP,
            LAYOUT.PAGE_MARGIN_X,
            LAYOUT.PAGE_MARGIN_BOTTOM,
        )
        layout.setSpacing(12)
        self.btn_manage = QPushButton("管理主播")
        self.btn_manage.setProperty("variant", "secondary")
        self.btn_manage.clicked.connect(self.open_rooms_requested.emit)
        layout.addWidget(
            PageHeader(
                "直播监控",
                "直播中显示真实直播封面；未开播仅显示头像与状态，绝不以头像冒充封面。",
                [self.btn_manage],
            )
        )

        self.summary_label = QLabel("暂无监控中的主播")
        self.summary_label.setObjectName("Secondary")
        layout.addWidget(self.summary_label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setObjectName("PageScroll")
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.container = QWidget()
        self.container.setObjectName("PageScroll")
        self.grid = QGridLayout(self.container)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        for column in range(3):
            self.grid.setColumnStretch(column, 1)
        self.scroll.setWidget(self.container)
        layout.addWidget(self.scroll, 1)

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.btn_manage.setIcon(icons.icon("rooms", tokens.text_secondary, 15))
        self.set_rooms(self._rooms)

    def set_rooms(self, rooms: list[dict]) -> None:
        self._rooms = list(rooms or [])
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 立即脱离父级并隐藏，避免 deleteLater 生效前的旧卡片叠在新卡片上。
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        for stale_row in range(64):
            self.grid.setRowStretch(stale_row, 0)
        live = [r for r in self._rooms if r.get("is_live")]
        offline = [r for r in self._rooms if not r.get("is_live")]
        monitoring = sum(1 for r in self._rooms if r.get("is_monitoring"))
        self.summary_label.setText(
            f"{len(live)} 个正在直播 · {len(offline)} 个未开播 · {monitoring} 个监控中"
            if self._rooms
            else "暂无主播，前往「主播管理」添加后自动开始监控"
        )
        row = 0
        if live:
            row = self._add_group("正在直播", live, row)
        if offline:
            row = self._add_group("未开播 / 离线", offline, row)
        self.grid.setRowStretch(row + 1, 1)

    def _add_group(self, title: str, rooms: list[dict], row: int) -> int:
        header = QFrame()
        header.setObjectName("MonitorGroupHeader")
        h = QHBoxLayout(header)
        h.setContentsMargins(2, 6, 2, 2)
        label = QLabel(f"{title} · {len(rooms)}")
        label.setObjectName("MonitorGroupTitle")
        h.addWidget(label)
        h.addStretch(1)
        self.grid.addWidget(header, row, 0, 1, 3)
        row += 1
        for idx, room in enumerate(rooms):
            tile = _MonitorTile(room, self._tokens)
            self.grid.addWidget(tile, row + idx // 3, idx % 3)
        rows_used = (len(rooms) + 2) // 3
        return row + rows_used


class PostProcessPage(QWidget):
    """自动封装：展示后处理任务，支持查看详情与重新封装（复用既有服务）。"""

    refresh_requested = Signal()
    detail_requested = Signal(int)
    retry_requested = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens = LIGHT
        self._rows: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            LAYOUT.PAGE_MARGIN_X,
            LAYOUT.PAGE_MARGIN_TOP,
            LAYOUT.PAGE_MARGIN_X,
            LAYOUT.PAGE_MARGIN_BOTTOM,
        )
        layout.setSpacing(12)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "secondary")
        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        layout.addWidget(
            PageHeader(
                "自动封装",
                "查看录制完成后的自动封装进度、输出文件与失败原因；不改变原始录制文件。",
                [self.btn_refresh],
            )
        )
        self.summary_label = QLabel("暂无封装任务")
        self.summary_label.setObjectName("Secondary")
        layout.addWidget(self.summary_label)

        bar = QFrame()
        bar.setObjectName("ToolbarCard")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(12, 8, 12, 8)
        bar_layout.setSpacing(8)
        self.status_filter = QComboBox()
        self.status_filter.addItem("全部状态", "")
        self.status_filter.addItem("封装完成", "success")
        self.status_filter.addItem("封装失败", "danger")
        self.status_filter.addItem("正在封装", "accent")
        self.status_filter.setFixedWidth(120)
        self.status_filter.currentIndexChanged.connect(self._apply_filter)
        bar_layout.addWidget(self.status_filter)
        bar_layout.addStretch(1)
        self.btn_detail = QPushButton("查看详情")
        self.btn_detail.setProperty("variant", "secondary")
        self.btn_detail.setEnabled(False)
        self.btn_retry = QPushButton("重新封装")
        self.btn_retry.setProperty("variant", "primary")
        self.btn_retry.setEnabled(False)
        bar_layout.addWidget(self.btn_detail)
        bar_layout.addWidget(self.btn_retry)
        layout.addWidget(bar)

        headers = ("记录 / 主播", "封装状态", "容器", "输出文件", "说明")
        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        style_history_table(self.table)
        # 公共表格样式默认隐藏第 0 列（旧历史表格用于内部 ID），这里需要展示“记录 / 主播”。
        self.table.setColumnHidden(0, False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 200)
        self.table.setColumnWidth(1, 122)
        self.table.setColumnWidth(2, 68)
        self.table.verticalHeader().setDefaultSectionSize(LAYOUT.ROW_HEIGHT)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._delegate = StatusPillDelegate(parent=self.table)
        self.table.setItemDelegateForColumn(1, self._delegate)
        self.table.itemSelectionChanged.connect(self._sync_actions)
        self.table.itemDoubleClicked.connect(lambda _item: self._emit_detail())
        self.btn_detail.clicked.connect(self._emit_detail)
        self.btn_retry.clicked.connect(self._emit_retry)

        self.empty_state = EmptyState(
            "暂无自动封装任务",
            "录制完成且启用自动封装后，这里会显示封装进度与输出结果。",
            action_text="刷新列表",
            action_icon="refresh",
            icon_name="sparkles",
        )
        self.empty_state.action_requested.connect(self.refresh_requested.emit)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        layout.addWidget(self.stack, 1)

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = [row for row in (rows or []) if row.get("has_job", True)]
        self._apply_filter()

    def _apply_filter(self, *_args) -> None:
        tone = self.status_filter.currentData()
        rows = [r for r in self._rows if not tone or r.get("tone") == tone]
        completed = sum(1 for r in self._rows if r.get("tone") == "success")
        failed = sum(1 for r in self._rows if r.get("tone") == "danger")
        active = sum(1 for r in self._rows if r.get("tone") == "accent")
        self.summary_label.setText(
            f"共 {len(self._rows)} 个任务 · 完成 {completed} · 进行中 {active} · 失败 {failed}"
            if self._rows
            else "暂无封装任务"
        )
        self.table.setRowCount(len(rows))
        for row_idx, row in enumerate(rows):
            rid = row.get("recording_id")
            values = (
                str(row.get("title") or f"#{rid}"),
                str(row.get("status_text") or "—"),
                str(row.get("container") or "—"),
                str(row.get("output_path") or "—"),
                str(row.get("error") or "—"),
            )
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, rid)
                    item.setData(Qt.ItemDataRole.UserRole + 1, bool(row.get("can_retry")))
                if col == 1:
                    item.setData(PILL_TONE_ROLE, str(row.get("tone") or "neutral"))
                self.table.setItem(row_idx, col, item)
        self.stack.setCurrentWidget(self.table if rows else self.empty_state)
        self.empty_state.action_button.setText("刷新列表")
        self._sync_actions()

    def _selected_row(self) -> Optional[dict]:
        items = self.table.selectedItems()
        if not items:
            return None
        row = items[0].row()
        first = self.table.item(row, 0)
        if first is None:
            return None
        rid = first.data(Qt.ItemDataRole.UserRole)
        for record in self._rows:
            if record.get("recording_id") == rid:
                return record
        return None

    def _sync_actions(self) -> None:
        row = self._selected_row()
        self.btn_detail.setEnabled(row is not None)
        self.btn_retry.setEnabled(bool(row and row.get("can_retry")))

    def _emit_detail(self) -> None:
        row = self._selected_row()
        if row is not None and row.get("recording_id") is not None:
            self.detail_requested.emit(int(row["recording_id"]))

    def _emit_retry(self) -> None:
        row = self._selected_row()
        if row is not None and row.get("recording_id") is not None and row.get("can_retry"):
            self.retry_requested.emit(int(row["recording_id"]))

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.btn_refresh.setIcon(icons.icon("refresh", tokens.text_secondary, 15))
        self._delegate.set_theme_tokens(tokens)


class AboutPage(QWidget):
    """关于页：版本、运行环境与数据安全说明，全部来自真实运行配置。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens = LIGHT
        outer = QVBoxLayout(self)
        outer.setContentsMargins(
            LAYOUT.PAGE_MARGIN_X,
            LAYOUT.PAGE_MARGIN_TOP,
            LAYOUT.PAGE_MARGIN_X,
            LAYOUT.PAGE_MARGIN_BOTTOM,
        )
        outer.setSpacing(14)
        outer.addWidget(
            PageHeader(
                "关于",
                "抖音直播录制 Windows 桌面版：本地监控、录制、自动封装与数据管理。",
            )
        )

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("PageScroll")
        content = QWidget()
        content.setObjectName("PageScroll")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 6, 0)
        body.setSpacing(14)

        hero = QFrame()
        hero.setObjectName("AboutHero")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(28, 26, 28, 26)
        hero_layout.setSpacing(8)
        self.logo = QLabel()
        self.logo.setPixmap(icons.logo_pixmap(64))
        self.logo.setFixedSize(64, 64)
        hero_layout.addWidget(self.logo)
        title = QLabel("抖音直播录制")
        title.setObjectName("AboutTitle")
        hero_layout.addWidget(title)
        self.version_label = QLabel(f"v{__version__} · Windows 桌面版")
        self.version_label.setObjectName("AboutVersion")
        hero_layout.addWidget(self.version_label)
        lead = QLabel(
            "界面可以更简洁，但监控、录制、自动封装与数据可靠性不能退步。"
            "所有设置与录制记录保存在本机，本版本不会自动上传或删除历史数据。"
        )
        lead.setObjectName("AboutLead")
        lead.setWordWrap(True)
        hero_layout.addWidget(lead)
        body.addWidget(hero)

        env_card = SectionCard(title="运行环境")
        self._env_grid = QGridLayout()
        self._env_grid.setHorizontalSpacing(18)
        self._env_grid.setVerticalSpacing(10)
        self._env_values: dict[str, QLabel] = {}
        for row, (key, label) in enumerate(
            (
                ("version", "应用版本"),
                ("python", "Python"),
                ("qt", "Qt / PySide6"),
                ("schema", "数据库结构版本"),
                ("data_dir", "数据目录"),
                ("recordings_dir", "录制目录"),
                ("ffmpeg", "FFmpeg"),
            )
        ):
            name = QLabel(label)
            name.setObjectName("Muted")
            value = QLabel("—")
            value.setObjectName("BodyText")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._env_grid.addWidget(name, row, 0, Qt.AlignmentFlag.AlignTop)
            self._env_grid.addWidget(value, row, 1)
            self._env_values[key] = value
        self._env_grid.setColumnStretch(1, 1)
        env_card.add_layout(self._env_grid)
        body.addWidget(env_card)

        safety = SectionCard(title="数据与隐私")
        text = QLabel(
            "· 主播监控与录制仅在您主动添加并开启后运行，默认添加后自动监控的既有行为保持不变。\n"
            "· 直播封面只用于已开播房间的展示；未开播不展示封面，也不使用主播头像冒充。\n"
            "· 录制历史封面是录制开始时的本地快照；旧记录没有快照时统一显示占位。\n"
            "· 本版本不修改数据库结构；封面缓存位于数据目录 cache/covers 与 cache/avatars，可随时清理。"
        )
        text.setObjectName("Secondary")
        text.setWordWrap(True)
        safety.add_widget(text)
        body.addWidget(safety)
        body.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

    def set_info(self, info: dict) -> None:
        for key, label in self._env_values.items():
            value = info.get(key)
            if value:
                label.setText(str(value))
        version = info.get("version") or __version__
        self.version_label.setText(f"v{version} · Windows 桌面版")

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.logo.setPixmap(icons.logo_pixmap(64))