import os
import struct
import unittest

from PySide6.QtWidgets import QApplication

from qtedit import main_window

app = QApplication.instance() or QApplication([])
QTEDIT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AppIconTestCase(unittest.TestCase):
    def test_every_size_is_drawn(self):
        icon = main_window.app_icon()
        sizes = {(s.width(), s.height()) for s in icon.availableSizes()}
        self.assertTrue({(16, 16), (32, 32), (48, 48), (256, 256)} <= sizes)
        image = icon.pixmap(256, 256).toImage()
        self.assertGreater(image.pixelColor(128, 128).alpha(), 0)  # the head
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)  # no tile behind it

    def test_svgs_are_in_the_package(self):
        for path in (main_window.APP_ICON_PATH, main_window.APP_ICON_SMALL_PATH):
            self.assertTrue(os.path.isfile(path), path)

    def test_package_icons_are_built(self):
        for size in (16, 24, 32, 48, 64, 128, 256, 512):
            self.assertTrue(os.path.isfile(os.path.join(QTEDIT_DIR, "packaging", "icons", f"{size}.png")))
        with open(os.path.join(QTEDIT_DIR, "packaging", "windows", "app.ico"), "rb") as f:
            reserved, kind, count = struct.unpack("<HHH", f.read(6))
        self.assertEqual((reserved, kind), (0, 1))
        self.assertGreaterEqual(count, 5)

    def test_make_icons(self):
        import shutil
        import sys
        import tempfile
        sys.path.insert(0, os.path.join(QTEDIT_DIR, "tools"))
        self.addCleanup(sys.path.remove, os.path.join(QTEDIT_DIR, "tools"))
        import make_icons
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        make_icons.main(out)
        self.assertTrue(os.path.isfile(os.path.join(out, "icons", "512.png")))
        with open(os.path.join(out, "windows", "app.ico"), "rb") as f:
            self.assertEqual(struct.unpack("<HHH", f.read(6))[2], len(make_icons.ICO_SIZES))


if __name__ == "__main__":
    unittest.main()
