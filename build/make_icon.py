"""生成 Windows 图标资源（无需 Pillow）。

用法（项目根目录）：
    .venv\\Scripts\\python.exe build\\make_icon.py

产物：
    build/assets/app.ico            多尺寸 ICO（16/24/32/48/64/128/256）
    build/assets/app-256.png        文档与商店素材用 PNG
    build/assets/icon-preview.png   各尺寸拼版预览
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from dlrecorder.presentation import icons  # noqa: E402


def main() -> int:
    app = QApplication.instance() or QApplication([])
    assets = ROOT / "build" / "assets"
    icons.export_ico(assets / "app.ico")
    icons.logo_pixmap(256).save(str(assets / "app-256.png"), "PNG")

    sizes = (16, 24, 32, 48, 64, 128, 256)
    gap = 16
    width = sum(sizes) + gap * (len(sizes) + 1)
    height = 256 + gap * 2
    sheet = QPixmap(width, height)
    sheet.fill(QColor("#101827"))
    painter = QPainter(sheet)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    x = gap
    for size in sizes:
        pixmap = icons.logo_pixmap(size)
        painter.drawPixmap(x, (height - size) // 2, pixmap)
        x += size + gap
    painter.end()
    sheet.save(str(assets / "icon-preview.png"), "PNG")
    del app
    print("图标已生成:", assets / "app.ico")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
