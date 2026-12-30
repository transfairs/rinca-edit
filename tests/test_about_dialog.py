import os
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QWidget

from qtedit import about_dialog, updates
from qtedit.commandline import APP_NAME, VERSION
from qtedit.prefs import PrefSet
from tests.test_updates import ServerTestCase

app = QApplication.instance() or QApplication([])


class BuildInfoTestCase(unittest.TestCase):
    def test_lines(self):
        info = about_dialog.build_info(env={})
        self.assertIn(f"{APP_NAME}, version {VERSION}", info)
        self.assertIn("Installed as:", info)
        self.assertIn("PySide6", info)

    def test_package_kind(self):
        self.assertEqual(about_dialog.package_kind({"APPIMAGE": "/x.AppImage"}), "AppImage")
        self.assertEqual(about_dialog.package_kind({"FLATPAK_ID": "io.github.transfairs.qtedit"}), "Flatpak")


class AboutDialogTestCase(ServerTestCase):
    def setUp(self):
        super().setUp()
        self.window = QWidget()
        self.addCleanup(self._delete)
        self.prefs = PrefSet()
        self.prefs.set(updates.PREF_REPOSITORY, "owner/qtedit")
        self.controller = updates.Updates(self.window, self.prefs, api=self.api)
        self.shown = []
        self.controller.show_dialog = self.shown.append

    def _delete(self):
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    def wait(self, predicate, timeout=5):
        end = time.time() + timeout
        while time.time() < end and not predicate():
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(predicate())

    def open(self, current):
        with mock.patch.object(updates, "current_version", lambda: current), \
                mock.patch.object(updates, "store_managed", lambda env=None: None):
            dialog = about_dialog.show(self.window, self.controller)
            self.assertIn(current, dialog.version.text())
            dialog.checker.thread.join()
            self.wait(lambda: "Checking" not in dialog.update_status.text())
        return dialog

    def test_opening_checks_and_offers_the_update(self):
        dialog = self.open("0.1.0")
        self.assertIn("0.2.0 is available", dialog.update_status.text())
        self.assertFalse(dialog.update_button.isHidden())
        dialog.update_button.click()
        self.assertEqual([r.version for r in self.shown], ["0.2.0"])
        self.assertTrue(any(p.startswith("/repos/owner/qtedit/releases") for p in self.server.paths))
        self.assertIs(about_dialog.show(self.window, self.controller), dialog)
        dialog.close()

    def test_up_to_date_has_no_button(self):
        dialog = self.open("0.2.0")
        self.assertIn("up to date", dialog.update_status.text())
        self.assertTrue(dialog.update_button.isHidden())
        dialog.close()

    def test_failure_is_shown(self):
        self.controller.api = "http://127.0.0.1:9"  # the discard port: nobody answers
        dialog = self.open("0.1.0")
        self.assertIn("Could not check", dialog.update_status.text())
        dialog.close()

    def test_copy_build_info(self):
        dialog = self.open("0.2.0")
        dialog.copy_build_info()
        self.assertEqual(QApplication.clipboard().text(), dialog.info.toPlainText())
        dialog.close()


class WindowTestCase(unittest.TestCase):
    def test_help_about_opens_the_dialog(self):
        from qtedit.main_window import MainWindow
        window = MainWindow(restore=False)
        self.addCleanup(window.deleteLater)
        with mock.patch.object(updates.Checker, "start", lambda self: self), \
                mock.patch.dict(os.environ, {}):
            self.assertIn("cmd_helpAbout", window._komodo_commands())
            dialog = window._about()
        self.assertIsInstance(dialog, about_dialog.AboutDialog)
        self.assertEqual(dialog.windowTitle(), about_dialog.TITLE)
        dialog.close()
        window.close()


if __name__ == "__main__":
    unittest.main()
