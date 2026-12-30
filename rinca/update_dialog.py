"""The Check for Updates dialog: what GitHub has, the new version's notes,
and getting it (updates.py)."""
import os
import threading
import time

from PySide6.QtCore import QProcess, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTextBrowser,
                               QVBoxLayout)

from rinca import updates
from rinca.commandline import APP_NAME

TITLE = "Check for Updates"


class UpdateDialog(QDialog):
    progressed = Signal(int, int)
    downloaded = Signal(str)
    download_failed = Signal(str)

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.release = None
        self.asset = None
        self.kind = updates.install_kind()
        self._cancel = threading.Event()
        self.setWindowTitle(TITLE)
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setObjectName("update-status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.notes = QTextBrowser()
        self.notes.setObjectName("update-notes")
        self.notes.setOpenExternalLinks(True)
        self.notes.hide()
        layout.addWidget(self.notes, 1)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        self.skip_button = QPushButton("Skip This Version")
        self.page_button = QPushButton("Release Page")
        self.install_button = QPushButton("Download and Install")
        self.restart_button = QPushButton(f"Restart {APP_NAME}")
        self.close_button = QPushButton("Close")
        for button in (self.skip_button, self.page_button, self.install_button, self.restart_button):
            button.hide()
        buttons.addWidget(self.skip_button)
        buttons.addStretch(1)
        for button in (self.page_button, self.install_button, self.restart_button, self.close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.skip_button.clicked.connect(self.skip)
        self.page_button.clicked.connect(self.open_page)
        self.install_button.clicked.connect(self.install)
        self.restart_button.clicked.connect(self.restart)
        self.close_button.clicked.connect(self.reject)
        self.progressed.connect(self._progress)
        self.downloaded.connect(self._downloaded)
        self.download_failed.connect(self._download_failed)

    # --- asking GitHub

    def check(self):
        self.status.setText(f"Looking for a version newer than {updates.current_version()}...")
        checker = updates.Checker(self.controller.prefs, self, self.controller.api)
        checker.found.connect(self._found)
        checker.failed.connect(lambda text: self.status.setText(text))
        self.controller.prefs.set(updates.PREF_LAST_CHECK, int(time.time()))
        return checker.start()

    def _found(self, release):
        if release is None:
            self.status.setText(f"{APP_NAME} {updates.current_version()} is the newest version.")
            return
        self.show_release(release)

    def show_release(self, release):
        self.release = release
        self.asset = updates.asset_for(release, self.kind)
        text = f"{APP_NAME} {release.version} is available (this is {updates.current_version()})."
        store = updates.store_managed()
        if store:
            text += f" This {APP_NAME} is a {store}; its store brings the update."
        self.status.setText(text)
        self.notes.setMarkdown(release.notes or "No release notes.")
        self.notes.show()
        self.skip_button.show()
        self.page_button.setVisible(bool(release.url))
        self.install_button.setVisible(self.asset is not None and not store)
        if self.kind in ("windows", "mac"):
            self.install_button.setText("Download Installer")
        elif self.kind == "deb":
            self.install_button.setText("Download Package")

    # --- getting it

    def install(self):
        if self.asset is None:
            return
        target_dir = (os.path.dirname(os.environ["APPIMAGE"]) if self.kind == "appimage"
                      else updates.downloads_dir())
        self.install_button.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.setText(f"Downloading {self.asset.name}...")
        asset = self.asset

        def run():
            try:
                path = updates.download(asset, target_dir, lambda done, total: self._emit(self.progressed, done, total),
                                        self._cancel.is_set)
            except updates.UpdateError as exc:
                self._emit(self.download_failed, str(exc))
                return
            self._emit(self.downloaded, path)
        self._thread = threading.Thread(target=run, name="update-download", daemon=True)
        self._thread.start()

    def _emit(self, signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    def _progress(self, done, total):
        if total:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(done * 1000 / total))

    def _download_failed(self, text):
        self.progress.hide()
        self.install_button.setEnabled(True)
        self.status.setText(text)

    def _downloaded(self, path):
        self.progress.hide()
        if self.kind == "appimage":
            try:
                updates.replace_appimage(path)
            except updates.UpdateError as exc:
                self._download_failed(str(exc))
                return
            self.status.setText(f"{APP_NAME} {self.release.version} is installed. Restart {APP_NAME} to use it.")
            self.install_button.hide()
            self.restart_button.show()
            return
        # the .deb opens in the desktop's software installer
        self.status.setText(f"Saved {path}. Starting the installer...")
        self.install_button.hide()
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def restart(self):
        running = os.environ.get("APPIMAGE")
        if running and QProcess.startDetached(running, []):
            QApplication.instance().closeAllWindows()

    def skip(self):
        if self.release is not None:
            self.controller.skip(self.release)
        self.reject()

    def open_page(self):
        if self.release is not None and self.release.url:
            QDesktopServices.openUrl(QUrl(self.release.url))

    def reject(self):
        self._cancel.set()
        super().reject()
