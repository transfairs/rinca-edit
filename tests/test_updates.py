import http.server
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from rinca import updates
from rinca.prefs import PrefSet

app = QApplication.instance() or QApplication([])

RELEASES = [
    {"tag_name": "v0.3.0-rc1", "prerelease": True, "html_url": "https://example.invalid/r/rc", "body": "rc",
     "assets": []},
    {"tag_name": "v0.2.0", "html_url": "https://example.invalid/r/0.2.0", "body": "# New\n\nThings.",
     "assets": [{"name": "rinca-0.2.0-x86_64.AppImage", "browser_download_url": "{url}/dl/app", "size": 6},
                {"name": "rinca-0.2.0-aarch64.AppImage", "browser_download_url": "{url}/dl/arm", "size": 6},
                {"name": "rinca-0.2.0-setup.exe", "browser_download_url": "{url}/dl/exe", "size": 6}]},
    {"tag_name": "v0.4.0", "draft": True, "assets": []},
    {"tag_name": "nightly", "assets": []},
    {"tag_name": "rinca-v0.1.5", "html_url": "https://example.invalid/r/0.1.5", "assets": []},
]


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.paths.append(self.path)
        if self.path.startswith("/repos/owner/rinca/releases"):
            body = json.dumps(RELEASES).replace("{url}", self.server.url).encode()
        elif self.path.startswith("/dl/"):
            body = b"NEWAPP"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.paths = []
        self.server.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.api = self.server.url
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)


class VersionTestCase(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(updates.parse_version("v1.2.0"), ((1, 2), True))
        self.assertEqual(updates.parse_version("rinca-v0.3"), ((0, 3), True))
        self.assertEqual(updates.parse_version("1.3rc1"), ((1, 3), False))
        self.assertIsNone(updates.parse_version("nightly"))

    def test_newer(self):
        self.assertTrue(updates.is_newer("v0.1.0", "0.0.1"))
        self.assertTrue(updates.is_newer("1.10", "1.9.9"))
        self.assertFalse(updates.is_newer("v1.0.0", "1.0"))
        self.assertFalse(updates.is_newer("1.0rc1", "1.0"))
        self.assertTrue(updates.is_newer("1.0", "1.0rc1"))

    def test_store_and_kind(self):
        self.assertEqual(updates.store_managed({"SNAP": "/snap/rinca/1"}, "/snap/rinca/1/usr/bin/python3"), "Snap")
        self.assertEqual(updates.store_managed({"FLATPAK_ID": "io.github.transfairs.RincaEdit"}), "Flatpak")
        # inherited from another Snap's or Flatpak's terminal (VS Code, say)
        self.assertIsNone(updates.store_managed({"SNAP": "/snap/code/1"}, "/home/me/.venv/bin/python"))
        self.assertIsNone(updates.store_managed({"FLATPAK_ID": "com.visualstudio.code"}))
        self.assertIsNone(updates.store_managed({}))
        # the Microsoft Store's MSIX package runs from WindowsApps
        msix = r"C:\Program Files\WindowsApps\RobinTrauer.RincaEdit_0.1.0.0_x64__abc\python\pythonw.exe"
        self.assertEqual(updates.store_managed({}, msix), "Microsoft Store")
        self.assertIsNone(updates.store_managed({}, r"C:\Program Files\Rinca Edit\python\pythonw.exe"))
        self.assertEqual(updates.install_kind({"RINCA_PACKAGE": "deb"}, "linux"), "deb")
        self.assertIsNone(updates.install_kind({"RINCA_PACKAGE": "deb"}, "win32"))
        self.assertEqual(updates.install_kind({"APPIMAGE": "/a/q.AppImage"}, "linux"), "appimage")
        self.assertIsNone(updates.install_kind({}, "linux"))
        # the Windows and Mac packages' launchers say what they are
        self.assertEqual(updates.install_kind({"RINCA_PACKAGE": "windows"}, "win32"), "windows")
        self.assertEqual(updates.install_kind({"RINCA_PACKAGE": "mac"}, "darwin"), "mac")
        self.assertIsNone(updates.install_kind({}, "win32"))
        self.assertIsNone(updates.install_kind({}, "darwin"))

    def test_due(self):
        prefs = PrefSet()
        self.assertTrue(updates.due(prefs, now=1e9, env={}))
        prefs.set(updates.PREF_LAST_CHECK, 1e9 - 3600)
        self.assertFalse(updates.due(prefs, now=1e9, env={}))
        self.assertTrue(updates.due(prefs, now=1e9 + updates.INTERVAL, env={}))
        self.assertFalse(updates.due(PrefSet(), now=1e9, env={"FLATPAK_ID": "io.github.transfairs.RincaEdit"}))
        off = PrefSet()
        off.set(updates.PREF_ENABLED, False)
        self.assertFalse(updates.due(off, now=1e9, env={}))

    def test_menu(self):
        nodes = [{"type": "menu", "id": "menu_help", "children": [
            {"type": "menuitem", "id": "menu_helpCommunity"}, {"type": "menuitem", "id": "menu_runStartupWizard"}]}]
        ids = [n["id"] for n in updates.insert_menu(nodes)[0]["children"]]
        self.assertEqual(ids, ["menu_helpCommunity", updates.MENU_ID, "menu_runStartupWizard"])


class ReleasesTestCase(ServerTestCase):
    def test_newest_skips_drafts_and_odd_tags(self):
        found = updates.releases("owner/rinca", self.api)
        self.assertEqual([r.tag for r in found], ["v0.3.0-rc1", "v0.2.0", "rinca-v0.1.5"])
        release = updates.newest("owner/rinca", "0.1.5", api=self.api)
        self.assertEqual((release.version, len(release.assets)), ("0.2.0", 3))
        self.assertEqual(updates.newest("owner/rinca", "0.1.5", prereleases=True, api=self.api).version,
                         "0.3.0-rc1")
        self.assertIsNone(updates.newest("owner/rinca", "0.2.0", api=self.api))

    def test_no_releases_yet(self):
        self.assertIsNone(updates.newest("owner/other", "0.0.1", api=self.api))

    def test_asset_choice(self):
        release = updates.newest("owner/rinca", "0.1", api=self.api)
        self.assertEqual(updates.asset_for(release, "appimage", "x86_64").name, "rinca-0.2.0-x86_64.AppImage")
        self.assertEqual(updates.asset_for(release, "appimage", "aarch64").name, "rinca-0.2.0-aarch64.AppImage")
        self.assertEqual(updates.asset_for(release, "windows", "amd64").name, "rinca-0.2.0-setup.exe")
        self.assertIsNone(updates.asset_for(release, "mac", "arm64"))
        deb = updates.Release("0.2.0", "v0.2.0", "", assets=[
            updates.Asset("rinca-edit_0.2.0_amd64.deb", "u1", 1),
            updates.Asset("RincaEdit-0.2.0-x86_64.AppImage", "u2", 1)])
        self.assertEqual(updates.asset_for(deb, "deb", "x86_64").name, "rinca-edit_0.2.0_amd64.deb")
        self.assertIsNone(updates.asset_for(release, None))

    def test_download_and_replace_appimage(self):
        release = updates.newest("owner/rinca", "0.1", api=self.api)
        running = os.path.join(self.tmp, "rinca.AppImage")
        with open(running, "wb") as f:
            f.write(b"OLD")
        os.chmod(running, 0o755)
        seen = []
        path = updates.download(updates.asset_for(release, "appimage", "x86_64"), self.tmp,
                                lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[-1], (6, 6))
        self.assertEqual(updates.replace_appimage(path, running), running)
        with open(running, "rb") as f:
            self.assertEqual(f.read(), b"NEWAPP")
        with open(running + ".old", "rb") as f:
            self.assertEqual(f.read(), b"OLD")
        self.assertTrue(os.access(running, os.X_OK))
        self.assertEqual(sorted(os.listdir(self.tmp)), ["rinca.AppImage", "rinca.AppImage.old"])


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send(self, message, category=None, **opts):
        self.sent.append((message, category, opts))


class ControllerTestCase(ServerTestCase):
    def controller(self):
        from PySide6.QtWidgets import QWidget
        window = QWidget()
        self.addCleanup(self._delete, window)
        window.notifier = FakeNotifier()
        prefs = PrefSet()
        prefs.set(updates.PREF_REPOSITORY, "owner/rinca")
        controller = updates.Updates(window, prefs, api=self.api)
        return controller, window, prefs

    def _delete(self, window):
        from PySide6.QtCore import QCoreApplication, QEvent
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    def wait(self, predicate, timeout=5):
        end = time.time() + timeout
        while time.time() < end and not predicate():
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(predicate())

    def test_quiet_check_notifies_once_a_day(self):
        controller, window, prefs = self.controller()
        with mock.patch.object(updates, "current_version", lambda: "0.1.0"), \
                mock.patch.dict(os.environ, {}, clear=False) as env:
            env.pop("SNAP", None)
            env.pop("FLATPAK_ID", None)
            checker = controller.check_quietly()
            self.wait(lambda: window.notifier.sent)
            checker.thread.join()
            self.assertIn("0.2.0", window.notifier.sent[0][0])
            self.assertEqual(window.notifier.sent[0][1], updates.CATEGORY)
            self.assertGreater(prefs.get(updates.PREF_LAST_CHECK), 0)
            self.assertIsNone(controller.check_quietly())

    def test_skipped_version_stays_quiet(self):
        controller, window, prefs = self.controller()
        prefs.set(updates.PREF_SKIPPED, "0.2.0")
        with mock.patch.object(updates, "current_version", lambda: "0.1.0"), \
                mock.patch.object(updates, "store_managed", lambda env=None: None):
            controller.check_quietly().thread.join()
            app.processEvents()
        self.assertEqual(window.notifier.sent, [])

    def test_dialog_installs_an_appimage(self):
        controller, window, prefs = self.controller()
        running = os.path.join(self.tmp, "rinca.AppImage")
        with open(running, "wb") as f:
            f.write(b"OLD")
        with mock.patch.object(updates, "current_version", lambda: "0.1.0"), \
                mock.patch.dict(os.environ, {"APPIMAGE": running}), \
                mock.patch.object(updates, "store_managed", lambda env=None: None), \
                mock.patch("platform.machine", lambda: "x86_64"):
            dialog = controller.check_now()
            self.wait(lambda: dialog.release is not None)
            self.assertFalse(dialog.install_button.isHidden())
            self.assertIn("Things.", dialog.notes.toPlainText())
            dialog.install()
            self.wait(lambda: not dialog.restart_button.isHidden())
        with open(running, "rb") as f:
            self.assertEqual(f.read(), b"NEWAPP")
        dialog.skip()
        self.assertEqual(prefs.get(updates.PREF_SKIPPED), "0.2.0")

    def test_dialog_up_to_date_and_store(self):
        controller, window, prefs = self.controller()
        with mock.patch.object(updates, "current_version", lambda: "0.2.0"):
            dialog = controller.check_now()
            self.wait(lambda: "newest" in dialog.status.text())
        dialog.reject()
        app.processEvents()
        with mock.patch.object(updates, "store_managed", lambda env=None: "Snap"):
            release = updates.newest("owner/rinca", "0.1", api=self.api)
            dialog = controller.show_dialog(release)
            self.assertIn("Snap", dialog.status.text())
            self.assertTrue(dialog.install_button.isHidden())
        dialog.reject()
        app.processEvents()


class RegisterTestCase(unittest.TestCase):
    def test_prefs_box(self):
        from rinca import prefs as prefs_module, prefs_panels
        updates.register()
        self.assertTrue(prefs_module.DEFAULT_PREFS[updates.PREF_ENABLED])
        self.assertIn(updates.PREF_ENABLED, prefs_panels.overlay_prefs() | prefs_panels.SUPPORTED_PREFS)


class WindowTestCase(unittest.TestCase):
    def test_help_menu_entry(self):
        from PySide6.QtGui import QAction
        from rinca.main_window import MainWindow
        window = MainWindow(restore=False)
        self.addCleanup(window.deleteLater)
        labels = [a.text().replace("&", "").split("\t")[0] for a in window.menuBar().findChildren(QAction)]
        self.assertIn(updates.LABEL, labels)
        self.assertIn(updates.COMMAND, window._komodo_commands())
        self.assertIs(window.updates(), window.updates())
        window.close()


if __name__ == "__main__":
    unittest.main()
