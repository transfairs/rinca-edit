"""Pytest bootstrap for the codeintel3 regression suite.

`codeintel3` (and its siblings SilverCity/langinfo/styles) are only
importable as top-level packages once `rinca/` is on sys.path --
the same trick `codeintel3/oop_driver_main.py` uses for the real subprocess
launch (see that file's docstring). Done here, once, so every test module
under `tests/` can just `from codeintel3.manager import Manager` etc.
without repeating the path dance.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

# Qt's config, data and cache locations (prefs.json, autosave backups, ...)
# in a scratch directory, never the user's own.
_XDG_DIR = tempfile.mkdtemp(prefix="rinca-tests-")
atexit.register(shutil.rmtree, _XDG_DIR, ignore_errors=True)
for _name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
    os.environ[_name] = os.path.join(_XDG_DIR, _name.lower())
# Qt reads those only on Linux: elsewhere Rinca Edit's own override
# (userdata.ENV) keeps the profile in the scratch directory.
if not sys.platform.startswith("linux"):
    os.environ["RINCA_USERDATADIR"] = os.path.join(_XDG_DIR, "userdata")

# Language servers installed on the machine (pyright, rust-analyzer...)
# would start for the files tests open: off unless a test turns them on.
from rinca import prefs as _lsp_prefs  # noqa: E402
_lsp_prefs.DEFAULT_PREFS["lsp_enabled"] = False
# A project environment found next to a test's files would change PATH for
# the tests after it: off unless a test turns it on.
_lsp_prefs.DEFAULT_PREFS["projectEnvironmentEnabled"] = False
# The integrated terminal runs /bin/sh, not the user's shell and its rc files.
from rinca.terminal import pane as _terminal_pane  # noqa: E402
_terminal_pane.DEFAULT_ARGV = ["/bin/sh"] if os.path.exists("/bin/sh") else None
# The SSH host list never reads the user's SSH client configuration.
from rinca import remote_dev as _remote_dev  # noqa: E402
_remote_dev.SSH_CONFIG = os.devnull

# The tests build their text with "\n": the new-file EOL is LF for them on
# Windows too, where Komodo's (and Rinca Edit's) default is CRLF.
if sys.platform.startswith("win"):
    from rinca import prefs as _prefs
    _prefs.DEFAULT_PREFS["endOfLine"] = "LF"

    # Windows deletes no directory a QFileSystemWatcher still watches, and
    # a test's deleteLater() runs only once the deferred deletes are sent
    # (processEvents() leaves them): send them before a temp dir goes.
    _tempdir_cleanup = tempfile.TemporaryDirectory.cleanup

    def _cleanup_after_deferred_deletes(self):
        import gc
        from PySide6.QtCore import QCoreApplication, QEvent
        if QCoreApplication.instance() is not None:
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.processEvents()
        gc.collect()
        _tempdir_cleanup(self)

    tempfile.TemporaryDirectory.cleanup = _cleanup_after_deferred_deletes

# No network: a connection to anything but this machine fails at once
# (remote Subversion's background status check, for one, would otherwise
# try the fake hosts of the remote file tests, such as example.org).
import socket as _socket  # noqa: E402

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ""}
_create_connection = _socket.create_connection


def _local_create_connection(address, *args, **kwargs):
    host = address[0] if address else ""
    if host not in _LOCAL_HOSTS and not str(host).startswith("127."):
        raise OSError(f"tests: no network connections ({host})")
    return _create_connection(address, *args, **kwargs)


_socket.create_connection = _local_create_connection

# Server passwords never reach the user's keyring: Rinca Edit windows started by a
# test get none (the null backend), this process one in memory.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
try:
    import keyring
    import keyring.errors
    from keyring.backend import KeyringBackend
except ImportError:
    keyring = None
else:
    class MemoryKeyring(KeyringBackend):
        priority = 1

        def __init__(self):
            super().__init__()
            self.passwords = {}

        def get_password(self, service, username):
            return self.passwords.get((service, username))

        def set_password(self, service, username, password):
            self.passwords[(service, username)] = password

        def delete_password(self, service, username):
            if self.passwords.pop((service, username), None) is None:
                raise keyring.errors.PasswordDeleteError(username)

    keyring.set_keyring(MemoryKeyring())

_RINCA_PKG_DIR = Path(__file__).resolve().parent.parent / "rinca"
if str(_RINCA_PKG_DIR) not in sys.path:
    sys.path.insert(0, str(_RINCA_PKG_DIR))

# The tests are written against Komodo's Linux keybinding schemes and key
# names; test_keybinding_schemes covers the Windows and macOS ones.
from rinca import keybindings as _keybindings, menus as _menus  # noqa: E402
_keybindings.SYSTEM_SCHEME_DIR = _keybindings.SYSTEM_SCHEME_DIRS["linux"]
_menus.MAC_KEYS = False

# citestsupport.test_db_base_dir: one per pytest-xdist worker, in the temp dir.
_WORKER = os.environ.get("PYTEST_XDIST_WORKER")
TEST_DB_BASE_DIR = Path(tempfile.gettempdir()) / ("rinca-tmp-db-base-dir" + ("-" + _WORKER if _WORKER else ""))


def pytest_configure(config):
    # Mirrors legacy test2/test.py's own setup step
    # (citestsupport.rmtree(test_db_base_dir)) -- a stale codeintel scan-
    # cache DB from a previous run/interrupted session could otherwise
    # mask real bugs (or cause spurious ones) in this run.
    shutil.rmtree(TEST_DB_BASE_DIR, ignore_errors=True)


if sys.platform.startswith("win"):
    import builtins

    def _lf_open(file, mode="r", *args, **kwargs):
        """open() for the test modules: text written as they spell it
        ("\n"), not as CRLF; files Rinca Edit then loads have LF lines like on
        Linux. Rinca Edit's own open() stays the platform's."""
        if "b" not in mode and any(m in mode for m in "wax") and len(args) < 4 and "newline" not in kwargs:
            kwargs["newline"] = "\n"
        return builtins.open(file, mode, *args, **kwargs)

    def pytest_collection_modifyitems(session, config, items):
        tests_dir = os.path.dirname(os.path.abspath(__file__))
        for module in list(sys.modules.values()):
            path = getattr(module, "__file__", None) or ""
            if (os.path.dirname(os.path.abspath(path)) == tests_dir and module.__name__ != __name__
                    and "open" not in vars(module)):
                module.open = _lf_open
