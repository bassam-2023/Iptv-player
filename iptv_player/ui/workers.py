"""Tiny QThreadPool helpers so blocking work never freezes the GUI thread.

``run_async(fn, on_result=..., on_error=...)`` runs ``fn()`` on a pooled thread
and delivers the result (or exception) back on the GUI thread via signals.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

log = logging.getLogger(__name__)


class _WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(Exception)
    finished = Signal()


# Keep in-flight workers referenced. Without this the QRunnable (and its
# _WorkerSignals sender) can be garbage-collected the instant run() returns, and
# Qt drops any queued result/error slot calls from a destroyed sender — i.e.
# results silently vanish. We hold each worker until its 'finished' fires.
_active_workers: "set[_Worker]" = set()


class _Worker(QRunnable):
    def __init__(self, fn: Callable[..., Any], *args, **kwargs) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self.signals = _WorkerSignals()
        self.setAutoDelete(False)  # we manage lifetime via _active_workers

    @Slot()
    def run(self) -> None:  # noqa: D401 - QRunnable entry point
        try:
            value = self._fn(*self._args, **self._kwargs)
        except Exception as exc:  # noqa: BLE001 - report everything to caller
            log.debug("Worker raised: %s", exc, exc_info=True)
            self.signals.error.emit(exc)
        else:
            self.signals.result.emit(value)
        finally:
            self.signals.finished.emit()


def run_async(
    fn: Callable[..., Any],
    *args,
    on_result: Callable[[Any], None] | None = None,
    on_error: Callable[[Exception], None] | None = None,
    on_finished: Callable[[], None] | None = None,
    **kwargs,
) -> None:
    """Run ``fn(*args, **kwargs)`` on the global thread pool.

    Callbacks run on the GUI thread (queued signal delivery). Keep ``fn`` free of
    any Qt widget access; touch widgets only in the callbacks.
    """
    worker = _Worker(fn, *args, **kwargs)
    if on_result is not None:
        worker.signals.result.connect(on_result)
    if on_error is not None:
        worker.signals.error.connect(on_error)
    if on_finished is not None:
        worker.signals.finished.connect(on_finished)
    # Release the reference only after all queued callbacks have been delivered.
    _active_workers.add(worker)
    worker.signals.finished.connect(lambda w=worker: _active_workers.discard(w))
    QThreadPool.globalInstance().start(worker)
