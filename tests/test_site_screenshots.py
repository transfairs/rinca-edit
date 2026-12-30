"""The screenshots of the website (site/images): taken from a real window
in the test profile, only when RINCA_SCREENSHOTS names the folder to
write them to.

    RINCA_SCREENSHOTS=site/images QT_QPA_PLATFORM=offscreen \\
        .venv/bin/python -m pytest -q tests/test_site_screenshots.py
"""
import os
import shutil
import tempfile
import time
import unittest

from PySide6.QtWidgets import QApplication

OUT = os.environ.get("RINCA_SCREENSHOTS")
app = QApplication.instance() or QApplication([])

TRACKER = '''"""Where are the dragons today? Sightings from the ranger stations."""
from dataclasses import dataclass
from datetime import date


@dataclass
class Sighting:
    island: str
    station: str
    dragons: int
    day: date


def busiest(sightings, island="Rinca"):
    """The station on `island` that saw the most dragons."""
    counts = {}
    for s in sightings:
        if s.island == island:
            counts[s.station] = counts.get(s.station, 0) + s.dragons
    return max(counts, key=counts.get) if counts else None


if __name__ == "__main__":
    today = date.today()
    log = [
        Sighting("Rinca", "Loh Buaya", 7, today),
        Sighting("Komodo", "Loh Liang", 4, today),
        Sighting("Rinca", "Loh Baru", 3, today),
    ]
    print(f"Busiest on Rinca: {busiest(log)}")
'''

README = "# Dragon tracker\n\nCounts Komodo dragons, one ranger station at a time.\n"


def settle(seconds=0.6):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


@unittest.skipUnless(OUT, "RINCA_SCREENSHOTS names where the website's screenshots go")
class ScreenshotTestCase(unittest.TestCase):
    def setUp(self):
        # A short, fixed path: the breadcrumbs and the title show it.
        root = os.path.join(tempfile.gettempdir(), "rinca")
        shutil.rmtree(root, True)
        self.project = os.path.join(root, "dragon-tracker")
        self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(self.project, "tests"))
        with open(os.path.join(self.project, "tracker.py"), "w") as f:
            f.write(TRACKER)
        with open(os.path.join(self.project, "README.md"), "w") as f:
            f.write(README)
        with open(os.path.join(self.project, "tests", "test_tracker.py"), "w") as f:
            f.write("from tracker import busiest\n")
        os.makedirs(OUT, exist_ok=True)

    def window(self):
        from rinca.main_window import MainWindow
        window = MainWindow(self.project, restore=False)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.resize(1280, 800)
        window.show()
        settle()
        if not window._toolbar.isVisible():
            window._toggle_toolbars()
        if window.left_pane.isHidden():
            window.left_pane.toggle()
        settle()
        return window

    def test_editor(self):
        self.shoot("editor.png")

    def test_editor_light(self):
        # For the website's light theme: the same window with a light
        # editor scheme.
        from rinca import schemes
        from rinca.prefs import get_global_prefs
        prefs = get_global_prefs()
        prefs.set(schemes.PREF, "Cupertino")
        self.addCleanup(prefs.delete, schemes.PREF)
        self.shoot("editor-light.png")

    def shoot(self, name):
        window = self.window()
        window.open_file(os.path.join(self.project, "README.md"))
        window.open_file(os.path.join(self.project, "tracker.py"))
        settle()
        editor = window._editor()
        line = editor.lineFromPosition(editor.textLength())
        editor.gotoLine(16)
        settle(1.0)
        window.grab().save(os.path.join(OUT, name))
        self.assertGreater(line, 10)
