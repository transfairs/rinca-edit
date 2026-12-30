"""Updates from the project's GitHub releases: Help > Check for Updates...
(Komodo's menu_helpUpdates) and a check at startup, at most once a day.

A release counts when it is published (not a draft) and its tag is a
version: "v1.2.3", "1.2.3" or "rinca-v1.2.3". Pre-releases only count
with update_prereleases. A newer one shows as a notification; clicking it
opens the dialog with its notes, which downloads the file for this kind of
install (an AppImage replaces the running one, an installer is saved to
the downloads folder and started) or opens the release page.

A Snap or Flatpak gets its updates from its store, so Rinca Edit doesn't look
for them there. update_repository names another repository ("owner/name"),
for a fork or when Rinca Edit moves.
"""
import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from rinca.commandline import APP_NAME

log = logging.getLogger(__name__)

REPOSITORY = "transfairs/rinca-edit"
PACKAGE_ENV = "RINCA_PACKAGE"  # set by the Windows and Mac packages' launchers
API = "https://api.github.com"

PREF_ENABLED = "update_check_enabled"
PREF_REPOSITORY = "update_repository"
PREF_PRERELEASES = "update_prereleases"
PREF_LAST_CHECK = "update_last_check"
PREF_SKIPPED = "update_skipped_version"

DEFAULTS = {PREF_ENABLED: True, PREF_REPOSITORY: "", PREF_PRERELEASES: False, PREF_LAST_CHECK: 0,
            PREF_SKIPPED: ""}

INTERVAL = 24 * 3600
STARTUP_DELAY_MS = 20000
CATEGORY = "updates"
MENU_ID = "menu_helpUpdates"
COMMAND = "cmd_checkForUpdates"
LABEL = "Check for Updates..."

TAG_PREFIX = r"(?:(?:rinca|rinca-edit|qtedit)-)?v"  # qtedit: what Rinca Edit was called before
TAG_RE = re.compile(rf"^{TAG_PREFIX}?(\d+(?:\.\d+)*)([-.]?(?:a|b|rc|alpha|beta|pre|dev)[.-]?\d*)?$", re.I)


class UpdateError(Exception):
    pass


@dataclass
class Asset:
    name: str
    url: str
    size: int = 0


@dataclass
class Release:
    version: str
    tag: str
    url: str
    notes: str = ""
    prerelease: bool = False
    assets: list = field(default_factory=list)


def current_version():
    from rinca.commandline import VERSION
    return VERSION


def parse_version(text):
    """(numbers, final): "v1.2" -> ((1, 2), True), "1.3rc1" -> ((1, 3), False);
    None if the text is no version."""
    match = TAG_RE.match((text or "").strip())
    if not match:
        return None
    numbers = tuple(int(part) for part in match.group(1).split("."))
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers = numbers[:-1]
    return numbers, not match.group(2)


def is_newer(candidate, current):
    new, old = parse_version(candidate), parse_version(current)
    if new is None or old is None:
        return False
    return (new[0], new[1]) > (old[0], old[1])


def repository(prefs=None):
    value = (prefs.get(PREF_REPOSITORY) if prefs is not None else None) or REPOSITORY
    return value.strip().strip("/")


def store_managed(env=None, executable=None):
    """'Snap', 'Flatpak' or 'Microsoft Store' when that store keeps this
    program up to date. Started from another Snap's or Flatpak's terminal
    (an editor installed that way), the process inherits that one's SNAP or
    FLATPAK_ID; only our own Flatpak id, or a Python inside the Snap, count.
    An MSIX package (the Microsoft Store's) runs from WindowsApps."""
    from rinca.commandline import APP_ID
    env = os.environ if env is None else env
    executable = executable or sys.executable
    snap = env.get("SNAP")
    if snap and os.path.abspath(executable).startswith(os.path.abspath(snap) + os.sep):
        return "Snap"
    if env.get("FLATPAK_ID") == APP_ID:
        return "Flatpak"
    if "windowsapps" in executable.replace("/", "\\").lower().split("\\"):
        return "Microsoft Store"
    return None


def _get_json(url, timeout=10):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "rinca-update-check",
                                               "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        if exc.code in (403, 429):
            raise UpdateError("GitHub limits how often it is asked; try again later.") from exc
        raise UpdateError(f"GitHub answered HTTP {exc.code}.") from exc
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise UpdateError(f"No connection to GitHub: {getattr(exc, 'reason', exc)}") from exc


def releases(repo, api=API):
    data = _get_json(f"{api}/repos/{repo}/releases?per_page=30")
    found = []
    for entry in data if isinstance(data, list) else ():
        if entry.get("draft"):
            continue
        tag = entry.get("tag_name") or ""
        parsed = parse_version(tag)
        if parsed is None:
            continue
        assets = [Asset(a.get("name", ""), a.get("browser_download_url", ""), a.get("size") or 0)
                  for a in entry.get("assets") or () if a.get("browser_download_url")]
        version = re.sub(rf"^{TAG_PREFIX}", "", tag.strip(), flags=re.I)
        found.append(Release(version=version, tag=tag, url=entry.get("html_url") or "",
                             notes=entry.get("body") or "", prerelease=bool(entry.get("prerelease")) or not parsed[1],
                             assets=assets))
    return found


def newest(repo, current, prereleases=False, api=API):
    """The newest release above `current`, or None."""
    best = None
    for release in releases(repo, api):
        if release.prerelease and not prereleases:
            continue
        if not is_newer(release.tag, current):
            continue
        if best is None or is_newer(release.tag, best.tag):
            best = release
    return best


# --- what to download ---------------------------------------------------------

def install_kind(env=None, platform=None):
    """'appimage', 'deb', 'windows', 'mac', a store's name, or None (from
    source, a distribution's package): what a new version is fetched as."""
    env = os.environ if env is None else env
    platform = platform or sys.platform
    store = store_managed(env)
    if store:
        return store
    if env.get("APPIMAGE"):
        return "appimage"
    # the Windows build's launcher and the Mac app's say so (PACKAGE_ENV);
    # both run a real interpreter, not a frozen one
    package = env.get(PACKAGE_ENV)
    if platform.startswith("win") and (package == "windows" or getattr(sys, "frozen", False)):
        return "windows"
    if platform == "darwin" and (package == "mac" or getattr(sys, "frozen", False)):
        return "mac"
    # our own .deb's launcher (tools/build_deb.sh)
    if platform.startswith("linux") and package == "deb":
        return "deb"
    return None


def asset_for(release, kind, machine=None):
    if machine is None:
        import platform
        machine = platform.machine() or "x86_64"
    machine = machine.lower()
    arch_words = {"x86_64": ("x86_64", "amd64", "x64"), "amd64": ("x86_64", "amd64", "x64"),
                  "aarch64": ("aarch64", "arm64"), "arm64": ("aarch64", "arm64")}.get(machine, (machine,))
    endings = {"appimage": (".appimage",), "deb": (".deb",), "windows": (".exe", ".msi"),
               "mac": (".dmg",)}.get(kind)
    if not endings:
        return None
    candidates = [a for a in release.assets if a.name.lower().endswith(endings)]
    for asset in candidates:
        if any(word in asset.name.lower() for word in arch_words):
            return asset
    others = [a for a in candidates
              if not any(w in a.name.lower() for w in ("x86_64", "amd64", "x64", "aarch64", "arm64"))]
    return others[0] if others else None


def download(asset, target_dir, progress=None, cancelled=None, opener=urllib.request.urlopen):
    """Saves the asset in target_dir; returns its path."""
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, os.path.basename(asset.name))
    fd, partial = tempfile.mkstemp(prefix=".rinca-update-", dir=target_dir)
    try:
        req = urllib.request.Request(asset.url, headers={"User-Agent": "rinca-update-check"})
        with os.fdopen(fd, "wb") as out, opener(req, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or asset.size or 0)
            done = 0
            while True:
                if cancelled is not None and cancelled():
                    raise UpdateError("Cancelled.")
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
        os.replace(partial, target)
    except (OSError, urllib.error.URLError) as exc:
        raise UpdateError(f"The download failed: {getattr(exc, 'reason', exc)}") from exc
    finally:
        if os.path.exists(partial):
            os.unlink(partial)
    return target


def replace_appimage(new_file, running=None):
    """Puts the downloaded AppImage where the running one is (the old one
    becomes <name>.old until the next update); returns that path."""
    running = running or os.environ.get("APPIMAGE")
    if not running:
        raise UpdateError("This Rinca Edit is no AppImage.")
    mode = os.stat(running).st_mode if os.path.exists(running) else 0o755
    os.chmod(new_file, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    backup = running + ".old"
    try:
        if os.path.exists(running):
            shutil.copy2(running, backup)
        os.replace(new_file, running)
    except OSError as exc:
        raise UpdateError(f"Can't replace {running}: {exc}") from exc
    return running


def downloads_dir():
    from PySide6.QtCore import QStandardPaths
    return (QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
            or tempfile.gettempdir())


# --- checking -----------------------------------------------------------------

class Checker(QObject):
    """Asks GitHub on a worker thread; found(Release or None) or
    failed(str) on the GUI thread."""
    found = Signal(object)
    failed = Signal(str)

    def __init__(self, prefs, parent=None, api=API):
        super().__init__(parent)
        self.prefs = prefs
        self.api = api
        self.thread = None

    def start(self):
        repo = repository(self.prefs)
        prereleases = bool(self.prefs.get(PREF_PRERELEASES))
        current = current_version()

        def run():
            try:
                result = newest(repo, current, prereleases, self.api)
            except UpdateError as exc:
                self._emit(self.failed, str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                log.exception("update check")
                self._emit(self.failed, f"{type(exc).__name__}: {exc}")
                return
            self._emit(self.found, result)
        self.thread = threading.Thread(target=run, name="update-check", daemon=True)
        self.thread.start()
        return self

    def _emit(self, signal, value):
        try:
            signal.emit(value)
        except RuntimeError:
            pass


def due(prefs, now=None, env=None):
    """Whether the startup check should ask GitHub now."""
    enabled = prefs.get(PREF_ENABLED)
    if not (DEFAULTS[PREF_ENABLED] if enabled is None else enabled):
        return False
    if store_managed(env):
        return False
    now = time.time() if now is None else now
    last = float(prefs.get(PREF_LAST_CHECK) or 0)
    return now - last >= INTERVAL or last > now


class Updates(QObject):
    """One per window that checks: the startup check, the notification, and
    the dialog."""

    def __init__(self, window, prefs=None, api=API):
        super().__init__(window)
        from rinca.prefs import get_global_prefs
        self.window = window
        self.prefs = prefs if prefs is not None else get_global_prefs()
        self.api = api
        self.checker = None
        self.release = None
        self.dialog = None

    def startup(self):
        from PySide6.QtCore import QTimer
        if due(self.prefs):
            QTimer.singleShot(STARTUP_DELAY_MS, self.check_quietly)

    def check_quietly(self):
        if not due(self.prefs):
            return None
        self.prefs.set(PREF_LAST_CHECK, int(time.time()))
        self.checker = Checker(self.prefs, self, self.api)
        self.checker.found.connect(self._found_quietly)
        self.checker.failed.connect(lambda text: log.info("update check: %s", text))
        return self.checker.start()

    def _found_quietly(self, release):
        if release is None or release.version == (self.prefs.get(PREF_SKIPPED) or ""):
            return
        self.release = release
        notifier = getattr(self.window, "notifier", None)
        if notifier is not None:
            notifier.send(f"{APP_NAME} {release.version} is available. Click for details.", CATEGORY,
                          id="rinca-update", command=lambda: self.show_dialog(release), duration=15000)

    def check_now(self):
        """Help > Check for Updates...: the dialog, which asks GitHub."""
        from rinca.update_dialog import UpdateDialog
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return self.dialog
        self.dialog = UpdateDialog(self, self.window)
        self.dialog.finished.connect(self._dialog_closed)
        self.dialog.show()
        self.dialog.check()
        return self.dialog

    def show_dialog(self, release):
        from rinca.update_dialog import UpdateDialog
        if self.dialog is None:
            self.dialog = UpdateDialog(self, self.window)
            self.dialog.finished.connect(self._dialog_closed)
        self.dialog.show_release(release)
        self.dialog.show()
        return self.dialog

    def _dialog_closed(self, _result):
        if self.dialog is not None:
            self.dialog.deleteLater()
        self.dialog = None

    def skip(self, release):
        self.prefs.set(PREF_SKIPPED, release.version)


def insert_menu(nodes):
    """Help > Check for Updates..., before Run First Start Wizard Again."""
    item = {"type": "menuitem", "id": MENU_ID, "label": LABEL, "command": COMMAND, "children": []}

    def walk(items):
        result = []
        for node in items:
            if node.get("children"):
                node = dict(node, children=walk(node["children"]))
            if node.get("id") == "menu_runStartupWizard":
                result.append(item)
            result.append(node)
        return result
    return walk(nodes)


_registered = False


def register():
    """The defaults, the notification category and Preferences >
    Appearance's Updates box."""
    global _registered
    if _registered:
        return
    _registered = True
    from rinca import keybindings, notify, prefs as prefs_module, prefs_panels
    keybindings.register_description(COMMAND, "Help: Check for Updates")
    for name, value in DEFAULTS.items():
        prefs_module.DEFAULT_PREFS.setdefault(name, value)
    prefs_panels.SUPPORTED_PREFS.update(DEFAULTS)
    if notify.category(CATEGORY) is None:
        notify.register_category(CATEGORY, "Updates")
    node = {"tag": "groupbox", "attrs": {"id": "pref_updates"}, "children": [
        {"tag": "caption", "attrs": {"label": "Updates"}},
        {"tag": "checkbox", "attrs": {
            "id": PREF_ENABLED, "pref": "true", "prefstring": PREF_ENABLED, "prefattribute": "checked",
            "label": "Check for new versions once a day"}, "children": []},
        {"tag": "checkbox", "attrs": {
            "id": PREF_PRERELEASES, "pref": "true", "prefstring": PREF_PRERELEASES, "prefattribute": "checked",
            "label": "Include test versions (pre-releases)"}, "children": []},
    ]}
    prefs_panels.add_overlay(__name__, "chrome://komodo/content/pref/pref-ui.xul", node)
