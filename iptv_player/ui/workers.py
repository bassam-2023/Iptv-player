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

# Images (channel logos / VOD posters) get their own small pool. A category
# switch or a poster grid can queue ~100 fetches, each holding a thread for
# its full timeout when a logo host black-holes; on the shared global pool the
# next get_streams / get_vod_streams / get_series_info would sit behind them
# in the same FIFO queue. Created lazily (needs a QCoreApplication).
_image_pool: QThreadPool | None = None
_IMAGE_THREADS = 6


def _get_image_pool() -> QThreadPool:
    global _image_pool
    if _image_pool is None:
        _image_pool = QThreadPool()
        _image_pool.setMaxThreadCount(_IMAGE_THREADS)
        _image_pool.setExpiryTimeout(5000)
    return _image_pool


def clear_image_queue() -> None:
    """Drop queued (not yet started) image fetches — e.g. on a category/page
    switch, and on shutdown (QThreadPool's destructor waits for everything
    still pending). In-flight fetches finish; stale ones are dropped by the
    callers' generation checks."""
    if _image_pool is None:
        return
    # tryTake() removes a runnable only if it hasn't started — atomic per
    # worker, so nothing that is already running loses its Python reference.
    for worker in [w for w in _active_workers if w.pool == "image"]:
        if _image_pool.tryTake(worker):
            _active_workers.discard(worker)


class _Worker(QRunnable):
    def __init__(self, fn: Callable[..., Any], *args, **kwargs) -> None:
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs
        self.signals = _WorkerSignals()
        self.pool = "default"
        self.setAutoDelete(False)  # we manage lifetime via _active_workers

    @Slot()
    def run(self) -> None:  # noqa: D401 - QRunnable entry point
        try:
            try:
                value = self._fn(*self._args, **self._kwargs)
            except Exception as exc:  # noqa: BLE001 - report everything to caller
                log.debug("Worker raised: %s", exc, exc_info=True)
                self.signals.error.emit(exc)
            else:
                self.signals.result.emit(value)
            finally:
                self.signals.finished.emit()
        except RuntimeError:
            # App teardown: the signal object's C++ side is already deleted
            # (a job was still running when the window closed). Nothing is
            # listening any more, so there is nothing to deliver.
            log.debug("Worker finished after shutdown; result dropped.")


def run_async(
    fn: Callable[..., Any],
    *args,
    on_result: Callable[[Any], None] | None = None,
    on_error: Callable[[Exception], None] | None = None,
    on_finished: Callable[[], None] | None = None,
    pool: str = "default",
    priority: int = 0,
    **kwargs,
) -> _Worker:
    """Run ``fn(*args, **kwargs)`` on a background thread pool.

    ``pool="image"`` routes logo/poster downloads to a dedicated, bounded pool
    so they can never delay API calls; everything else uses the global pool.
    A higher ``priority`` starts before every queued job of a lower one (FIFO
    among equals). Callbacks run on the GUI thread (queued signal delivery).
    Keep ``fn`` free of any Qt widget access; touch widgets only in the
    callbacks. Returns the job (for ``promote``).
    """
    worker = _Worker(fn, *args, **kwargs)
    worker.pool = pool
    if on_result is not None:
        worker.signals.result.connect(on_result)
    if on_error is not None:
        worker.signals.error.connect(on_error)
    if on_finished is not None:
        worker.signals.finished.connect(on_finished)
    # Release the reference only after all queued callbacks have been delivered.
    _active_workers.add(worker)
    worker.signals.finished.connect(lambda w=worker: _active_workers.discard(w))
    target = _get_image_pool() if pool == "image" else QThreadPool.globalInstance()
    target.start(worker, priority)
    return worker


def promote(worker: _Worker, priority: int) -> None:
    """Move a still-queued image job up to ``priority`` — e.g. a detail page
    asking for the poster its grid tile already queued behind a hundred
    others. A job that already started (or finished) is left alone."""
    if worker.pool != "image" or _image_pool is None or worker not in _active_workers:
        return
    if _image_pool.tryTake(worker):  # atomic: only succeeds while still queued
        _image_pool.start(worker, priority)
