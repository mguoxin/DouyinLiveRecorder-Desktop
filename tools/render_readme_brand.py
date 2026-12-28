"""Render the README banner and icon previews from assets/brand/app-icon.svg.

The mark itself is the project's original D-Loop icon (no third-party logo).
Outputs:
    assets/brand/readme-banner-light.png
    assets/brand/readme-banner-dark.png
    assets/brand/icon-on-light.png
    assets/brand/icon-on-dark.png
Run:
    python tools/render_readme_brand.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SVG = ROOT / "assets" / "brand" / "app-icon.svg"
OUT = ROOT / "assets" / "brand"

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def pick_font(candidates: list[str], fallback: str = "Segoe UI") -> str:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return name
    return fallback


def draw_banner(renderer: QSvgRenderer, path: Path, dark: bool, latin: str, cjk: str) -> None:
    w, h = 1280, 280
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    if dark:
        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor("#0C1118"))
        bg.setColorAt(0.55, QColor("#0F1724"))
        bg.setColorAt(1.0, QColor("#10213C"))
        title_color, sub_color, meta_color = QColor("#F4F8FF"), QColor("#B3C2D7"), QColor("#8499B4")
        card_color, card_border = QColor("#101A2A"), QColor("#24344C")
    else:
        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor("#FFFFFF"))
        bg.setColorAt(0.55, QColor("#F5F9FF"))
        bg.setColorAt(1.0, QColor("#E7F0FF"))
        title_color, sub_color, meta_color = QColor("#0B1526"), QColor("#40536E"), QColor("#6C7F99")
        card_color, card_border = QColor("#FFFFFF"), QColor("#D9E4F2")

    p.fillRect(0, 0, w, h, bg)

    # Soft oversized watermark of the D-Loop mark on the right; decorative only.
    p.save()
    p.setOpacity(0.07 if not dark else 0.09)
    renderer.render(p, QRectF(890, -90, 500, 500))
    p.restore()

    # Icon card
    icon_card = QRectF(64, 70, 140, 140)
    p.setPen(QPen(card_border, 1.5))
    p.setBrush(card_color)
    p.drawRoundedRect(icon_card, 30, 30)
    renderer.render(p, QRectF(84, 90, 100, 100))

    tx = 238.0
    title_font = QFont(latin)
    title_font.setPixelSize(56)
    title_font.setWeight(QFont.Weight.DemiBold)
    title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.8)
    p.setFont(title_font)
    p.setPen(title_color)
    p.drawText(QPointF(tx, 122), "DouyinLiveRecorder")
    title_w = QFontMetricsF(title_font).horizontalAdvance("DouyinLiveRecorder")

    # Version pill next to title
    pill_font = QFont(cjk)
    pill_font.setPixelSize(20)
    pill_font.setWeight(QFont.Weight.DemiBold)
    version = (ROOT / "VERSION.txt").read_text(encoding="utf-8").strip()
    pill_text = f"v{version} 正式版"
    pill_w = QFontMetricsF(pill_font).horizontalAdvance(pill_text) + 34
    pill_rect = QRectF(tx + title_w + 26, 76, pill_w, 40)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2563EB"))
    p.drawRoundedRect(pill_rect, 20, 20)
    p.setFont(pill_font)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, pill_text)

    sub_font = QFont(cjk)
    sub_font.setPixelSize(27)
    sub_font.setWeight(QFont.Weight.Medium)
    p.setFont(sub_font)
    p.setPen(sub_color)
    p.drawText(QPointF(tx, 178), "抖音直播监控与录制桌面工具")

    meta_font = QFont(cjk)
    meta_font.setPixelSize(19)
    meta_font.setWeight(QFont.Weight.Normal)
    p.setFont(meta_font)
    p.setPen(meta_color)
    p.drawText(QPointF(tx, 228), "多主播监控 · 自动录制 · 无损封装 · 录制历史")
    meta2 = "Windows 10 / 11 x64 · 免安装便携版 · 内置 FFmpeg"
    meta2_w = QFontMetricsF(meta_font).horizontalAdvance(meta2)
    p.drawText(QPointF(max(tx + 430, 1250 - meta2_w), 228), meta2)

    # Thin bottom accent line, restrained.
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2563EB") if not dark else QColor("#4F93FF"))
    p.drawRoundedRect(QRectF(64, 252, 58, 4), 2, 2)
    p.end()
    img.save(str(path), "PNG")
    print(f"saved {path.relative_to(ROOT)} {w}x{h} {path.stat().st_size}B title_w={title_w:.1f} pill_w={pill_w:.1f}")


def draw_icon_preview(renderer: QSvgRenderer, path: Path, dark: bool) -> None:
    size = 320
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    bg = QColor("#0F1724") if dark else QColor("#F4F8FF")
    border = QColor("#26384F") if dark else QColor("#D9E4F2")
    p.setPen(QPen(border, 2))
    p.setBrush(bg)
    p.drawRoundedRect(QRectF(10, 10, 300, 300), 64, 64)
    renderer.render(p, QRectF(58, 58, 204, 204))
    p.end()
    img.save(str(path), "PNG")
    print(f"saved {path.relative_to(ROOT)} {size}x{size} {path.stat().st_size}B")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    if not SVG.is_file():
        print(f"missing SVG: {SVG}")
        return 1
    renderer = QSvgRenderer(str(SVG))
    if not renderer.isValid():
        print("invalid SVG")
        return 1
    latin = pick_font(["Segoe UI", "Microsoft YaHei UI", "Arial"])
    cjk = pick_font(["Microsoft YaHei UI", "Microsoft YaHei", "SimHei"], fallback="Segoe UI")
    print("fonts:", latin, "/", cjk)
    OUT.mkdir(parents=True, exist_ok=True)
    draw_banner(renderer, OUT / "readme-banner-light.png", False, latin, cjk)
    draw_banner(renderer, OUT / "readme-banner-dark.png", True, latin, cjk)
    draw_icon_preview(renderer, OUT / "icon-on-light.png", False)
    draw_icon_preview(renderer, OUT / "icon-on-dark.png", True)
    _ = app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())