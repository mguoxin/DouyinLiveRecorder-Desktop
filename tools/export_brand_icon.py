"""从透明 SVG 源文件导出品牌图标 PNG / Windows ICO / 预览图。

用法：
    python tools/export_brand_icon.py

产物：
    assets/brand/png/app-icon-{16..1024}.png  （真实 RGBA 透明）
    assets/brand/app-icon.ico                 （9 个独立尺寸帧）
    build/assets/app.ico                      （打包 EXE/窗口图标）
    build/assets/app.svg                      （同步源文件）
    assets/brand/icon-preview.png             （浅色/深色/多尺寸预览）
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_SVG = ROOT / "assets" / "brand" / "app-icon.svg"
PNG_DIR = ROOT / "assets" / "brand" / "png"
ICO_PATH = ROOT / "assets" / "brand" / "app-icon.ico"
PREVIEW_PATH = ROOT / "assets" / "brand" / "icon-preview.png"
BUILD_ASSETS = ROOT / "build" / "assets"

PNG_SIZES = (1024, 512, 256, 128, 64, 48, 40, 32, 24, 20, 16)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

# 预览图需要系统字体；Windows 上使用原生平台，其他平台退回 offscreen。
os.environ.setdefault(
    "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
)

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def render_qimage(renderer: QSvgRenderer, size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data: QByteArray = buffer.data()
    return bytes(data)


def write_ico(path: Path, frames: list[tuple[int, bytes]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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
    with path.open("wb") as handle:
        handle.write(header)
        handle.write(directory)
        for _size, data in frames:
            handle.write(data)


def build_preview(renderer: QSvgRenderer, target: Path) -> None:
    width, height = 1080, 760
    sheet = QImage(width, height, QImage.Format.Format_ARGB32)
    sheet.fill(QColor("#F4F6FA"))
    painter = QPainter(sheet)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.fillRect(0, 0, width, height // 2, QColor("#F4F6FA"))
    painter.fillRect(0, height // 2, width, height // 2, QColor("#0F141B"))
    title_font = QFont("Microsoft YaHei UI")
    title_font.setPixelSize(18)
    title_font.setWeight(QFont.Weight.DemiBold)
    painter.setFont(title_font)
    painter.setPen(QColor("#0F172A"))
    painter.drawText(34, 42, "D-Loop Brand Icon · Light Background")
    painter.setPen(QColor("#E6EDF7"))
    painter.drawText(34, height // 2 + 42, "D-Loop Brand Icon · Dark Background")

    hero_sizes = (256, 128, 64)
    x = 36
    for background_y, label_color in ((0, "#0F172A"), (height // 2, "#E6EDF7")):
        x = 36
        for size in hero_sizes:
            image = render_qimage(renderer, size)
            painter.drawImage(x, background_y + 68, image)
            caption_font = QFont("Microsoft YaHei UI")
            caption_font.setPixelSize(12)
            painter.setFont(caption_font)
            painter.setPen(QColor(label_color))
            painter.drawText(
                x,
                background_y + 68 + size + 22,
                f"{size} × {size}",
            )
            x += size + 44
        # 右侧展示 16..64 实际尺寸并排
        row_x = width - 470
        for size in (64, 48, 40, 32, 24, 20, 16):
            image = render_qimage(renderer, size)
            painter.drawImage(row_x, background_y + 152 - size // 2, image)
            row_x += max(size, 18) + 22
        painter.setPen(QColor(label_color))
        caption_font = QFont("Microsoft YaHei UI")
        caption_font.setPixelSize(12)
        painter.setFont(caption_font)
        painter.drawText(width - 470, background_y + 212, "Actual size: 64 / 48 / 40 / 32 / 24 / 20 / 16 px")
    painter.end()
    sheet.save(str(target), "PNG")


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    if not SRC_SVG.is_file():
        print(f"未找到 SVG 源文件: {SRC_SVG}")
        return 1
    renderer = QSvgRenderer(str(SRC_SVG))
    if not renderer.isValid():
        print("SVG 渲染器初始化失败")
        return 1
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    for size in PNG_SIZES:
        image = render_qimage(renderer, size)
        path = PNG_DIR / f"app-icon-{size}.png"
        image.save(str(path), "PNG")
    frames: list[tuple[int, bytes]] = []
    for size in ICO_SIZES:
        frames.append((size, png_bytes(render_qimage(renderer, size))))
    write_ico(ICO_PATH, frames)
    BUILD_ASSETS.mkdir(parents=True, exist_ok=True)
    write_ico(BUILD_ASSETS / "app.ico", frames)
    (BUILD_ASSETS / "app.svg").write_text(
        SRC_SVG.read_text(encoding="utf-8"), encoding="utf-8"
    )
    build_preview(renderer, PREVIEW_PATH)
    # 输出透明与镂空自检
    image = render_qimage(renderer, 256)
    corner_alpha = image.pixelColor(0, 0).alpha()
    hole_alpha = image.pixelColor(100, 128).alpha()
    core_alpha = image.pixelColor(242, 256).alpha()
    ring_alpha = image.pixelColor(136, 256).alpha()
    print(
        f"SVG={SRC_SVG}\nPNG={len(PNG_SIZES)} ICO_FRAMES={len(ICO_SIZES)}\n"
        f"corner_alpha={corner_alpha} hole_alpha={hole_alpha} "
        f"core_alpha={core_alpha} ring_alpha={ring_alpha}\n"
        f"preview={PREVIEW_PATH}"
    )
    _ = app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
