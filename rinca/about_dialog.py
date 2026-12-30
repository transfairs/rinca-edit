"""Help > About (cmd_helpAbout, Komodo's about.xul): the icon, the name and
version, whether a newer version is out, and the build info to copy.

Opening the dialog asks GitHub for a newer version right away, like a
browser's About window; there is no button to start the check. When one is
out, a button opens the Check for Updates dialog with its notes and the
download (update_dialog.py). Ctrl+C copies the build info, as in Komodo.
"""
import platform
import sys

from PySide6.QtCore import Qt, qVersion
from PySide6.QtCore import __version__ as PYSIDE_VERSION
from PySide6.QtGui import QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from rinca import updates
from rinca.commandline import APP_NAME

TITLE = f"About {APP_NAME}"
ORIGIN = ("Based on Komodo Edit by ActiveState Software Inc., "
          "under the MPL 1.1, GPL 2.0 or LGPL 2.1.")
KIND_LABELS = {"appimage": "AppImage", "deb": "Debian package", "windows": "Windows installer",
               "mac": "macOS app"}


def package_kind(env=None):
    """How this copy was installed, for the build info."""
    kind = updates.install_kind(env)
    if kind is None:
        return "from source"
    return KIND_LABELS.get(kind, kind)


def build_info(env=None):
    """The lines Komodo's aboutInfo.message gave, for this program."""
    machine = platform.machine() or "unknown"
    return "\n".join([
        f"{APP_NAME}, version {updates.current_version()}, platform {sys.platform}-{machine}.",
        f"Installed as: {package_kind(env)}.",
        f"Python {platform.python_version()}, Qt {qVersion()}, PySide6 {PYSIDE_VERSION}, "
        f"Scintilla {_scintilla_version()}.",
    ])


def _scintilla_version():
    from importlib import metadata
    try:
        return ".".join(metadata.version("pyside6-scintilla").split(".")[:3])
    except metadata.PackageNotFoundError:
        return "unknown"


class AboutDialog(QDialog):
    def __init__(self, controller, parent=None, icon_path=None):
        """controller: the window's updates.Updates (its prefs, api and the
        Check for Updates dialog)."""
        super().__init__(parent)
        self.controller = controller
        self.release = None
        self.checker = None
        self.setWindowTitle(TITLE)
        self.setObjectName("dialog-about")
        layout = QVBoxLayout(self)

        head = QHBoxLayout()
        self.icon = QLabel()
        if icon_path:
            self.icon.setPixmap(QIcon(icon_path).pixmap(96, 96))
        head.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        self.name = QLabel(APP_NAME)
        font = self.name.font()
        font.setPointSizeF(font.pointSizeF() * 2)
        font.setBold(True)
        self.name.setFont(font)
        names.addWidget(self.name)
        self.version = QLabel(f"Version {updates.current_version()}")
        self.version.setObjectName("about-version")
        self.version.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        names.addWidget(self.version)
        update_row = QHBoxLayout()
        self.update_status = QLabel()
        self.update_status.setObjectName("about-update-status")
        self.update_status.setWordWrap(True)
        update_row.addWidget(self.update_status, 1)
        self.update_button = QPushButton("Update...")
        self.update_button.setObjectName("about-update")
        self.update_button.hide()
        self.update_button.clicked.connect(self.show_update)
        update_row.addWidget(self.update_button)
        names.addLayout(update_row)
        names.addStretch(1)
        head.addLayout(names, 1)
        layout.addLayout(head)

        self.info = QPlainTextEdit(build_info())
        self.info.setObjectName("about-buildinfo")
        self.info.setReadOnly(True)
        self.info.setMaximumHeight(self.info.fontMetrics().lineSpacing() * 5)
        layout.addWidget(self.info)
        origin = QLabel(ORIGIN)
        origin.setWordWrap(True)
        layout.addWidget(origin)
        repo = updates.repository(controller.prefs)
        link = QLabel(f'<a href="https://github.com/{repo}">github.com/{repo}</a>')
        link.setOpenExternalLinks(True)
        layout.addWidget(link)

        buttons = QHBoxLayout()
        self.copy_button = QPushButton("Copy Build Info")
        self.copy_button.clicked.connect(self.copy_build_info)
        buttons.addWidget(self.copy_button)
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        QShortcut(QKeySequence.StandardKey.Copy, self, activated=self.copy_build_info)
        self.resize(520, self.sizeHint().height())

    # --- the update check

    def check(self):
        """Ask GitHub (on a thread); the answer lands in the status line."""
        self.update_status.setText("Checking for updates...")
        self.update_button.hide()
        self.checker = updates.Checker(self.controller.prefs, self, self.controller.api)
        self.checker.found.connect(self._found)
        self.checker.failed.connect(self._failed)
        return self.checker.start()

    def _found(self, release):
        self.release = release
        if release is None:
            self.update_status.setText(f"{APP_NAME} is up to date.")
            return
        text = f"Version {release.version} is available."
        store = updates.store_managed()
        if store:
            text += f" Your software center brings it to this {store}."
        self.update_status.setText(text)
        self.update_button.show()

    def _failed(self, text):
        self.update_status.setText(f"Could not check for updates: {text}")

    def show_update(self):
        if self.release is not None:
            self.controller.show_dialog(self.release)

    # --- build info

    def copy_build_info(self):
        """Komodo's copyBuildInfo: the selection, else all of it."""
        selected = self.info.textCursor().selectedText().replace("\u2029", "\n")
        QGuiApplication.clipboard().setText(selected or self.info.toPlainText())


def show(window, controller, icon_path=None):
    """One About dialog per window; opening it checks for updates."""
    dialog = getattr(window, "_about_dialog", None)
    if dialog is not None and dialog.isVisible():
        dialog.raise_()
        dialog.activateWindow()
        return dialog
    dialog = AboutDialog(controller, window, icon_path)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    window._about_dialog = dialog
    dialog.destroyed.connect(lambda: setattr(window, "_about_dialog", None))
    dialog.show()
    dialog.check()
    return dialog
