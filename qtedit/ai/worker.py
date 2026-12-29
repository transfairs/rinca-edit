"""One AI answer streamed on a worker thread, its pieces delivered to the
GUI thread as signals."""
import threading

from PySide6.QtCore import QObject, Signal

from qtedit.ai.providers import ProviderError, Result


class AiJob(QObject):
    text = Signal(str)  # each piece of the answer
    finished = Signal(object)  # Result (also when cancelled)
    failed = Signal(str)

    def __init__(self, provider, request, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.request = request
        self.answer = ""
        self._cancel = threading.Event()
        self._thread = None
        self.done = False
        self.text.connect(self._collect)

    def _collect(self, piece):
        self.answer += piece

    def start(self):
        self._thread = threading.Thread(target=self._run, name="ai-job", daemon=True)
        self._thread.start()
        return self

    def cancel(self):
        self._cancel.set()

    def cancelled(self):
        return self._cancel.is_set()

    def _run(self):
        try:
            result = self.provider.stream(self.request, self.text.emit, self._cancel.is_set)
        except ProviderError as exc:
            self._finish(error=str(exc))
            return
        except Exception as exc:  # noqa: BLE001 (a provider bug must not kill the app)
            self._finish(error=f"{type(exc).__name__}: {exc}")
            return
        self._finish(result=result or Result())

    def _finish(self, result=None, error=None):
        try:
            if error is not None:
                self.failed.emit(error)
            else:
                self.finished.emit(result)
        except RuntimeError:
            pass  # the job's owner is gone

    def wait(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)
