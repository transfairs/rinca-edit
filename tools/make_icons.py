"""Render the program icon's PNG sizes and the Windows .ico from the SVGs.

rinca/resources/app-icon.svg is the icon; app-icon-small.svg is the same
head with a bigger eye, for 32 pixels and less, where the small eye of the
big one disappears. The PNGs (packaging/icons/<size>.png), the .ico
(packaging/windows/app.ico), the .icns (packaging/macos/app.icns) and the
MSIX package's images (packaging/windows/msix/) are committed, so the package builds need no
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
RESOURCES = os.path.join(HERE, "rinca", "resources")
BIG = os.path.join(RESOURCES, "app-icon.svg")
SMALL = os.path.join(RESOURCES, "app-icon-small.svg")
SMALL_UP_TO = 32
PNG_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
# the .icns entries with PNG data: type code and pixel size (the @2x ones
# are the next size up)
ICNS_TYPES = (("icp4", 16), ("icp5", 32), ("icp6", 64), ("ic07", 128), ("ic08", 256), ("ic09", 512),
              ("ic10", 1024), ("ic11", 32), ("ic12", 64), ("ic13", 256), ("ic14", 512))
# The MSIX package's images (tools/build_msix.py): name, pixel size and how
# much of it the head fills. The 44 one is the taskbar's and the Start
# list's (targetsize-N for those exact sizes, altform-unplated for no
# tile behind it), the 150 one the Start tile, the 50 one the Store's.
MSIX_IMAGES = tuple(
    [(f"Square44x44Logo.scale-{s}.png", 44 * s // 100, 1.0) for s in (100, 200, 400)]
    + [(f"Square44x44Logo.targetsize-{n}{alt}.png", n, 1.0)
       for n in (16, 24, 32, 48, 256) for alt in ("", "_altform-unplated")]
    + [(f"Square150x150Logo.scale-{s}.png", 150 * s // 100, 0.6) for s in (100, 200, 400)]
    + [(f"StoreLogo.scale-{s}.png", 50 * s // 100, 1.0) for s in (100, 200, 400)])


def render(size, fill=1.0):
    """The icon on a transparent square of `size`, the head taking `fill`
    of it, centred."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    head = size * fill
    margin = (size - head) / 2
    QSvgRenderer(SMALL if head <= SMALL_UP_TO else BIG).render(painter, QRectF(margin, margin, head, head))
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


def icns_bytes(images):
    """An .icns of PNG entries: (type code, PNG bytes) pairs."""
    body = b"".join(code.encode("ascii") + struct.pack(">I", 8 + len(blob)) + blob for code, blob in images)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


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
    macos = os.path.join(out_dir, "macos")
    os.makedirs(macos, exist_ok=True)
    pngs = {}
    for _code, size in ICNS_TYPES:
        if size not in pngs:
            pngs[size] = png_bytes(render(size))
    with open(os.path.join(macos, "app.icns"), "wb") as f:
        f.write(icns_bytes([(code, pngs[size]) for code, size in ICNS_TYPES]))
    msix = os.path.join(windows, "msix")
    os.makedirs(msix, exist_ok=True)
    for name, size, fill in MSIX_IMAGES:
        render(size, fill).save(os.path.join(msix, name))
    return out_dir


if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    print(main(sys.argv[1] if len(sys.argv) > 1 else None))
