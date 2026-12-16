"""QThread worker helpers so AI, web, voice and DB tasks never block the GUI."""
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal


class TaskWorker(QThread):
    """Run an arbitrary Python callable on a background thread with cancel support."""

    progress = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[..., Any], *args: Any, parent=None,
                 pass_progress: bool = False, pass_cancel: bool = False, **kwargs: Any):
        super().__init__(parent)
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self._pass_progress = pass_progress
        self._pass_cancel = pass_cancel
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            kwargs = dict(self._kwargs)
            if self._pass_progress:
                kwargs["on_progress"] = self.progress.emit
            if self._pass_cancel:
                kwargs["cancel_event"] = self.cancel_event
            result = self._fn(*self._args, **kwargs)
            if not self.cancel_event.is_set():
                self.succeeded.emit(result)
        except Exception as exc:  # noqa: BLE001 -- marshal background worker error to GUI thread
            if not self.cancel_event.is_set():
                self.failed.emit(str(exc))
