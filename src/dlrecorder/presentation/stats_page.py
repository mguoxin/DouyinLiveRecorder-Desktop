"""统计与资源监控页面（P1）。

所有数据在后台线程聚合（含目录大小扫描），主线程只负责渲染，避免媒体库
较大时界面卡顿。报告导出同样是后台任务。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..application.statistics_service import StatisticsService
from ..infrastructure.update_check import (
    UpdateCheckError,
    UpdateInfo,
    check_for_update,
    describe_update,
)
from . import icons
from .components import (
    PageHeader,
    SectionCard,
    Spinner,
    StatCard,
)
from .library_page import human_size
from .theme import LAYOUT, LIGHT, ThemeTokens
from .widgets import EmptyState, show_info, show_warning

logger = logging.getLogger(__name__)

_DAILY_COLUMNS = ("日期", "录制数", "成功", "失败", "容量", "时长")
_ANCHOR_COLUMNS = ("主播", "房间号", "录制数", "成功", "容量", "最近录制")
_FAILURE_COLUMNS = ("原因", "次数")


def _duration_text(seconds: float) -> str:
    total = max(0, int(float(seconds or 0)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分 {secs} 秒"


def _short_date(value: str) -> str:
    """'2026-01-05' -> '01-05'，用于图表横轴。"""
    text = str(value or "")
    if len(text) >= 10:
        return text[5:10]
    return text


class _TrendChart(QWidget):
    """每日录制趋势：按真实 daily 数据绘制堆叠柱状图（成功 + 失败）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._tokens: ThemeTokens = LIGHT
        self.setMouseTracking(True)
        self.setMinimumHeight(190)
        self._bar_polygons: list[tuple[QRectF, dict]] = []

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = list(rows or [])
        self._bar_polygons = []
        self.update()

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self._tokens
        rect = self.rect()
        left, right, top, bottom = 46.0, 16.0, 18.0, 30.0
        plot = QRectF(
            left,
            top,
            max(10.0, rect.width() - left - right),
            max(10.0, rect.height() - top - bottom),
        )
        if not self._rows:
            return
        max_total = max(int(row.get("total") or 0) for row in self._rows)
        if max_total <= 0:
            max_total = 1
        # 取整到 4 的倍数，便于阅读刻度。
        step = max(1, (max_total + 3) // 4)
        y_max = step * 4

        grid_pen = QPen(QColor(tokens.border), 1)
        painter.setFont(self._label_font(10))
        for tick in range(5):
            value = step * tick
            y = plot.bottom() - (value / y_max) * plot.height()
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(tokens.text_muted))
            painter.drawText(
                QRectF(0, y - 9, left - 8, 18),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                str(value),
            )

        count = len(self._rows)
        slot = plot.width() / max(1, count)
        bar_width = max(3.0, min(18.0, slot * 0.56))
        self._bar_polygons = []
        for index, row in enumerate(self._rows):
            total = int(row.get("total") or 0)
            completed = int(row.get("completed") or 0)
            failed = int(row.get("failed") or 0)
            failed = min(failed, total)
            completed = min(completed, max(0, total - failed))
            other = max(0, total - completed - failed)
            x = plot.left() + slot * index + (slot - bar_width) / 2
            cursor_y = plot.bottom()
            for value, color in (
                (completed, tokens.success),
                (failed, tokens.danger),
                (other, tokens.text_muted),
            ):
                if value <= 0:
                    continue
                height = (value / y_max) * plot.height()
                bar_rect = QRectF(x, cursor_y - height, bar_width, height)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(color))
                painter.drawRoundedRect(bar_rect, 2.5, 2.5)
                cursor_y -= height
            bar_top = cursor_y
            hit = QRectF(x, bar_top, bar_width, max(2.0, plot.bottom() - bar_top))
            self._bar_polygons.append((hit, row))

            # 横轴标签：首尾与等距抽样，避免拥挤。
            label_step = max(1, (count + 5) // 6)
            if index == 0 or index == count - 1 or index % label_step == 0:
                painter.setPen(QColor(tokens.text_muted))
                painter.drawText(
                    QRectF(
                        x - slot / 2,
                        plot.bottom() + 6,
                        bar_width + slot,
                        18,
                    ),
                    int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
                    _short_date(str(row.get("day") or "")),
                )

        # 图例
        legend_x = plot.right() - 168
        legend_y = 2.0
        painter.setFont(self._label_font(10))
        for offset, label, color in (
            (0.0, "成功", tokens.success),
            (54.0, "失败", tokens.danger),
            (108.0, "其他", tokens.text_muted),
        ):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(legend_x + offset, legend_y + 8), 3.5, 3.5)
            painter.setPen(QColor(tokens.text_secondary))
            painter.drawText(
                QRectF(legend_x + offset + 8, legend_y, 46, 16),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                label,
            )

    @staticmethod
    def _label_font(size: int):
        from PySide6.QtGui import QFont

        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(size)
        return font

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        pos = event.position()
        for rect, row in self._bar_polygons:
            if rect.contains(pos):
                day = str(row.get("day") or "")
                text = (
                    f"{day}\n录制 {int(row.get('total') or 0)} 场"
                    f"（成功 {int(row.get('completed') or 0)} / "
                    f"失败 {int(row.get('failed') or 0)}）\n"
                    f"容量 {human_size(row.get('bytes') or 0)}"
                )
                QToolTip.showText(event.globalPosition().toPoint(), text, self)
                return
        QToolTip.hideText()
        super().mouseMoveEvent(event)


class _StatsLoader(QThread):
    loaded = Signal(dict)
    failed = Signal(str)

    def __init__(self, service: StatisticsService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = service

    def run(self) -> None:
        try:
            payload = {
                "overview": self._service.overview(),
                "daily": self._service.daily(30),
                "anchors": self._service.anchors(100),
                "failures": self._service.failure_reasons(),
                "storage": self._service.storage(),
                "resources": self._service.resources(),
            }
        except Exception as exc:  # noqa: BLE001 - 后台失败必须回传
            logger.exception("统计加载失败")
            self.failed.emit(str(exc))
            return
        self.loaded.emit(payload)


class _ExportWorker(QThread):
    done = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        service: StatisticsService,
        target: Path,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._target = target

    def run(self) -> None:
        try:
            path = self._service.export_report(self._target)
        except Exception as exc:  # noqa: BLE001
            logger.exception("统计报告导出失败")
            self.failed.emit(str(exc))
            return
        self.done.emit(str(path))


class _UpdateWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, url: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._url = url

    def run(self) -> None:
        try:
            info = check_for_update(self._url, __version__)
        except UpdateCheckError as exc:
            self.failed.emit(str(exc))
            return
        self.done.emit(info)


class StatsPage(QWidget):
    def __init__(
        self,
        service: StatisticsService,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._service = service
        self._loader: Optional[_StatsLoader] = None
        self._exporter: Optional[_ExportWorker] = None
        self._update_worker: Optional[_UpdateWorker] = None
        self._tokens: ThemeTokens = LIGHT
        self._card_columns = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 16)
        layout.setSpacing(10)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "primary")
        self.btn_export = QPushButton("导出统计报告")
        self.btn_update = QPushButton("检查更新")
        self.btn_update.setProperty("variant", "ghost")
        for button in (self.btn_refresh, self.btn_export, self.btn_update):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            PageHeader(
                "统计",
                f"版本 {__version__} · Schema {service.schema_version} · "
                "录制成功率、容量构成、主播录制与进程资源（只读统计）",
                [self.btn_update, self.btn_export, self.btn_refresh],
                eyebrow="Statistics",
            )
        )

        from PySide6.QtWidgets import QFrame, QScrollArea

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.setMinimumHeight(160)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 6, 0)
        content_layout.setSpacing(12)
        self._scroll.setWidget(content)
        layout.addWidget(self._scroll, 1)

        self._cards_host = QWidget()
        self.cards_layout = QGridLayout(self._cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(10)
        self.card_labels: dict[str, QLabel] = {}
        self._stat_cards: list[tuple[str, StatCard]] = []
        card_specs = (
            ("total", "累计录制", "record", "accent", "全部状态录制记录"),
            ("today", "今日录制", "calendar", "info", "今日录制场次与容量"),
            ("month", "本月录制", "stats", "info", "本月录制场次与容量"),
            ("success", "成功率", "success", "success", "已完成 / 已结束任务"),
            ("storage", "媒体占用", "disk", "warning", "录制、归档与缩略图合计"),
            ("memory", "进程内存", "activity", "accent", "本进程内存与 CPU"),
        )
        for key, title_text, icon_name, tone, hint in card_specs:
            card = StatCard(title_text, hint, icon_name, tone)
            self.card_labels[key] = card.value_label
            self._stat_cards.append((key, card))
        self._set_card_columns(3)
        content_layout.addWidget(self._cards_host)

        # 趋势图卡片
        self.chart_summary = QLabel("暂无数据")
        self.chart_summary.setObjectName("CardHint")
        chart_card = SectionCard(
            title="每日录制趋势（最近 30 天）",
            subtitle="柱高为录制场数，按成功 / 失败堆叠；悬停可查看当日详情，单位为“场”",
            actions=[self.chart_summary],
            flush=False,
            spacing=8,
        )
        self.chart = _TrendChart()
        self.chart_empty = EmptyState(
            "暂无录制统计数据",
            "完成第一次录制后，这里会显示每日录制趋势。",
            icon_name="stats",
            compact=True,
        )
        self.chart_stack = QStackedWidget()
        self.chart_stack.addWidget(self.chart)
        self.chart_stack.addWidget(self.chart_empty)
        chart_card.add_widget(self.chart_stack, 1)
        content_layout.addWidget(chart_card)

        # 每日明细
        self.daily_table = self._make_table(_DAILY_COLUMNS)
        self.daily_empty = EmptyState(
            "最近 30 天暂无录制",
            "录制完成后，每日汇总会显示在这里。",
            icon_name="history",
            compact=True,
        )
        self.daily_stack = QStackedWidget()
        self.daily_stack.addWidget(self.daily_table)
        self.daily_stack.addWidget(self.daily_empty)
        daily_card = SectionCard(title="每日明细（最近 30 天）", flush=True)
        daily_card.add_widget(self.daily_stack)
        daily_card.setMinimumHeight(170)
        content_layout.addWidget(daily_card, 2)

        lower = QHBoxLayout()
        lower.setSpacing(10)
        self.anchor_table = self._make_table(_ANCHOR_COLUMNS, stretch_column=0)
        self.anchor_empty = EmptyState(
            "暂无主播统计",
            "有录制记录后会按主播汇总。",
            icon_name="rooms",
            compact=True,
        )
        self.anchor_stack = QStackedWidget()
        self.anchor_stack.addWidget(self.anchor_table)
        self.anchor_stack.addWidget(self.anchor_empty)
        anchor_card = SectionCard(title="按主播统计", flush=True)
        anchor_card.add_widget(self.anchor_stack)
        lower.addWidget(anchor_card, 3)

        self.failure_table = self._make_table(_FAILURE_COLUMNS, stretch_column=0)
        self.failure_empty = EmptyState(
            "暂无失败或中断记录",
            "录制异常时会汇总失败与中断原因。",
            icon_name="success",
            compact=True,
        )
        self.failure_stack = QStackedWidget()
        self.failure_stack.addWidget(self.failure_table)
        self.failure_stack.addWidget(self.failure_empty)
        failure_card = SectionCard(title="失败 / 中断原因", flush=True)
        failure_card.add_widget(self.failure_stack)
        anchor_card.setMinimumHeight(150)
        failure_card.setMinimumHeight(150)
        lower.addWidget(failure_card, 2)
        content_layout.addLayout(lower, 2)

        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        self.spinner = Spinner(16)
        status_row.addWidget(self.spinner)
        self.status_label = QLabel("正在加载统计…")
        self.status_label.setObjectName("Muted")
        status_row.addWidget(self.status_label, 1)
        layout.addLayout(status_row)

        self.btn_refresh.clicked.connect(self.reload)
        self.btn_export.clicked.connect(self._export)
        self.btn_update.clicked.connect(self._check_update)

    # ---------- 布局 ----------
    def _set_card_columns(self, columns: int) -> None:
        if columns == self._card_columns:
            return
        self._card_columns = columns
        for _key, card in self._stat_cards:
            self.cards_layout.removeWidget(card)
        for index, (_key, card) in enumerate(self._stat_cards):
            self.cards_layout.addWidget(card, index // columns, index % columns)
        for column in range(6):
            self.cards_layout.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().resizeEvent(event)
        host = self.window()
        width = host.width() if host is not None and host is not self else self.width()
        self._set_card_columns(6 if width >= 1500 else 3)

    @staticmethod
    def _make_table(
        columns: tuple[str, ...], *, stretch_column: Optional[int] = None
    ) -> QTableWidget:
        table = QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(LAYOUT.ROW_HEIGHT - 4)
        table.setAlternatingRowColors(False)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.setMouseTracking(True)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = table.horizontalHeader()
        header.setFixedHeight(LAYOUT.HEADER_HEIGHT)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(38)
        header.setStretchLastSection(False)
        if stretch_column is not None and 0 <= stretch_column < len(columns):
            header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            header.setSectionResizeMode(
                stretch_column, QHeaderView.ResizeMode.Stretch
            )
        else:
            header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        if columns == _DAILY_COLUMNS:
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
            for column, width in ((0, 96), (1, 70), (2, 62), (3, 62), (4, 88)):
                table.setColumnWidth(column, width)
        elif columns == _ANCHOR_COLUMNS:
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            for column, width in ((1, 82), (2, 58), (3, 50), (4, 72), (5, 104)):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                table.setColumnWidth(column, width)
        elif columns == _FAILURE_COLUMNS:
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(1, 72)
        return table

    # ---------- 加载 ----------
    def reload(self) -> None:
        if self._loader is not None and self._loader.isRunning():
            return
        self.btn_refresh.setEnabled(False)
        self.status_label.setText("正在统计…")
        self.spinner.start()
        self._loader = _StatsLoader(self._service, self)
        self._loader.loaded.connect(self._on_loaded)
        self._loader.failed.connect(self._on_failed)
        self._loader.finished.connect(self._on_loader_finished)
        self._loader.start()

    def _on_loader_finished(self) -> None:
        self.btn_refresh.setEnabled(True)
        self.spinner.stop()

    def _on_failed(self, message: str) -> None:
        self.spinner.stop()
        self.status_label.setText(f"统计失败：{message}")

    def _on_loaded(self, payload: dict) -> None:
        overview = payload.get("overview", {})
        storage = payload.get("storage", {})
        resources = payload.get("resources", {})
        self.card_labels["total"].setText(f"{overview.get('total', 0)} 场")
        self.card_labels["today"].setText(
            f"{overview.get('today', {}).get('total', 0)} 场 · "
            f"{human_size(overview.get('today', {}).get('bytes', 0))}"
        )
        self.card_labels["month"].setText(
            f"{overview.get('month', {}).get('total', 0)} 场 · "
            f"{human_size(overview.get('month', {}).get('bytes', 0))}"
        )
        rate = overview.get("success_rate")
        self.card_labels["success"].setText("--" if rate is None else f"{rate}%")
        self.card_labels["storage"].setText(
            human_size(storage.get("total_bytes", 0))
        )
        if resources.get("available") and resources.get("rss_mb") is not None:
            cpu = resources.get("cpu_percent")
            cpu_text = f"，CPU {cpu}%" if cpu is not None else ""
            self.card_labels["memory"].setText(
                f"{resources['rss_mb']} MB{cpu_text}"
            )
        else:
            self.card_labels["memory"].setText("不可用")

        daily_rows = payload.get("daily", [])
        self._fill_daily(daily_rows)
        self._fill_anchors(payload.get("anchors", []))
        self._fill_failures(payload.get("failures", []))
        self.chart.set_rows(daily_rows)
        if daily_rows and any(int(row.get("total") or 0) > 0 for row in daily_rows):
            self.chart_stack.setCurrentWidget(self.chart)
            total_days = sum(int(row.get("total") or 0) for row in daily_rows)
            self.chart_summary.setText(f"{len(daily_rows)} 天 · 共 {total_days} 场")
        else:
            self.chart_stack.setCurrentWidget(self.chart_empty)
            self.chart_summary.setText("暂无数据")
        free_mb = storage.get("free_mb")
        free_text = f"，磁盘剩余 {free_mb:.0f} MB" if free_mb is not None else ""
        self.status_label.setText(
            f"统计完成：{len(daily_rows)} 天记录"
            f"，{len(payload.get('anchors', []))} 位主播{free_text}"
        )
        self.spinner.stop()

    def _fill_daily(self, rows: list[dict]) -> None:
        self.daily_table.setUpdatesEnabled(False)
        try:
            self.daily_table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                values = (
                    str(row.get("day") or ""),
                    str(row.get("total") or 0),
                    str(row.get("completed") or 0),
                    str(row.get("failed") or 0),
                    human_size(row.get("bytes") or 0),
                    _duration_text(row.get("duration_s") or 0),
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    self.daily_table.setItem(index, column, item)
        finally:
            self.daily_table.setUpdatesEnabled(True)
        self.daily_stack.setCurrentWidget(
            self.daily_table if rows else self.daily_empty
        )

    def _fill_anchors(self, rows: list[dict]) -> None:
        self.anchor_table.setUpdatesEnabled(False)
        try:
            self.anchor_table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                values = (
                    str(row.get("display_name") or row.get("web_rid") or "--"),
                    str(row.get("web_rid") or "--"),
                    str(row.get("total") or 0),
                    str(row.get("completed") or 0),
                    human_size(row.get("bytes") or 0),
                    str(row.get("last_started") or "--"),
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    self.anchor_table.setItem(index, column, item)
        finally:
            self.anchor_table.setUpdatesEnabled(True)
        self.anchor_stack.setCurrentWidget(
            self.anchor_table if rows else self.anchor_empty
        )

    def _fill_failures(self, rows: list[dict]) -> None:
        self.failure_table.setUpdatesEnabled(False)
        try:
            self.failure_table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                values = (
                    str(row.get("label") or row.get("status") or ""),
                    str(row.get("total") or 0),
                )
                for column, text in enumerate(values):
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    if column == 1:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.failure_table.setItem(index, column, item)
        finally:
            self.failure_table.setUpdatesEnabled(True)
        self.failure_stack.setCurrentWidget(
            self.failure_table if rows else self.failure_empty
        )

    # ---------- 导出 ----------
    def _export(self) -> None:
        if self._exporter is not None and self._exporter.isRunning():
            return
        default_dir = self._service.db_path.parent
        target, _ = QFileDialog.getSaveFileName(
            self,
            "导出统计报告",
            str(default_dir / "DLR-statistics.json"),
            "JSON 报告 (*.json)",
        )
        if not target:
            return
        self.btn_export.setEnabled(False)
        self.status_label.setText("正在导出统计报告…")
        self._exporter = _ExportWorker(self._service, Path(target), self)
        self._exporter.done.connect(self._on_export_done)
        self._exporter.failed.connect(self._on_export_failed)
        self._exporter.finished.connect(self._on_export_finished)
        self._exporter.start()

    def _on_export_finished(self) -> None:
        self.btn_export.setEnabled(True)

    def _on_export_done(self, path: str) -> None:
        self.status_label.setText(f"统计报告已导出：{path}")

    def _on_export_failed(self, message: str) -> None:
        self.status_label.setText(f"导出失败：{message}")

    # ---------- 更新检查 ----------
    def _check_update(self) -> None:
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        current = self._service.get_setting("update.feed_url", "")
        url, accepted = QInputDialog.getText(
            self,
            "检查更新",
            "更新清单 URL（JSON，例如 https://example.com/dlr/update.json）：",
            text=current,
        )
        url = (url or "").strip()
        if not accepted or not url:
            return
        self._service.set_setting("update.feed_url", url)
        self.btn_update.setEnabled(False)
        self.status_label.setText("正在检查更新…")
        self._update_worker = _UpdateWorker(url, self)
        self._update_worker.done.connect(self._on_update_checked)
        self._update_worker.failed.connect(self._on_update_failed)
        self._update_worker.finished.connect(
            lambda: self.btn_update.setEnabled(True)
        )
        self._update_worker.start()

    def _on_update_checked(self, info: object) -> None:
        assert isinstance(info, UpdateInfo)
        self.status_label.setText(describe_update(info))
        details = describe_update(info)
        if info.update_available and info.download_url:
            details += f"\n\n下载地址：{info.download_url}"
        if info.notes:
            details += f"\n\n更新说明：\n{info.notes}"
        details += (
            "\n\n提示：程序不会自动下载或替换文件。升级前请先备份数据库；"
            "若升级失败，可用“设置 → 恢复数据库”回滚。"
        )
        show_info(self, "检查更新", details)

    def _on_update_failed(self, message: str) -> None:
        self.status_label.setText(f"检查更新失败：{message}")
        show_warning(self, "检查更新失败", message)

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.chart.set_theme_tokens(tokens)
        self.chart_empty.set_theme_tokens(tokens)
        self.daily_empty.set_theme_tokens(tokens)
        self.anchor_empty.set_theme_tokens(tokens)
        self.failure_empty.set_theme_tokens(tokens)
        self.spinner.set_theme_tokens(tokens)
        self.btn_refresh.setIcon(icons.icon("refresh", "#FFFFFF", 16))
        self.btn_export.setIcon(icons.icon("logs", tokens.text_secondary, 16))
        self.btn_update.setIcon(icons.icon("system", tokens.text_secondary, 16))
        tones = {
            "total": "accent",
            "today": "info",
            "month": "info",
            "success": "success",
            "storage": "warning",
            "memory": "accent",
        }
        for key, card in self._stat_cards:
            card.apply_theme(tokens, tones.get(key, "accent"))
