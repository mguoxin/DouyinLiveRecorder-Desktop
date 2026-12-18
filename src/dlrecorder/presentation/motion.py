"""轻量动效工具：克制、可关闭，不阻塞交互。

所有动效仅使用 Qt 属性动画（透明度/宽度），时长 120–180ms。
设置环境变量 ``DLR_REDUCE_MOTION=1`` 可完全关闭动效。
"""
from __future__ import annotations

import os
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QTimer
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

try:
    import shiboken6
except Exception:  # pragma: no cover - 仅在 PySide6 缺失时
    shiboken6 = None  # type: ignore[assignment]


def motion_enabled() -> bool:
    """是否允许播放动效（显式环境变量可关闭）。"""
    value = os.environ.get("DLR_REDUCE_MOTION", "").strip().lower()
    return value not in {"1", "true", "yes", "on"}


def fade_in(
    widget: QWidget,
    duration: int = 160,
    *,
    delay_ms: int = 0,
    start_opacity: float = 0.0,
) -> Optional[QPropertyAnimation]:
    """对控件执行一次淡入；不改变控件可见性与布局尺寸。"""
    if widget is None or not motion_enabled():
        return None
    effect = widget.graphicsEffect()
    if not isinstance(effect, QGraphicsOpacityEffect):
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(start_opacity)
        widget.setGraphicsEffect(effect)
    else:
        effect.setOpacity(start_opacity)

    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(max(60, int(duration)))
    animation.setStartValue(start_opacity)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _cleanup() -> None:
        if shiboken6 is not None and not shiboken6.isValid(widget):
            return
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)

    animation.finished.connect(_cleanup)
    widget._dlr_fade_animation = animation  # type: ignore[attr-defined]
    widget._dlr_fade_cleanup = _cleanup  # type: ignore[attr-defined]
    if delay_ms > 0:
        QTimer.singleShot(max(0, int(delay_ms)), animation.start)
    else:
        animation.start()
    return animation


def animate_value(
    start: float,
    end: float,
    on_value: Callable[[float], None],
    *,
    duration: int = 150,
    parent: Optional[QWidget] = None,
) -> None:
    """以 OutCubic 缓动把数值变化回调给调用方（用于布局宽度过渡）。"""

    if not motion_enabled() or abs(end - start) < 0.5:
        on_value(end)
        return
    from PySide6.QtCore import QVariantAnimation

    animation = QVariantAnimation(parent)
    animation.setDuration(max(60, int(duration)))
    animation.setStartValue(float(start))
    animation.setEndValue(float(end))
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    animation.valueChanged.connect(lambda value: on_value(float(value)))
    animation.finished.connect(lambda: on_value(float(end)))
    if parent is not None:
        parent._dlr_width_animation = animation  # type: ignore[attr-defined]
    animation.start()
