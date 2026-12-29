"""A program on a pseudo terminal: the shell of a terminal view.

On Linux and macOS a pty from the os module, read through a
QSocketNotifier; on Windows ConPTY through pywinpty (winpty), read on a
thread, where it is installed.
"""
import os
import signal
import subprocess
import sys
import threading

from PySide6.QtCore import QObject, QSocketNotifier, Signal

WINDOWS = sys.platform.startswith("win")


class PtyError(Exception):
    pass


def default_shell():
    if WINDOWS:
        return [os.environ.get("COMSPEC", "cmd.exe")]
    from qtedit import sandbox
    if sandbox.in_flatpak():
        return list(sandbox.HOST_SHELL)
    shell = os.environ.get("SHELL")
    if not shell:
        import pwd
        try:
            shell = pwd.getpwuid(os.getuid()).pw_shell
        except KeyError:
            shell = "/bin/sh"
    return [shell or "/bin/sh"]


class PtyProcess(QObject):
    data = Signal(bytes)
    finished = Signal(int)
    _thread_data = Signal(bytes)
    _thread_finished = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pid = None
        self.exit_code = None
        self._fd = None
        self._proc = None
        self._notifier = None
        self._winpty = None
        self._thread_data.connect(self.data)
        self._thread_finished.connect(self._on_thread_finished)

    def start(self, argv, cwd=None, env=None, cols=80, rows=24):
        env = dict(env if env is not None else os.environ)
        env.setdefault("TERM", "xterm-256color")
        env.setdefault("COLORTERM", "truecolor")
        if WINDOWS:
            self._start_windows(argv, cwd, env, cols, rows)
        else:
            self._start_posix(argv, cwd, env, cols, rows)

    # -- POSIX

    def _start_posix(self, argv, cwd, env, cols, rows):
        import fcntl
        import pty
        import termios
        from qtedit import sandbox
        if sandbox.in_flatpak():
            # The shell and what it runs belong to the host system.
            argv = sandbox.host_argv(argv, cwd, env)
        master, slave = pty.openpty()
        self._set_size(slave, cols, rows)

        def child_setup():
            # The pty becomes the session's controlling terminal.
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            signal.signal(signal.SIGQUIT, signal.SIG_DFL)
        try:
            self._proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, cwd=cwd or None, env=env,
                                          start_new_session=True, preexec_fn=child_setup, close_fds=True)
        except OSError as exc:
            os.close(master)
            os.close(slave)
            raise PtyError(f"{argv[0]}: {exc.strerror or exc}") from exc
        os.close(slave)
        os.set_blocking(master, False)
        self._fd = master
        self.pid = self._proc.pid
        self._notifier = QSocketNotifier(master, QSocketNotifier.Type.Read, self)
        self._notifier.activated.connect(self._read_posix)

    @staticmethod
    def _set_size(fd, cols, rows):
        import fcntl
        import struct
        import termios
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", max(1, rows), max(1, cols), 0, 0))

    def _read_posix(self, *_args):
        chunks = []
        while True:
            try:
                chunk = os.read(self._fd, 65536)
            except BlockingIOError:
                break
            except OSError:
                chunk = b""
            if not chunk:
                if chunks:
                    self.data.emit(b"".join(chunks))
                self._closed_posix()
                return
            chunks.append(chunk)
            if len(chunks) > 16:
                break
        if chunks:
            self.data.emit(b"".join(chunks))

    def _closed_posix(self):
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier.deleteLater()
            self._notifier = None
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        code = 0
        if self._proc is not None:
            try:
                code = self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                code = self._proc.wait()
        self.exit_code = code
        self.finished.emit(code)

    # -- Windows

    def _start_windows(self, argv, cwd, env, cols, rows):
        try:
            from winpty import PtyProcess as WinPty
        except ImportError as exc:
            raise PtyError("The terminal needs pywinpty on Windows (pip install pywinpty).") from exc
        try:
            self._winpty = WinPty.spawn(subprocess.list2cmdline(argv), cwd=cwd or None, env=env,
                                        dimensions=(rows, cols))
        except Exception as exc:  # noqa: BLE001 (winpty raises plain exceptions)
            raise PtyError(str(exc)) from exc
        self.pid = getattr(self._winpty, "pid", None)
        threading.Thread(target=self._read_windows, daemon=True, name="terminal-read").start()

    def _read_windows(self):
        pty = self._winpty
        while True:
            try:
                text = pty.read(65536)
            except EOFError:
                break
            except Exception:  # noqa: BLE001
                break
            if text:
                self._thread_data.emit(text.encode("utf-8") if isinstance(text, str) else text)
        code = getattr(pty, "exitstatus", 0) or 0
        self._thread_finished.emit(int(code))

    def _on_thread_finished(self, code):
        self.exit_code = code
        self.finished.emit(code)

    # -- both

    def is_running(self):
        if self._winpty is not None:
            return self.exit_code is None
        return self._fd is not None

    def write(self, data):
        if isinstance(data, str):
            data = data.encode("utf-8")
        if self._winpty is not None:
            try:
                self._winpty.write(data.decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                pass
            return
        if self._fd is None:
            return
        view = memoryview(data)
        while view:
            try:
                written = os.write(self._fd, view)
            except BlockingIOError:
                import select
                select.select([], [self._fd], [], 1)
                continue
            except OSError:
                return
            view = view[written:]

    def resize(self, cols, rows):
        if self._winpty is not None:
            try:
                self._winpty.setwinsize(rows, cols)
            except Exception:  # noqa: BLE001
                pass
        elif self._fd is not None:
            try:
                self._set_size(self._fd, cols, rows)
                if self._proc is not None:
                    os.killpg(os.getpgid(self._proc.pid), signal.SIGWINCH)
            except OSError:
                pass

    def terminate(self):
        if self._winpty is not None:
            try:
                self._winpty.terminate(force=True)
            except Exception:  # noqa: BLE001
                pass
            return
        if self._proc is not None and self._proc.poll() is None:
            try:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGHUP)
            except OSError:
                pass
            try:
                self._proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
                except OSError:
                    pass
                self._proc.wait()
        if self._fd is not None:
            if self._notifier is not None:
                self._notifier.setEnabled(False)
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
