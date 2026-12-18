"""DouyinLiveRecorder 原创图标体系（QPainter 矢量绘制）。

设计规范：
- 20×20 画布、1.6px 圆头线条、2..18 安全区，确保 16px 下仍清晰。
- 单色描边图标跟随主题令牌着色，悬停/选中/禁用由调用方分状态生成。
- 主图标为 D-Loop 原创品牌标识：透明轮廓的蓝色 D 形直播回环、
  真实镂空的内部孔洞与青色播放楔形；无方形底板，不复制任何第三方品牌形象。
"""
from __future__ import annotations

import math
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)

_CACHE: dict[tuple[str, str, int], QPixmap] = {}

BRAND_TOP = "#4FA8FF"
BRAND_MID = "#2563EB"
BRAND_BOTTOM = "#1D4FD7"
BRAND_CORE_TOP = "#7DE8FF"
BRAND_CORE_BOTTOM = "#0EA5E9"
BRAND_DEEP = "#0B2A66"


def _render(name: str, color: str, size: int, scale: int = 2) -> QPixmap:
    key = (name, color, size * 100 + scale)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(float(scale))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(size / 20.0, size / 20.0)
    _draw(painter, name, QColor(color))
    painter.end()
    _CACHE[key] = pixmap
    return pixmap


def _pen(color: QColor, width: float = 1.6) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _polyline(painter: QPainter, points: list[tuple[float, float]]) -> None:
    painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))


def _rounded(painter: QPainter, x: float, y: float, w: float, h: float, r: float) -> None:
    painter.drawRoundedRect(QRectF(x, y, w, h), r, r)


def _draw(painter: QPainter, name: str, color: QColor) -> None:
    painter.setPen(_pen(color))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name in ("rooms", "monitor"):
        _rounded(painter, 2.4, 4.2, 15.2, 11.8, 2.6)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(
            QPolygonF([QPointF(8.4, 7.3), QPointF(13.1, 10.0), QPointF(8.4, 12.7)])
        )
    elif name in ("history", "clock"):
        painter.drawArc(QRectF(3.0, 3.0, 14.0, 14.0), 40 * 16, 300 * 16)
        painter.drawLine(QPointF(10.0, 6.2), QPointF(10.0, 10.2))
        painter.drawLine(QPointF(10.0, 10.2), QPointF(12.9, 11.9))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(
            QPolygonF([QPointF(15.8, 2.5), QPointF(17.6, 6.2), QPointF(14.0, 6.6)])
        )
    elif name in ("library", "folder"):
        path = QPainterPath()
        path.moveTo(2.6, 6.4)
        path.lineTo(7.6, 6.4)
        path.lineTo(9.2, 8.2)
        path.lineTo(17.4, 8.2)
        path.lineTo(17.4, 15.4)
        path.lineTo(2.6, 15.4)
        path.closeSubpath()
        painter.drawPath(path)
    elif name in ("folder-open",):
        path = QPainterPath()
        path.moveTo(2.6, 6.4)
        path.lineTo(7.6, 6.4)
        path.lineTo(9.2, 8.2)
        path.lineTo(17.4, 8.2)
        path.lineTo(17.4, 15.4)
        path.lineTo(2.6, 15.4)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(2.6, 11.0), QPointF(17.4, 11.0))
    elif name in ("automation", "shield"):
        _polyline(
            painter,
            [
                (10.0, 2.8),
                (16.2, 5.4),
                (16.2, 9.9),
                (10.0, 17.2),
                (3.8, 9.9),
                (3.8, 5.4),
                (10.0, 2.8),
            ],
        )
        painter.drawLine(QPointF(10.0, 7.2), QPointF(10.0, 11.4))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(10.0, 13.7), 1.05, 1.05)
    elif name in ("stats", "chart"):
        painter.drawLine(QPointF(3.0, 16.6), QPointF(17.0, 16.6))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(4.2, 10.4, 2.8, 5.0), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(8.6, 6.6, 2.8, 8.8), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(13.0, 3.4, 2.8, 12.0), 1.0, 1.0)
    elif name in ("logs", "terminal"):
        _rounded(painter, 2.4, 3.6, 15.2, 12.8, 2.4)
        _polyline(painter, [(6.0, 7.6), (8.4, 10.0), (6.0, 12.4)])
        painter.drawLine(QPointF(10.6, 12.5), QPointF(13.8, 12.5))
    elif name == "settings":
        for y, knob_x in ((6.0, 12.9), (10.0, 7.3), (14.0, 12.2)):
            painter.drawLine(QPointF(3.2, y), QPointF(16.8, y))
            painter.setBrush(color)
            painter.drawEllipse(QPointF(knob_x, y), 1.7, 1.7)
            painter.setBrush(Qt.BrushStyle.NoBrush)
    elif name == "home":
        _polyline(painter, [(3.2, 9.6), (10.0, 3.4), (16.8, 9.6)])
        _polyline(painter, [(5.0, 8.6), (5.0, 16.4), (15.0, 16.4), (15.0, 8.6)])
        painter.drawLine(QPointF(8.6, 16.4), QPointF(8.6, 12.0))
        painter.drawLine(QPointF(8.6, 12.0), QPointF(11.4, 12.0))
        painter.drawLine(QPointF(11.4, 12.0), QPointF(11.4, 16.4))
    elif name in ("add", "plus"):
        painter.drawLine(QPointF(10.0, 4.2), QPointF(10.0, 15.8))
        painter.drawLine(QPointF(4.2, 10.0), QPointF(15.8, 10.0))
    elif name == "edit":
        painter.drawLine(QPointF(4.4, 15.6), QPointF(14.8, 5.2))
        painter.drawLine(QPointF(12.9, 3.4), QPointF(16.6, 7.1))
        painter.drawLine(QPointF(4.4, 15.6), QPointF(4.1, 12.9))
        painter.drawLine(QPointF(4.4, 15.6), QPointF(7.1, 15.3))
    elif name in ("delete", "trash"):
        painter.drawLine(QPointF(3.6, 6.0), QPointF(16.4, 6.0))
        painter.drawLine(QPointF(8.0, 3.7), QPointF(12.0, 3.7))
        _polyline(
            painter,
            [
                (5.2, 6.0),
                (6.2, 16.5),
                (13.8, 16.5),
                (14.8, 6.0),
            ],
        )
        painter.drawLine(QPointF(8.5, 9.0), QPointF(8.9, 13.6))
        painter.drawLine(QPointF(11.5, 9.0), QPointF(11.1, 13.6))
    elif name == "play":
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(
            QPolygonF([QPointF(6.6, 4.2), QPointF(16.0, 10.0), QPointF(6.6, 15.8)])
        )
    elif name == "stop":
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(5.4, 5.4, 9.2, 9.2), 1.8, 1.8)
    elif name == "record":
        painter.drawEllipse(QRectF(3.2, 3.2, 13.6, 13.6))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(7.2, 7.2, 5.6, 5.6))
    elif name == "refresh":
        painter.drawArc(QRectF(4.0, 4.0, 12.0, 12.0), 55 * 16, 280 * 16)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(
            QPolygonF([QPointF(12.4, 1.9), QPointF(17.6, 5.6), QPointF(11.9, 8.2)])
        )
    elif name == "external":
        _polyline(
            painter,
            [
                (9.2, 5.0),
                (4.2, 5.0),
                (4.2, 15.6),
                (14.8, 15.6),
                (14.8, 10.8),
            ],
        )
        painter.drawLine(QPointF(11.0, 4.6), QPointF(15.8, 4.6))
        painter.drawLine(QPointF(15.8, 4.6), QPointF(15.8, 9.4))
        painter.drawLine(QPointF(10.2, 10.2), QPointF(15.8, 4.6))
    elif name == "empty-room":
        painter.setPen(_pen(color, 1.4))
        painter.drawRoundedRect(QRectF(1.9, 5.0, 16.2, 10.4), 2.4, 2.4)
        painter.drawEllipse(QRectF(7.8, 7.8, 4.4, 4.4))
    elif name == "search":
        painter.drawEllipse(QRectF(3.4, 3.4, 10.4, 10.4))
        painter.drawLine(QPointF(13.0, 13.0), QPointF(16.8, 16.8))
    elif name in ("success", "check"):
        _polyline(painter, [(4.0, 10.4), (8.4, 14.6), (16.2, 5.6)])
    elif name in ("warning", "alert"):
        _polyline(painter, [(10.0, 3.2), (17.2, 16.2), (2.8, 16.2), (10.0, 3.2)])
        painter.drawLine(QPointF(10.0, 7.6), QPointF(10.0, 11.6))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(10.0, 13.9), 1.0, 1.0)
    elif name in ("error", "close"):
        painter.drawLine(QPointF(5.4, 5.4), QPointF(14.6, 14.6))
        painter.drawLine(QPointF(14.6, 5.4), QPointF(5.4, 14.6))
    elif name == "minimize":
        painter.drawLine(QPointF(5.0, 12.4), QPointF(15.0, 12.4))
    elif name in ("wait", "hourglass"):
        painter.drawArc(QRectF(5.0, 3.2, 10.0, 13.6), 90 * 16, -180 * 16)
        painter.drawArc(QRectF(5.0, 3.2, 10.0, 13.6), 90 * 16, 180 * 16)
        painter.drawLine(QPointF(5.0, 3.2), QPointF(15.0, 3.2))
        painter.drawLine(QPointF(5.0, 16.8), QPointF(15.0, 16.8))
    elif name in ("network", "proxy", "cloud"):
        painter.drawArc(QRectF(2.8, 3.2, 8.0, 8.0), 0, 360 * 16)
        painter.drawArc(QRectF(9.2, 8.8, 8.0, 8.0), 0, 360 * 16)
        painter.drawLine(QPointF(6.8, 7.2), QPointF(13.2, 12.8))
    elif name == "sun":
        painter.drawEllipse(QRectF(6.4, 6.4, 7.2, 7.2))
        for start, end in (
            ((10.0, 2.2), (10.0, 4.2)),
            ((10.0, 15.8), (10.0, 17.8)),
            ((2.2, 10.0), (4.2, 10.0)),
            ((15.8, 10.0), (17.8, 10.0)),
            ((4.5, 4.5), (5.9, 5.9)),
            ((14.1, 14.1), (15.5, 15.5)),
            ((15.5, 4.5), (14.1, 5.9)),
            ((5.9, 14.1), (4.5, 15.5)),
        ):
            painter.drawLine(QPointF(*start), QPointF(*end))
    elif name == "moon":
        path = QPainterPath()
        path.moveTo(11.4, 3.0)
        path.cubicTo(6.2, 3.6, 3.6, 8.0, 5.4, 12.4)
        path.cubicTo(6.8, 15.8, 10.4, 17.2, 14.4, 16.2)
        path.cubicTo(10.6, 15.0, 8.2, 11.0, 9.2, 7.2)
        path.cubicTo(9.6, 5.4, 10.4, 4.0, 11.4, 3.0)
        painter.drawPath(path)
    elif name == "system":
        _rounded(painter, 2.6, 3.8, 14.8, 10.0, 1.8)
        painter.drawLine(QPointF(7.0, 17.0), QPointF(13.0, 17.0))
        painter.drawLine(QPointF(10.0, 13.8), QPointF(10.0, 17.0))
    elif name == "tray":
        _rounded(painter, 2.6, 4.6, 14.8, 11.0, 2.2)
        painter.drawLine(QPointF(2.6, 12.2), QPointF(17.4, 12.2))
        painter.drawLine(QPointF(8.0, 12.2), QPointF(8.0, 15.6))
        painter.drawLine(QPointF(12.0, 12.2), QPointF(12.0, 15.6))
    elif name == "info":
        painter.drawEllipse(QRectF(3.2, 3.2, 13.6, 13.6))
        painter.drawLine(QPointF(10.0, 8.8), QPointF(10.0, 13.8))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(10.0, 6.4), 1.0, 1.0)
    elif name == "file":
        path = QPainterPath()
        path.moveTo(4.6, 2.8)
        path.lineTo(11.6, 2.8)
        path.lineTo(15.4, 6.6)
        path.lineTo(15.4, 17.2)
        path.lineTo(4.6, 17.2)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(11.4, 3.0), QPointF(11.4, 6.8))
        painter.drawLine(QPointF(11.4, 6.8), QPointF(15.2, 6.8))
    elif name == "copy":
        _rounded(painter, 6.4, 6.4, 10.2, 10.2, 2.0)
        _polyline(painter, [(13.6, 6.4), (13.6, 3.4), (3.4, 3.4), (3.4, 13.6), (6.4, 13.6)])
    elif name == "disk":
        painter.drawEllipse(QRectF(3.0, 3.0, 14.0, 14.0))
        painter.drawEllipse(QRectF(7.2, 7.2, 5.6, 5.6))
        painter.drawLine(QPointF(10.0, 3.0), QPointF(10.0, 7.2))
    elif name == "arrow-right":
        painter.drawLine(QPointF(3.6, 10.0), QPointF(16.0, 10.0))
        _polyline(painter, [(11.4, 5.4), (16.0, 10.0), (11.4, 14.6)])
    elif name == "chevron-down":
        _polyline(painter, [(5.4, 8.0), (10.0, 12.6), (14.6, 8.0)])
    elif name == "chevron-up":
        _polyline(painter, [(5.4, 12.0), (10.0, 7.4), (14.6, 12.0)])
    elif name == "chevron-left":
        _polyline(painter, [(12.4, 5.4), (7.8, 10.0), (12.4, 14.6)])
    elif name == "chevron-right":
        _polyline(painter, [(7.6, 5.4), (12.2, 10.0), (7.6, 14.6)])
    elif name == "dashboard":
        _rounded(painter, 3.0, 3.0, 5.8, 6.6, 1.4)
        _rounded(painter, 11.2, 3.0, 5.8, 4.2, 1.4)
        _rounded(painter, 3.0, 11.2, 5.8, 5.8, 1.4)
        _rounded(painter, 11.2, 8.8, 5.8, 8.2, 1.4)
    elif name in ("users", "rooms"):
        painter.drawEllipse(QRectF(4.2, 3.4, 5.4, 5.4))
        painter.drawArc(QRectF(2.6, 9.2, 8.8, 8.2), 20 * 16, 140 * 16)
        painter.drawEllipse(QRectF(11.6, 4.4, 4.4, 4.4))
        painter.drawArc(QRectF(11.2, 9.6, 6.6, 6.6), 10 * 16, 120 * 16)
    elif name == "panel-left":
        _rounded(painter, 2.6, 3.4, 14.8, 13.2, 2.2)
        painter.drawLine(QPointF(7.8, 3.6), QPointF(7.8, 16.4))
    elif name == "panel-right":
        _rounded(painter, 2.6, 3.4, 14.8, 13.2, 2.2)
        painter.drawLine(QPointF(12.2, 3.6), QPointF(12.2, 16.4))
    elif name == "filter":
        _polyline(
            painter,
            [(3.0, 5.0), (17.0, 5.0), (11.6, 10.6), (11.6, 15.6), (8.4, 16.8), (8.4, 10.6), (3.0, 5.0)],
        )
    elif name == "calendar":
        _rounded(painter, 3.0, 4.6, 14.0, 12.4, 2.0)
        painter.drawLine(QPointF(3.0, 8.4), QPointF(17.0, 8.4))
        painter.drawLine(QPointF(6.8, 2.8), QPointF(6.8, 5.4))
        painter.drawLine(QPointF(13.2, 2.8), QPointF(13.2, 5.4))
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        for x, y in ((6.6, 11.4), (10.0, 11.4), (13.4, 11.4), (6.6, 14.0), (10.0, 14.0)):
            painter.drawEllipse(QPointF(x, y), 0.8, 0.8)
    elif name == "sort":
        painter.drawLine(QPointF(7.2, 4.4), QPointF(7.2, 15.6))
        _polyline(painter, [(4.6, 7.0), (7.2, 4.4), (9.8, 7.0)])
        painter.drawLine(QPointF(12.8, 15.6), QPointF(12.8, 4.4))
        _polyline(painter, [(10.2, 13.0), (12.8, 15.6), (15.4, 13.0)])
    elif name == "star":
        points = []
        for index in range(10):
            radius = 7.0 if index % 2 == 0 else 3.1
            angle = -math.pi / 2 + index * math.pi / 5
            points.append(
                QPointF(10.0 + radius * math.cos(angle), 10.0 + radius * math.sin(angle))
            )
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(QPolygonF(points))
    elif name == "pause":
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(5.2, 4.6, 3.2, 10.8), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(11.6, 4.6, 3.2, 10.8), 1.0, 1.0)
    elif name == "database":
        painter.drawEllipse(QRectF(3.4, 3.4, 13.2, 4.6))
        painter.drawLine(QPointF(3.4, 5.7), QPointF(3.4, 14.3))
        painter.drawLine(QPointF(16.6, 5.7), QPointF(16.6, 14.3))
        painter.drawArc(QRectF(3.4, 7.4, 13.2, 4.6), 180 * 16, 180 * 16)
        painter.drawArc(QRectF(3.4, 10.8, 13.2, 4.6), 180 * 16, 180 * 16)
    elif name == "activity":
        _polyline(
            painter,
            [(2.4, 10.6), (6.2, 10.6), (8.2, 5.4), (11.8, 15.0), (13.8, 10.6), (17.6, 10.6)],
        )
    elif name == "sparkles":
        for cx, cy, r in ((8.0, 8.2, 4.2), (14.8, 13.8, 2.6)):
            _polyline(
                painter,
                [(cx, cy - r), (cx + r * 0.34, cy - r * 0.34), (cx + r, cy),
                 (cx + r * 0.34, cy + r * 0.34), (cx, cy + r),
                 (cx - r * 0.34, cy + r * 0.34), (cx - r, cy),
                 (cx - r * 0.34, cy - r * 0.34), (cx, cy - r)],
            )
    elif name == "more":
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        for x in (5.0, 10.0, 15.0):
            painter.drawEllipse(QPointF(x, 10.0), 1.25, 1.25)
    elif name == "list":
        for y in (5.4, 10.0, 14.6):
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(4.6, y), 1.1, 1.1)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(_pen(color))
            painter.drawLine(QPointF(7.6, y), QPointF(16.4, y))
    elif name == "key":
        painter.drawEllipse(QRectF(3.0, 6.2, 6.8, 6.8))
        painter.drawLine(QPointF(9.8, 9.6), QPointF(17.0, 9.6))
        painter.drawLine(QPointF(13.8, 9.6), QPointF(13.8, 12.4))
        painter.drawLine(QPointF(16.6, 9.6), QPointF(16.6, 12.8))
    elif name == "shield-check":
        _polyline(
            painter,
            [(10.0, 2.8), (16.2, 5.4), (16.2, 9.9), (10.0, 17.2), (3.8, 9.9), (3.8, 5.4), (10.0, 2.8)],
        )
        _polyline(painter, [(7.0, 9.9), (9.2, 12.1), (13.2, 7.6)])
    else:
        painter.drawEllipse(QRectF(4.6, 4.6, 10.8, 10.8))


def icon(name: str, color: str, size: int = 18) -> QIcon:
    """单色图标（悬停/选中状态由调用方分别生成）。"""
    result = QIcon()
    result.addPixmap(_render(name, color, size, 1))
    result.addPixmap(_render(name, color, size, 2))
    return result


def stateful_icon(
    name: str,
    normal_color: str,
    active_color: str,
    disabled_color: str,
    size: int = 18,
) -> QIcon:
    """为可选中按钮生成 Off/On/Disabled 三种状态图标。"""
    result = QIcon()
    for scale in (1, 2):
        result.addPixmap(
            _render(name, normal_color, size, scale),
            QIcon.Mode.Normal,
            QIcon.State.Off,
        )
        result.addPixmap(
            _render(name, active_color, size, scale),
            QIcon.Mode.Normal,
            QIcon.State.On,
        )
        result.addPixmap(
            _render(name, active_color, size, scale),
            QIcon.Mode.Active,
            QIcon.State.On,
        )
        result.addPixmap(
            _render(name, disabled_color, size, scale),
            QIcon.Mode.Disabled,
            QIcon.State.Off,
        )
    return result


def _logo_pixmap(size: int, scale: int = 2) -> QPixmap:
    """D-Loop 原创主图标：透明 D 形信号回环 + 镂空中心 + 青色播放楔形。

    与 ``assets/brand/app-icon.svg`` 使用同一几何坐标（512 画布映射到 20 单位）。
    没有完整方形底板，轮廓外与内部孔洞均保持真实透明。
    """
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(float(scale))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(size / 20.0, size / 20.0)
    painter.scale(1.0 / 25.6, 1.0 / 25.6)  # 512 坐标 -> 20 逻辑单位

    ring_gradient = QLinearGradient(112.0, 72.0, 402.0, 438.0)
    ring_gradient.setColorAt(0.0, QColor(BRAND_TOP))
    ring_gradient.setColorAt(0.52, QColor(BRAND_MID))
    ring_gradient.setColorAt(1.0, QColor(BRAND_BOTTOM))
    ring_pen = QPen(ring_gradient, 68.0)
    ring_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    ring_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(ring_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    d_path = QPainterPath()
    d_path.moveTo(232.0, 408.0)
    d_path.lineTo(188.0, 408.0)
    d_path.quadTo(136.0, 408.0, 136.0, 356.0)
    d_path.lineTo(136.0, 156.0)
    d_path.quadTo(136.0, 104.0, 188.0, 104.0)
    d_path.lineTo(232.0, 104.0)
    d_path.cubicTo(316.0, 104.0, 384.0, 172.0, 384.0, 256.0)
    d_path.cubicTo(384.0, 340.0, 316.0, 408.0, 232.0, 408.0)
    d_path.closeSubpath()
    painter.drawPath(d_path)

    core_gradient = QLinearGradient(226.0, 204.0, 318.0, 310.0)
    core_gradient.setColorAt(0.0, QColor(BRAND_CORE_TOP))
    core_gradient.setColorAt(1.0, QColor(BRAND_CORE_BOTTOM))
    core_pen = QPen(core_gradient, 22.0)
    core_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    core_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(core_pen)
    painter.setBrush(core_gradient)
    core_path = QPainterPath()
    core_path.moveTo(226.0, 207.0)
    core_path.lineTo(226.0, 305.0)
    core_path.lineTo(307.0, 256.0)
    core_path.closeSubpath()
    painter.drawPath(core_path)
    painter.end()
    return pixmap


def logo_pixmap(size: int) -> QPixmap:
    """返回指定逻辑尺寸的高清主图标。"""
    return _logo_pixmap(size, 2)


def app_icon() -> QIcon:
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        result.addPixmap(_logo_pixmap(size, 1))
        result.addPixmap(_logo_pixmap(size, 2))
    return result


def _png_bytes(pixmap: QPixmap) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buffer, "PNG")
    data: QByteArray = buffer.data()
    return bytes(data)


def _exact_logo_pixmap(size: int) -> QPixmap:
    """渲染 4 倍超采样后缩放到精确像素尺寸，保证 ICO 帧与目录声明一致。"""
    big = _logo_pixmap(size, 4)
    target = QPixmap(size, size)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawImage(
        QRectF(0, 0, size, size),
        big.toImage().scaled(
            size * 4,
            size * 4,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ),
    )
    painter.end()
    return target


def export_ico(path: str | Path, sizes: tuple[int, ...] = (16, 20, 24, 32, 40, 48, 64, 128, 256)) -> Path:
    """把主图标写成 Windows 多尺寸 ICO（PNG 压缩帧，无需 Pillow）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    frames: list[tuple[int, bytes]] = []
    for size in sizes:
        frames.append((size, _png_bytes(_exact_logo_pixmap(size))))

    header = struct.pack("<HHH", 0, 1, len(frames))
    directory = bytearray()
    offset = 6 + 16 * len(frames)
    for size, data in frames:
        width = 0 if size >= 256 else size
        height = 0 if size >= 256 else size
        directory += struct.pack(
            "<BBBBHHII", width, height, 0, 0, 1, 32, len(data), offset
        )
        offset += len(data)
    with target.open("wb") as handle:
        handle.write(header)
        handle.write(directory)
        for _size, data in frames:
            handle.write(data)
    return target


def pixmap(name: str, color: str, size: int = 40) -> QPixmap:
    return _render(name, color, size, 2)
