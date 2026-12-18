"""UI 2.0 通用组件：统一页头、卡片、指标卡、状态徽标、表格胶囊、加载、
Toast 与确认弹窗。所有视觉颜色来自主题令牌，不写死颜色。
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    QTimer,
    Qt,
)
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .theme import (
    LAYOUT,
    LIGHT,
    TYPE,
    ThemeTokens,
    app_is_dark,
    apply_title_bar,
)

# 表格单元格附加数据角色：胶囊语调（success/warning/danger/info/accent/neutral）
PILL_TONE_ROLE = int(Qt.ItemDataRole.UserRole) + 30
PILL_LABEL_ROLE = int(Qt.ItemDataRole.UserRole) + 31

_TONE_MAP = {
    "success": lambda t: (t.success, t.success_soft),
    "warning": lambda t: (t.warning, t.warning_soft),
    "danger": lambda t: (t.danger, t.danger_soft),
    "info": lambda t: (t.info, t.info_soft),
    "accent": lambda t: (t.accent_fg, t.accent_soft),
    "neutral": lambda t: (t.text_secondary, t.surface_alt),
    "muted": lambda t: (t.text_muted, t.surface_alt),
}


def tone_colors(tokens: ThemeTokens, tone: str) -> tuple[str, str]:
    """返回 (前景色, 柔和底色)。未知语调回退为中性。"""
    resolver = _TONE_MAP.get(tone, _TONE_MAP["neutral"])
    return resolver(tokens)


def repolish(widget: QWidget) -> None:
    """动态属性变化后刷新 QSS。"""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class ThemedDialog(QDialog):
    """显示时同步原生标题栏深浅色，并可选淡入。"""

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        apply_title_bar(self, app_is_dark())
        from .motion import fade_in

        fade_in(self, 120)


class PageHeader(QFrame):
    """统一页面头：eyebrow + 标题 + 说明 + 右侧操作区。"""

    def __init__(
        self,
        title: str,
        subtitle: str,
        actions: Optional[Iterable[QWidget]] = None,
        eyebrow: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PageHeader")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(3)
        if eyebrow:
            eyebrow_label = QLabel(eyebrow.upper())
            eyebrow_label.setObjectName("PageEyebrow")
            title_box.addWidget(eyebrow_label)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PageTitle")
        title_box.addWidget(self.title_label)
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("PageSubtitle")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        title_box.addWidget(self.subtitle_label)
        layout.addLayout(title_box, 1)

        self.action_layout = QHBoxLayout()
        self.action_layout.setContentsMargins(0, 0, 0, 0)
        self.action_layout.setSpacing(8)
        self.action_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        for action in actions or ():
            self.action_layout.addWidget(action)
        layout.addLayout(self.action_layout, 0)


class SectionCard(QFrame):
    """带可选标题区的统一卡片容器。"""

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        actions: Optional[Iterable[QWidget]] = None,
        *,
        flush: bool = False,
        margins: Optional[tuple[int, int, int, int]] = None,
        spacing: int = 12,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SectionCard")
        self._flush = flush
        outer = QVBoxLayout(self)
        if flush:
            outer.setContentsMargins(1, 1, 1, 1)
            outer.setSpacing(0)
        else:
            outer.setContentsMargins(*(margins or (16, 14, 16, 14)))
            outer.setSpacing(spacing)

        self.header_title: Optional[QLabel] = None
        self.header_subtitle: Optional[QLabel] = None
        if title or subtitle or actions:
            header_host = QWidget()
            header_layout = QHBoxLayout(header_host)
            if flush:
                header_layout.setContentsMargins(16, 12, 16, 10)
            else:
                header_layout.setContentsMargins(0, 0, 0, 0)
            header_layout.setSpacing(8)
            text_box = QVBoxLayout()
            text_box.setContentsMargins(0, 0, 0, 0)
            text_box.setSpacing(2)
            if title:
                self.header_title = QLabel(title)
                self.header_title.setObjectName("CardTitle")
                text_box.addWidget(self.header_title)
            if subtitle:
                self.header_subtitle = QLabel(subtitle)
                self.header_subtitle.setObjectName("CardSubtitle")
                self.header_subtitle.setWordWrap(True)
                text_box.addWidget(self.header_subtitle)
            header_layout.addLayout(text_box, 1)
            for action in actions or ():
                header_layout.addWidget(action, 0, Qt.AlignmentFlag.AlignTop)
            outer.addWidget(header_host)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(spacing)
        outer.addLayout(self.body, 1)
        self.outer = outer

    def add_widget(self, widget: QWidget, stretch: int = 0) -> None:
        self.body.addWidget(widget, stretch)

    def add_layout(self, layout, stretch: int = 0) -> None:
        self.body.addLayout(layout, stretch)


class StatCard(QFrame):
    """指标卡：标题、图标、数值与说明。"""

    def __init__(
        self,
        title: str,
        hint: str,
        icon_name: str,
        tone: str = "accent",
        parent: Optional[QWidget] = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setProperty("MetricCard", True)
        self.setProperty("compact", bool(compact))
        self.setObjectName("MetricCard")
        self.setMinimumHeight(78 if compact else 92)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        if compact:
            layout.setContentsMargins(14, 10, 14, 9)
            layout.setSpacing(2)
        else:
            layout.setContentsMargins(16, 13, 16, 13)
            layout.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.title_label = QLabel(title)
        self.title_label.setProperty("MetricTitle", True)
        top.addWidget(self.title_label, 1)
        self.icon_label = QLabel()
        self.icon_label.setProperty("MetricIcon", tone)
        self.icon_label.setFixedSize(18, 18)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(top)

        self.value_label = QLabel("0")
        self.value_label.setProperty("MetricValue", True)
        if compact:
            self.value_label.setProperty("CompactValue", True)
        layout.addWidget(self.value_label)

        self.hint_label = QLabel(hint)
        self.hint_label.setProperty("MetricHint", True)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        self._icon_name = icon_name
        self.set_tone(tone)

    def set_value(self, value: str) -> None:
        if self.value_label.text() != value:
            self.value_label.setText(value)

    def set_hint(self, hint: str) -> None:
        if self.hint_label.text() != hint:
            self.hint_label.setText(hint)

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self.icon_label.setProperty("MetricIcon", tone)
        repolish(self.icon_label)

    def apply_theme(self, tokens: ThemeTokens, tone: Optional[str] = None) -> None:
        active_tone = tone or getattr(self, "_tone", "accent")
        color = {
            "accent": tokens.accent_fg,
            "success": tokens.success,
            "warning": tokens.warning,
            "info": tokens.info,
            "danger": tokens.danger,
        }.get(active_tone, tokens.text_secondary)
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, color, 17))


class StatusBadge(QLabel):
    """页内状态标签：柔和底色 + 圆点 + 文案。"""

    def __init__(
        self,
        text: str = "",
        tone: str = "neutral",
        *,
        dot: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Badge")
        self._dot = dot
        self._raw_text = ""
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_badge(text, tone)

    def set_badge(self, text: str, tone: str = "neutral") -> None:
        self._raw_text = text
        self.setProperty("tone", tone)
        self.setText(f"●  {text}" if (self._dot and text) else text)
        repolish(self)

    def text_only(self) -> str:
        return self._raw_text


class StatusPillDelegate(QStyledItemDelegate):
    """表格状态列：绘制与页内徽标一致的胶囊，保留原始单元格文本。"""

    def __init__(
        self,
        *,
        default_tone: str = "neutral",
        tone_resolver: Optional[Callable[[str], str]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._tokens: ThemeTokens = LIGHT
        self._default_tone = default_tone
        self._tone_resolver = tone_resolver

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

        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        if not text or text in ("—", "--"):
            painter.setPen(QColor(tokens.text_muted))
            painter.drawText(
                rect.adjusted(12, 0, -12, 0),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                text,
            )
            painter.restore()
            return

        tone = index.data(PILL_TONE_ROLE)
        if not tone:
            tone = (
                self._tone_resolver(text)
                if self._tone_resolver is not None
                else self._default_tone
            )
        foreground, soft = tone_colors(tokens, str(tone))

        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(max(11, TYPE.CAPTION))
        metrics = option.fontMetrics
        width = metrics.horizontalAdvance(text) + 36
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
        painter.setFont(font)
        painter.setPen(QColor(foreground))
        painter.drawText(
            QRectF(pill.left() + 19, pill.top(), pill.width() - 23, pill.height()),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            text,
        )
        painter.restore()


class Spinner(QWidget):
    """轻量加载指示器（12 段渐隐圆弧），仅加载时启动定时器。"""

    def __init__(self, size: int = 18, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self._angle = 0
        self._tokens: ThemeTokens = LIGHT
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._advance)
        self.hide()

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.update()

    def start(self) -> None:
        self.show()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _advance(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self._tokens
        rect = QRectF(2.5, 2.5, self.width() - 5, self.height() - 5)
        painter.setPen(QPen(QColor(tokens.border), 2.0))
        painter.drawArc(rect, 0, 360 * 16)
        pen = QPen(QColor(tokens.accent), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, -self._angle * 16, 100 * 16)


class Toast(QFrame):
    """窗口内浮层提示：右下角显示，不拦截鼠标。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 16, 10)
        layout.setSpacing(9)
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(18, 18)
        layout.addWidget(self.icon_label)
        self.text_label = QLabel("")
        self.text_label.setObjectName("ToastText")
        self.text_label.setWordWrap(True)
        layout.addWidget(self.text_label, 1)
        self.setMaximumWidth(460)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._fade: Optional[QPropertyAnimation] = None
        self._tokens: ThemeTokens = LIGHT

    def set_theme_tokens(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens

    def show_message(self, text: str, tone: str = "success", timeout_ms: int = 2600) -> None:
        tokens = self._tokens
        color, _soft = tone_colors(tokens, tone)
        icon_name = {
            "success": "success",
            "warning": "warning",
            "danger": "error",
            "info": "info",
        }.get(tone, "info")
        self.icon_label.setPixmap(icons.pixmap(icon_name, color, 17))
        self.text_label.setText(text)
        self.setProperty("tone", tone)
        self.adjustSize()
        # 最大宽度下重新计算高度
        self.setFixedWidth(min(460, max(220, self.sizeHint().width())))
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        from .motion import fade_in, motion_enabled

        if motion_enabled():
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(0.0)
            self.setGraphicsEffect(effect)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setDuration(140)
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            animation.finished.connect(lambda: self.setGraphicsEffect(None))
            animation.start()
            self._fade = animation
        self._timer.start(max(800, int(timeout_ms)))

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        margin = 22
        x = max(margin, parent.width() - self.width() - margin)
        y = max(margin, parent.height() - self.height() - 46)
        self.move(QPoint(x, y))

    def _fade_out(self) -> None:
        from .motion import motion_enabled

        if not motion_enabled() or not self.isVisible():
            self.hide()
            return
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(1.0)
        self.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(180)
        animation.setStartValue(1.0)
        animation.setEndValue(0.0)
        animation.finished.connect(self.hide)
        animation.start()
        self._fade = animation


class ConfirmDialog(ThemedDialog):
    """统一确认/提示弹窗：标题、正文、补充说明与右对齐按钮。"""

    def __init__(
        self,
        parent: Optional[QWidget],
        title: str,
        text: str,
        *,
        informative: str = "",
        ok_text: str = "确定",
        cancel_text: str = "取消",
        danger: bool = False,
        tone: str = "question",
        show_cancel: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setMaximumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        icon_label = QLabel()
        icon_label.setFixedSize(34, 34)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tokens = LIGHT if not app_is_dark() else None
        from .theme import DARK

        active = tokens or DARK
        if tone == "danger" or danger:
            icon_name, color = "warning", active.danger
            badge_bg = active.danger_soft
        elif tone == "warning":
            icon_name, color = "warning", active.warning
            badge_bg = active.warning_soft
        elif tone == "info":
            icon_name, color = "info", active.info
            badge_bg = active.info_soft
        else:
            icon_name, color = "info", active.accent_fg
            badge_bg = active.accent_soft
        icon_label.setPixmap(icons.pixmap(icon_name, color, 20))
        icon_label.setStyleSheet(
            f"background:{badge_bg}; border-radius:10px;"
        )
        header.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
        title_label = QLabel(title)
        title_label.setObjectName("DialogTitle")
        title_label.setWordWrap(True)
        header.addWidget(title_label, 1)
        layout.addLayout(header)

        body = QLabel(text)
        body.setObjectName("BodyText")
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(body)

        if informative:
            banner = QFrame()
            banner.setObjectName("DialogBanner")
            banner.setProperty("tone", "danger" if danger else "info")
            banner_layout = QHBoxLayout(banner)
            banner_layout.setContentsMargins(12, 10, 12, 10)
            info_label = QLabel(informative)
            info_label.setWordWrap(True)
            info_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            banner_layout.addWidget(info_label, 1)
            layout.addWidget(banner)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.cancel_button = QPushButton(cancel_text)
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.reject)
        self.ok_button = QPushButton(ok_text)
        self.ok_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ok_button.setProperty("variant", "dangerSolid" if danger else "primary")
        self.ok_button.clicked.connect(self.accept)
        if show_cancel:
            buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        layout.addLayout(buttons)
        self.cancel_button.setDefault(show_cancel)
        self.ok_button.setDefault(not show_cancel)
        if show_cancel:
            self.cancel_button.setFocus()
        else:
            self.ok_button.setFocus()


def show_message_dialog(
    parent: Optional[QWidget],
    title: str,
    text: str,
    *,
    tone: str = "info",
    ok_text: str = "确定",
) -> None:
    dialog = ConfirmDialog(
        parent,
        title,
        text,
        ok_text=ok_text,
        show_cancel=False,
        tone=tone,
        danger=False,
    )
    dialog.exec()


class IconButton(QPushButton):
    """标准图标按钮（32×32，可设 tooltip）。"""

    def __init__(
        self,
        icon_name: str,
        tooltip: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("iconOnly", True)
        self.setFixedSize(32, 32)
        self.setIconSize(QSize(16, 16))
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._icon_name = icon_name

    def apply_theme(self, tokens: ThemeTokens, color: Optional[str] = None) -> None:
        self.setIcon(
            icons.icon(self._icon_name, color or tokens.text_secondary, 16)
        )
