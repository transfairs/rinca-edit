"""Render the program icon's PNG sizes and the Windows .ico from the SVGs.

qtedit/resources/app-icon.svg is the icon; app-icon-small.svg is the same
head with a bigger eye, for 32 pixels and less, where the small eye of the
big one disappears. The PNGs (packaging/icons/<size>.png) and the .ico
(packaging/windows/app.ico) are committed, so the package builds need no
SVG renderer; run this again after changing an SVG:

    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/make_icons.py
"""
import os
import struct
import sys

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESOURCES = os.path.join(HERE, "qtedit", "resources")
BIG = os.path.join(RESOURCES, "app-icon.svg")
SMALL = os.path.join(RESOURCES, "app-icon-small.svg")
SMALL_UP_TO = 32
PNG_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def render(size):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(SMALL if size <= SMALL_UP_TO else BIG).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def png_bytes(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data)


def ico_bytes(images):
    """An .ico of PNG entries (Windows Vista and later read those)."""
    header = struct.pack("<HHH", 0, 1, len(images))
    entries = b""
    blobs = b""
    offset = len(header) + 16 * len(images)
    for size, blob in images:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset)
        blobs += blob
        offset += len(blob)
    return header + entries + blobs


def main(out_dir=None):
    out_dir = out_dir or os.path.join(HERE, "packaging")
    icons = os.path.join(out_dir, "icons")
    os.makedirs(icons, exist_ok=True)
    for size in PNG_SIZES:
        render(size).save(os.path.join(icons, f"{size}.png"))
    windows = os.path.join(out_dir, "windows")
    os.makedirs(windows, exist_ok=True)
    with open(os.path.join(windows, "app.ico"), "wb") as f:
        f.write(ico_bytes([(size, png_bytes(render(size))) for size in ICO_SIZES]))
    return out_dir


if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    print(main(sys.argv[1] if len(sys.argv) > 1 else None))
