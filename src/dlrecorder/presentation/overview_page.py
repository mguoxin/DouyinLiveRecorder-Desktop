"""总览页：聚合真实监控、录制任务、最近记录与运行环境信息。

所有数值来自现有 MonitorService / RecordingService / StatisticsService / settings，
不生成任何静态假数据。页面只读，快捷操作通过信号交由主窗口执行。
"""
from __future__ import annotations

import re
import time
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .components import (
    PageHeader,
    SectionCard,
    StatCard,
    StatusBadge,
    repolish,
)
from .theme import LIGHT, ThemeTokens
from .widgets import (
    _format_size,
    _format_time,
    _format_duration,
    status_label,
)

_STRUCTURED_RE = re.compile(
    r"^(\d{2}:\d{2}:\d{2})\|(DEBUG|INFO|WARNING|ERROR|CRITICAL)\|([^|]*)\|(.*)$",
    re.DOTALL,
)


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            # 立即脱离父级，避免 deleteLater 尚未派发时新旧内容重叠绘制。
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        else:
            child = item.layout()
            if child is not None:
                _clear_layout(child)


class OverviewPage(QWidget):
    """应用总览仪表盘。"""

    add_room_requested = Signal()
    open_dir_requested = Signal()
    navigate_requested = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._tokens: ThemeTokens = LIGHT
        self._tasks: list[dict] = []
        self._recent: list[dict] = []
        self._activity: list[tuple[str, str, str, int]] = []
        self._environment: dict = {}
        self._tasks_signature: tuple = ()
        self._recent_signature: tuple = ()
        self._auto_record = False
        self._tray_available = True
        self._today_text = "—"
        self._today_hint = "暂无录制统计"
        self._recording_errors = 0
        self._postprocess_failed = 0
        self._disk_warning = False
        self._disk_summary = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 34)
        layout.setSpacing(10)

        self.btn_add = QPushButton("添加主播")
        self.btn_add.setProperty("variant", "primary")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir = QPushButton("打开录制目录")
        self.btn_open_dir.setProperty("variant", "secondary")
        self.btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(
            PageHeader(
                "总览",
                "快速掌握当前监控状态、正在录制的任务与最近录制结果。",
                [self.btn_open_dir, self.btn_add],
                eyebrow="Overview",
            )
        )

        # 运行状态条
        status_card = SectionCard(margins=(14, 8, 14, 8), spacing=0)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        status_text = QVBoxLayout()
        status_text.setContentsMargins(0, 0, 0, 0)
        status_text.setSpacing(1)
        self.status_title = QLabel("正在读取运行状态…")
        self.status_title.setObjectName("SectionTitle")
        status_text.addWidget(self.status_title)
        self.status_subtitle = QLabel("等待监控数据")
        self.status_subtitle.setObjectName("Secondary")
        self.status_subtitle.setWordWrap(True)
        status_text.addWidget(self.status_subtitle)
        status_row.addLayout(status_text, 1)
        self.health_badge = StatusBadge("运行正常", "success")
        self.auto_record_badge = StatusBadge("自动录制 未开启", "neutral")
        self.tray_badge = StatusBadge("托盘 可用", "success")
        status_row.addWidget(self.health_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        status_row.addWidget(self.auto_record_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        status_row.addWidget(self.tray_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        status_card.add_layout(status_row)
        layout.addWidget(status_card)

        # 需要关注的异常提醒（仅在存在录制/封装异常或磁盘告警时显示）
        self.alert_banner = QFrame()
        self.alert_banner.setObjectName("InfoBanner")
        alert_layout = QHBoxLayout(self.alert_banner)
        alert_layout.setContentsMargins(12, 8, 12, 8)
        alert_layout.setSpacing(8)
        self._alert_icon = QLabel()
        self._alert_icon.setFixedSize(18, 18)
        alert_layout.addWidget(self._alert_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.alert_label = QLabel("")
        self.alert_label.setWordWrap(True)
        alert_layout.addWidget(self.alert_label, 1)
        self.alert_banner.hide()
        layout.addWidget(self.alert_banner)

        # 关键指标
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.metric_monitoring = StatCard(
            "监控中的主播", "共 0 位主播", "network", "accent"
        )
        self.metric_live = StatCard(
            "正在直播", "最近一次解析确认开播", "play", "warning"
        )
        self.metric_recording = StatCard(
            "正在录制", "活动录制任务", "record", "success"
        )
        self.metric_today = StatCard(
            "今日录制", "暂无录制统计", "calendar", "info"
        )
        for card in (
            self.metric_monitoring,
            self.metric_live,
            self.metric_recording,
            self.metric_today,
        ):
            metrics_row.addWidget(card, 1)
        layout.addLayout(metrics_row)

        # 独立展示监控/录制/后处理链路的中间状态，数据均来自后台真实任务。
        pipeline_row = QHBoxLayout()
        pipeline_row.setSpacing(10)
        self.metric_waiting_start = StatCard(
            "等待启动录制", "已开播但尚未开始录制", "clock", "warning", compact=True
        )
        self.metric_recording_error = StatCard(
            "录制异常", "当前需关注的录制任务", "alert", "danger", compact=True
        )
        self.metric_postprocess_pending = StatCard(
            "等待封装", "已录制完成等待处理", "folder", "info", compact=True
        )
        self.metric_postprocess_processing = StatCard(
            "正在封装", "FFmpeg 无损转封装中", "refresh", "accent", compact=True
        )
        self.metric_postprocess_failed = StatCard(
            "封装失败", "录制成功但封装失败", "alert", "danger", compact=True
        )
        for card in (
            self.metric_waiting_start,
            self.metric_recording_error,
            self.metric_postprocess_pending,
            self.metric_postprocess_processing,
            self.metric_postprocess_failed,
        ):
            pipeline_row.addWidget(card, 1)
        layout.addLayout(pipeline_row)

        # 主要内容：左侧任务与最近录制，右侧系统状态与最近动态
        columns = QHBoxLayout()
        columns.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(10)
        right = QVBoxLayout()
        right.setSpacing(10)

        self.btn_tasks = QPushButton("查看全部")
        self.btn_tasks.setProperty("variant", "ghost")
        self.btn_tasks.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tasks_card = SectionCard(
            title="正在录制",
            subtitle="实时写入中的任务，每秒刷新",
            actions=[self.btn_tasks],
            margins=(14, 10, 14, 10),
            spacing=4,
        )
        self.tasks_body = QVBoxLayout()
        self.tasks_body.setContentsMargins(0, 0, 0, 0)
        self.tasks_body.setSpacing(0)
        self.tasks_card.add_layout(self.tasks_body)
        left.addWidget(self.tasks_card)

        self.btn_history = QPushButton("查看全部")
        self.btn_history.setProperty("variant", "ghost")
        self.btn_history.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_card = SectionCard(
            title="最近录制",
            subtitle="最近的录制记录与结果",
            actions=[self.btn_history],
            margins=(14, 10, 14, 10),
            spacing=4,
        )
        self.recent_body = QVBoxLayout()
        self.recent_body.setContentsMargins(0, 0, 0, 0)
        self.recent_body.setSpacing(0)
        self.recent_card.add_layout(self.recent_body)
        left.addWidget(self.recent_card)
        left.addStretch(1)

        self.system_card = SectionCard(
            title="系统与运行环境",
            subtitle="本机配置与数据位置",
            margins=(14, 11, 14, 11),
            spacing=6,
        )
        self.system_grid = QGridLayout()
        self.system_grid.setContentsMargins(0, 0, 0, 0)
        self.system_grid.setHorizontalSpacing(10)
        self.system_grid.setVerticalSpacing(4)
        self.system_grid.setColumnStretch(1, 1)
        self.system_card.add_layout(self.system_grid)
        right.addWidget(self.system_card)

        self.btn_logs = QPushButton("查看全部")
        self.btn_logs.setProperty("variant", "ghost")
        self.btn_logs.setCursor(Qt.CursorShape.PointingHandCursor)
        self.activity_card = SectionCard(
            title="最近动态",
            actions=[self.btn_logs],
            margins=(14, 10, 14, 10),
            spacing=4,
        )
        self.activity_body = QVBoxLayout()
        self.activity_body.setContentsMargins(0, 0, 0, 0)
        self.activity_body.setSpacing(0)
        self.activity_card.add_layout(self.activity_body)
        right.addWidget(self.activity_card)
        right.addStretch(1)

        columns.addLayout(left, 3)
        columns.addLayout(right, 2)
        layout.addLayout(columns, 1)

        self.btn_add.clicked.connect(self.add_room_requested.emit)
        self.btn_open_dir.clicked.connect(self.open_dir_requested.emit)
        # v2 页面索引：录制任务=3、录制历史=4、运行日志=9
        self.btn_tasks.clicked.connect(lambda: self.navigate_requested.emit(3))
        self.btn_history.clicked.connect(lambda: self.navigate_requested.emit(4))
        self.btn_logs.clicked.connect(lambda: self.navigate_requested.emit(9))

        self._render_tasks()
        self._render_recent()
        self._render_activity()
        self._render_environment()

    # ------------------------------------------------------------------
    # 对外数据接口
    # ------------------------------------------------------------------
    def set_summary(
        self,
        total: int,
        monitoring: int,
        live: int,
        recording: int,
        *,
        auto_record: bool = False,
        tray_available: bool = True,
        waiting_start: int = 0,
        recording_errors: int = 0,
        postprocess_pending: int = 0,
        postprocess_processing: int = 0,
        postprocess_failed: int = 0,
    ) -> None:
        self._auto_record = bool(auto_record)
        self._tray_available = bool(tray_available)
        self._recording_errors = max(0, int(recording_errors))
        self._postprocess_failed = max(0, int(postprocess_failed))
        self.metric_monitoring.set_value(str(monitoring))
        self.metric_monitoring.set_hint(f"共 {total} 位主播")
        self.metric_live.set_value(str(live))
        self.metric_recording.set_value(str(recording))
        self.metric_today.set_value(self._today_text)
        self.metric_today.set_hint(self._today_hint)
        self.metric_waiting_start.set_value(str(max(0, waiting_start)))
        self.metric_recording_error.set_value(str(max(0, recording_errors)))
        self.metric_postprocess_pending.set_value(str(max(0, postprocess_pending)))
        self.metric_postprocess_processing.set_value(
            str(max(0, postprocess_processing))
        )
        self.metric_postprocess_failed.set_value(str(max(0, postprocess_failed)))

        if recording > 0:
            self.status_title.setText(f"正在录制 {recording} 个直播间")
        elif live > 0:
            self.status_title.setText(f"{live} 个直播间正在直播")
        elif monitoring > 0:
            self.status_title.setText(f"正在监控 {monitoring} 位主播")
        else:
            self.status_title.setText("当前未开启监控")
        self.status_subtitle.setText(
            f"{monitoring} 个监控中 · {live} 个直播中 · {recording} 个录制中"
        )
        self.auto_record_badge.set_badge(
            "自动录制 已开启" if self._auto_record else "自动录制 未开启",
            "success" if self._auto_record else "neutral",
        )
        self.tray_badge.set_badge(
            "托盘 可用" if self._tray_available else "托盘 不可用",
            "success" if self._tray_available else "warning",
        )
        self._update_health()
        self._render_environment()

    def set_recording_stats(self, summary: Optional[dict]) -> None:
        if not summary:
            self._today_text = "—"
            self._today_hint = "暂无录制统计"
        else:
            today = summary.get("today") or {}
            count = int(today.get("total") or 0)
            completed = int(today.get("completed") or 0)
            size = int(today.get("bytes") or 0)
            self._today_text = f"{count} 场"
            self._today_hint = (
                f"今日已完成 {completed} 场 · {_format_size(size)}"
                if count
                else "今天还没有录制记录"
            )
        self.metric_today.set_value(self._today_text)
        self.metric_today.set_hint(self._today_hint)

    def set_tasks(self, rows: list[dict]) -> None:
        signature = tuple(
            (
                row.get("display_name"),
                row.get("web_rid"),
                row.get("status"),
                row.get("duration"),
                row.get("session_bytes_text"),
                row.get("speed_text"),
                row.get("health"),
            )
            for row in (rows or [])
        )
        if signature == self._tasks_signature:
            return
        self._tasks_signature = signature
        self._tasks = list(rows or [])
        self._render_tasks()

    def set_recent(self, records: list[dict]) -> None:
        signature = tuple(
            (
                row.get("id"),
                row.get("display_name_snapshot"),
                row.get("started_at"),
                row.get("status"),
                row.get("file_size"),
                row.get("postprocess_status"),
                row.get("postprocess_error"),
                row.get("postprocess_output_path"),
            )
            for row in (records or [])
        )
        if signature == self._recent_signature:
            return
        self._recent_signature = signature
        self._recent = list(records or [])
        self._render_recent()

    def set_environment(self, info: dict) -> None:
        self._environment = dict(info or {})
        self._disk_warning = bool(self._environment.get("disk_warning"))
        self._disk_summary = str(self._environment.get("disk_summary") or "")
        self._update_health()
        self._render_environment()

    def _update_health(self) -> None:
        """用真实录制/封装/磁盘状态更新运行健康徽标与异常提醒条。"""
        issues: list[str] = []
        if self._disk_warning:
            issues.append(
                f"磁盘剩余空间偏低（{self._disk_summary}），新录制可能受影响"
                if self._disk_summary
                else "磁盘剩余空间偏低，新录制可能受影响"
            )
        if self._recording_errors:
            issues.append(f"{self._recording_errors} 个录制任务异常")
        if self._postprocess_failed:
            issues.append(
                f"{self._postprocess_failed} 个后处理封装失败，可在录制历史中单独重试"
            )
        if issues:
            tone = "warning" if not self._recording_errors else "danger"
            self.health_badge.set_badge(
                "磁盘空间偏低" if self._disk_warning and not self._recording_errors
                and not self._postprocess_failed else f"{len(issues)} 项需关注",
                tone,
            )
            self.health_badge.setToolTip("\n".join(issues))
            self.alert_banner.setProperty("tone", "danger" if tone == "danger" else "warning")
            self.alert_banner.setToolTip("\n".join(issues))
            self.alert_label.setText("；".join(issues) + "。原始录制文件不会被自动删除。")
            color = (
                self._tokens.danger if tone == "danger" else self._tokens.warning
            )
            self._alert_icon.setPixmap(icons.pixmap("alert", color, 17))
            self.alert_banner.show()
            repolish(self.alert_banner)
        else:
            self.health_badge.set_badge("运行正常", "success")
            self.health_badge.setToolTip("监控、录制、自动封装与磁盘状态正常")
            self.alert_banner.hide()

    def record_activity(self, levelno: int, message: str) -> None:
        match = _STRUCTURED_RE.match(str(message))
        if match:
            stamp, level, source, body = match.groups()
        else:
            stamp = time.strftime("%H:%M:%S")
            body = str(message)
            source = "应用"
            level = (
                "ERROR"
                if int(levelno) >= 40
                else "WARNING"
                if int(levelno) >= 30
                else "INFO"
            )
        rank = 2 if level in ("ERROR", "CRITICAL") else 1 if level == "WARNING" else 0
        body = " ".join(body.split())
        if len(body) > 80:
            body = body[:79] + "…"
        entry = (stamp, source, body, rank)
        if self._activity and self._activity[0] == entry:
            return
        self._activity.insert(0, entry)
        del self._activity[4:]
        self._render_activity()

    # ------------------------------------------------------------------
    # 渲染
    # ------------------------------------------------------------------
    def _empty_row(
        self,
        text: str,
        button_text: str,
        target_index: int,
        icon_name: str,
    ) -> QFrame:
        frame = QFrame()
        frame.setObjectName("ActivityRow")
        row = QHBoxLayout(frame)
        row.setContentsMargins(2, 8, 2, 8)
        row.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(icons.pixmap(icon_name, self._tokens.text_muted, 16))
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        label = QLabel(text)
        label.setObjectName("Secondary")
        label.setWordWrap(True)
        row.addWidget(label, 1)
        button = QPushButton(button_text)
        button.setProperty("variant", "ghost")
        button.setIcon(icons.icon("arrow-right", self._tokens.accent_fg, 14))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda: self.navigate_requested.emit(target_index))
        row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        return frame

    def _render_tasks(self) -> None:
        _clear_layout(self.tasks_body)
        if not self._tasks:
            self.tasks_body.addWidget(
                self._empty_row(
                    "当前没有正在录制的任务",
                    "前往主播管理",
                    1,
                    "record",
                )
            )
            return
        for row in self._tasks[:3]:
            frame = QFrame()
            frame.setObjectName("ActivityRow")
            line = QHBoxLayout(frame)
            line.setContentsMargins(2, 5, 2, 5)
            line.setSpacing(10)
            text_box = QVBoxLayout()
            text_box.setContentsMargins(0, 0, 0, 0)
            text_box.setSpacing(1)
            name = QLabel(str(row.get("display_name") or "（未命名）"))
            name.setObjectName("BodyText")
            name.setStyleSheet("font-weight: 600;")
            text_box.addWidget(name)
            meta = QLabel(
                " · ".join(
                    str(part)
                    for part in (
                        row.get("duration") or "—",
                        row.get("session_bytes_text") or "—",
                        row.get("speed_text") or "—",
                        row.get("health") or "",
                    )
                    if part and part != "—"
                )
                or "正在初始化"
            )
            meta.setObjectName("Muted")
            text_box.addWidget(meta)
            line.addLayout(text_box, 1)
            status = str(row.get("status") or "录制中")
            tone = "warning" if "重连" in status else "accent"
            line.addWidget(StatusBadge(status, tone), 0, Qt.AlignmentFlag.AlignVCenter)
            self.tasks_body.addWidget(frame)

    def _render_recent(self) -> None:
        _clear_layout(self.recent_body)
        if not self._recent:
            self.recent_body.addWidget(
                self._empty_row(
                    "还没有录制记录",
                    "查看录制历史",
                    4,
                    "history",
                )
            )
            return
        tone_map = {
            "completed": "success",
            "failed": "danger",
            "interrupted": "warning",
            "recording": "accent",
        }
        for record in self._recent[:3]:
            frame = QFrame()
            frame.setObjectName("ActivityRow")
            line = QHBoxLayout(frame)
            line.setContentsMargins(2, 5, 2, 5)
            line.setSpacing(10)
            text_box = QVBoxLayout()
            text_box.setContentsMargins(0, 0, 0, 0)
            text_box.setSpacing(1)
            name_text = (
                record.get("display_name_snapshot")
                or record.get("web_rid_snapshot")
                or "（未知主播）"
            )
            name = QLabel(str(name_text))
            name.setObjectName("BodyText")
            name.setStyleSheet("font-weight: 600;")
            text_box.addWidget(name)
            started = _format_time(record.get("started_at"))
            duration = _format_duration(
                record.get("started_at"), record.get("ended_at")
            )
            meta = QLabel(f"{started} · {duration}")
            meta.setObjectName("Muted")
            text_box.addWidget(meta)
            line.addLayout(text_box, 1)
            size = QLabel(_format_size(record.get("file_size")))
            size.setObjectName("Secondary")
            line.addWidget(size, 0, Qt.AlignmentFlag.AlignVCenter)
            status = str(record.get("status") or "")
            badge_text = status_label(status)
            badge_tone = tone_map.get(status, "neutral")
            if status == "completed":
                post_status = str(record.get("postprocess_status") or "")
                if post_status in ("pending", "processing"):
                    badge_text, badge_tone = "录制完成 · 正在封装", "accent"
                elif post_status == "completed":
                    badge_text, badge_tone = "录制完成 · 封装完成", "success"
                elif post_status == "failed":
                    badge_text, badge_tone = "录制已完成，格式封装失败", "warning"
                else:
                    badge_text, badge_tone = "录制完成", "success"
            badge = StatusBadge(badge_text, badge_tone)
            error = str(record.get("postprocess_error") or "").strip()
            if error:
                badge.setToolTip(error)
            line.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
            self.recent_body.addWidget(frame)

    def _render_activity(self) -> None:
        _clear_layout(self.activity_body)
        if not self._activity:
            hint = QLabel("暂无运行日志事件")
            hint.setObjectName("Muted")
            hint.setContentsMargins(2, 8, 2, 8)
            self.activity_body.addWidget(hint)
            return
        for stamp, _source, body, rank in self._activity[:3]:
            frame = QFrame()
            frame.setObjectName("ActivityRow")
            line = QHBoxLayout(frame)
            line.setContentsMargins(0, 4, 0, 4)
            line.setSpacing(8)
            dot = QLabel("●")
            dot.setStyleSheet(
                "font-size: 9px; color:"
                + (
                    self._tokens.danger
                    if rank == 2
                    else self._tokens.warning
                    if rank == 1
                    else self._tokens.text_muted
                )
                + ";"
            )
            line.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            text_box = QVBoxLayout()
            text_box.setContentsMargins(0, 0, 0, 0)
            text_box.setSpacing(1)
            body_label = QLabel(body)
            body_label.setObjectName("Secondary")
            body_label.setWordWrap(True)
            text_box.addWidget(body_label)
            time_label = QLabel(stamp)
            time_label.setObjectName("Muted")
            text_box.addWidget(time_label)
            line.addLayout(text_box, 1)
            self.activity_body.addWidget(frame)

    def _render_environment(self) -> None:
        _clear_layout(self.system_grid)
        info = self._environment
        rows = (
            ("版本", info.get("version") or "—", "normal"),
            ("监控间隔", info.get("monitor_interval") or "—", "normal"),
            ("自动录制", "已开启" if self._auto_record else "未开启", "normal"),
            ("FFmpeg", info.get("ffmpeg") or "—", "normal"),
            ("录制目录", info.get("recordings_dir") or "—", "normal"),
            (
                "磁盘空间",
                info.get("disk_text") or "—",
                "warning" if info.get("disk_warning") else "normal",
            ),
            ("数据目录", info.get("data_dir") or "—", "normal"),
            ("数据库架构", info.get("schema_version") or "—", "normal"),
        )
        for row_index, (label_text, value_text, row_tone) in enumerate(rows):
            text = str(value_text)
            label = QLabel(label_text)
            label.setObjectName("Muted")
            label.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            )
            shown = text if len(text) <= 40 else text[:18] + "…" + text[-19:]
            value = QLabel(shown)
            value.setObjectName("WarningLabel" if row_tone == "warning" else "Secondary")
            value.setWordWrap(True)
            value.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            value.setToolTip(text)
            value.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            self.system_grid.addWidget(label, row_index, 0)
            self.system_grid.addWidget(value, row_index, 1)

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.btn_add.setIcon(icons.icon("add", "#FFFFFF", 16))
        self.btn_open_dir.setIcon(icons.icon("folder", tokens.text_secondary, 16))
        for button in (self.btn_tasks, self.btn_history, self.btn_logs):
            button.setIcon(icons.icon("arrow-right", tokens.text_muted, 14))
            button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        for card, tone in (
            (self.metric_monitoring, "accent"),
            (self.metric_live, "warning"),
            (self.metric_recording, "success"),
            (self.metric_today, "info"),
            (self.metric_waiting_start, "warning"),
            (self.metric_recording_error, "danger"),
            (self.metric_postprocess_pending, "info"),
            (self.metric_postprocess_processing, "accent"),
            (self.metric_postprocess_failed, "danger"),
        ):
            card.apply_theme(tokens, tone)
        # 重建动态列表以刷新自绘状态颜色
        self._render_tasks()
        self._render_recent()
        self._render_activity()
        self._update_health()
        self._render_environment()
