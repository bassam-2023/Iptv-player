"""Background file downloads (VOD movies / series episodes) with a small
modeless progress dialog.

The download itself streams on a QThread (requests, 256 KiB chunks) into a
``.part`` sidecar that's renamed into place only on success, so an
unfinished download never leaves a half-file that looks playable. Each
download owns one worker + one dialog; several can run side by side.

Robustness:
  * Resume — a ``.part`` left by a dropped connection (or by quitting the
    app mid-download) is continued with an HTTP ``Range`` request when the
    server honours it (206); a server that ignores Range (200) restarts it.
  * Retry — transient network failures are retried automatically with a
    short backoff, each attempt resuming from where the last one stopped.
  * Privacy — Xtream stream URLs carry the username/password in their path,
    so NO exception text (requests embeds the URL in it) ever reaches the
    UI or the log: failures are mapped to short plain-language reasons.
  * Shutdown — ``cancel()`` closes the live response so a worker blocked in
    a socket read returns at once, the dialog never waits on the GUI thread,
    and ``shutdown_all()`` stops every running worker before the app quits
    (no "QThread destroyed while still running").

NOTE (provider constraint, see the project notes): most Xtream accounts are
``max_connections=1`` — a download occupies that single slot exactly like a
playing stream does. MainWindow warns before starting one while something is
playing; this module stays policy-free.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QTimer, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

import requests

from . import theme

log = logging.getLogger(__name__)

_CHUNK = 256 * 1024
_CONNECT_TIMEOUT, _READ_TIMEOUT = 8, 45
_RETRIES = 3                 # automatic resume attempts after a network drop
_BACKOFF_S = (2.0, 5.0, 10.0)
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) IPTVPlayer/1.0"

# Every live dialog, so the host can find/stop them (see ``shutdown_all``).
_DIALOGS: list["DownloadDialog"] = []
# Workers that outlived a shutdown wait: kept referenced (never destroyed
# while running) until they finish on their own.
_ORPHANS: list["DownloadWorker"] = []


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"  # pragma: no cover - not with this provider


def _fmt_eta(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


_CRED_PATH = re.compile(r"/(movie|series|live|timeshift)/[^/]+/[^/]+/", re.IGNORECASE)
_CRED_QUERY = re.compile(r"(username|password)=[^&\s]*", re.IGNORECASE)


def redact_url(text: str) -> str:
    """Strip Xtream credentials (``/movie/<user>/<pass>/`` path segments and
    ``username=``/``password=`` query values) from any string that may hold
    a stream URL — for logging only; the UI never shows URLs at all."""
    text = _CRED_PATH.sub(lambda m: f"/{m.group(1)}/***/***/", str(text))
    return _CRED_QUERY.sub(lambda m: f"{m.group(1)}=***", text)


def _http_reason(code: int) -> str:
    if code in (401, 403):
        return f"The provider refused the download (HTTP {code}). " \
               "Your account may not allow downloads, or its one connection is in use."
    if code == 404:
        return "The provider no longer has this title (HTTP 404)."
    if code == 429 or code == 458 or code == 509:
        return f"The provider is limiting connections (HTTP {code}). " \
               "Stop any playback and try again."
    if 500 <= code < 600:
        return f"The provider's server had a problem (HTTP {code}). Try again later."
    return f"The provider rejected the download (HTTP {code})."


class _Cancelled(Exception):
    pass


class _Transient(Exception):
    """A network drop worth an automatic resume attempt."""


class _Fatal(Exception):
    """A failure with a ready, credential-free user message."""


class DownloadWorker(QThread):
    """Streams ``url`` to ``path`` (via ``path + '.part'``), resuming an
    existing part file with HTTP Range when the server allows it."""

    progress = Signal(int, int)   # bytes_done, bytes_total (0 = unknown)
    status = Signal(str)          # transient notice ("Reconnecting…")
    finished_ok = Signal(str)     # final path
    failed = Signal(str)          # human-readable, credential-free reason
    cancelled = Signal(bool)      # True = partial file kept for a later resume

    def __init__(self, url: str, path: str, parent=None) -> None:
        super().__init__(parent)
        self._url = url
        self._path = path
        self._cancel = False
        self._keep_partial = False
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._resp: requests.Response | None = None
        self._session = requests.Session()
        self._session.headers["User-Agent"] = _UA

    # -- control (any thread) --------------------------------------------- #
    def cancel(self, keep_partial: bool = False) -> None:
        """Stop the transfer promptly. ``keep_partial`` leaves the ``.part``
        on disk so a later download to the same path resumes from it."""
        self._keep_partial = keep_partial
        self._cancel = True
        self._wake.set()
        with self._lock:
            resp = self._resp
        if resp is not None:
            # Close the OS socket itself first: that makes a recv() blocked
            # in run() fail at once. resp.close() alone waits for the read
            # to finish (up to the read timeout on a stalled provider), and
            # on Windows shutdown() doesn't wake it either. The socket
            # object http.client keeps is already marked closed (its fd is
            # held open only by the body reader), hence the direct close.
            try:
                sock = _response_socket(resp)
                if sock is not None:
                    real_close = getattr(sock, "_real_close", None)
                    if real_close is not None:
                        real_close()
                    else:  # pragma: no cover - other Python builds
                        sock.shutdown(socket.SHUT_RDWR)
            except Exception:  # noqa: BLE001 - best effort from another thread
                pass
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass

    # -- worker thread ------------------------------------------------------ #
    def run(self) -> None:  # noqa: N802 - QThread override
        part = self._path + ".part"
        try:
            attempt = 0
            while True:
                try:
                    self._transfer(part)
                    break
                except _Transient:
                    if self._cancel:
                        raise _Cancelled() from None
                    if attempt >= _RETRIES:
                        if os.path.exists(part) and os.path.getsize(part) > 0:
                            raise _Fatal(
                                "The connection kept dropping. Your progress is saved — "
                                "press Retry to continue."
                            ) from None
                        raise _Fatal(
                            "Couldn't reach the provider. Check your connection, "
                            "then press Retry."
                        ) from None
                    delay = _BACKOFF_S[min(attempt, len(_BACKOFF_S) - 1)]
                    attempt += 1
                    self.status.emit(f"Connection lost — reconnecting ({attempt}/{_RETRIES})…")
                    if self._wake.wait(delay) or self._cancel:
                        raise _Cancelled() from None
            if self._cancel:
                raise _Cancelled()
            if os.path.exists(self._path):
                os.remove(self._path)
            os.replace(part, self._path)
            self.finished_ok.emit(self._path)
        except _Cancelled:
            if not self._keep_partial:
                _try_remove(part)
            self.cancelled.emit(self._keep_partial)
        except _Fatal as exc:
            if self._cancel:
                if not self._keep_partial:
                    _try_remove(part)
                self.cancelled.emit(self._keep_partial)
            else:
                self.failed.emit(str(exc))
        except OSError as exc:
            log.warning("Download write failed: %s", redact_url(exc))
            if exc.errno == errno.ENOSPC:
                self.failed.emit("The disk is full. Free some space, then press Retry.")
            elif exc.errno in (errno.EACCES, errno.EPERM):
                self.failed.emit("Windows didn't allow saving there. Choose another folder.")
            else:
                self.failed.emit("Couldn't write the file to disk.")
        except Exception:  # noqa: BLE001 - never die silently on "Starting…"
            log.error("Download failed unexpectedly (%s).", redact_url(sys.exc_info()[1]))
            if self._cancel:
                self.cancelled.emit(self._keep_partial)
            else:
                self.failed.emit("The download failed unexpectedly. Press Retry to try again.")
        finally:
            self._session.close()

    def _transfer(self, part: str) -> None:
        """One HTTP attempt: resume from the part file's size if possible.
        Raises _Transient for a retryable drop, _Fatal for a final answer."""
        have = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            resp = self._session.get(
                self._url, stream=True, headers=headers,
                timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT),
            )
        except (requests.ConnectionError, requests.Timeout):
            if self._cancel:
                raise _Cancelled() from None
            raise _Transient() from None
        except requests.RequestException:
            raise _Fatal("Couldn't start the download.") from None
        with self._lock:
            self._resp = resp
        if self._cancel:  # cancelled while connecting
            resp.close()
            raise _Cancelled()
        try:
            if resp.status_code == 416 and have:
                # Range past the end: the part is already complete when its
                # size matches the server's total, otherwise start over.
                total = _content_range_total(resp.headers.get("Content-Range"))
                if total and total == have:
                    self.progress.emit(have, have)
                    return
                _try_remove(part)
                raise _Transient()
            if resp.status_code >= 400:
                raise _Fatal(_http_reason(resp.status_code))
            resumed = resp.status_code == 206 and have > 0
            length = _int_header(resp.headers.get("Content-Length"))
            if resumed:
                total = _content_range_total(resp.headers.get("Content-Range")) or (
                    have + length if length else 0
                )
                done = have
            else:
                total, done = length, 0
            last_emit = 0.0
            self.progress.emit(done, total)
            with open(part, "ab" if resumed else "wb") as fh:
                try:
                    for chunk in resp.iter_content(chunk_size=_CHUNK):
                        if self._cancel:
                            raise _Cancelled()
                        if not chunk:
                            continue
                        fh.write(chunk)
                        done += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.15:  # ~7 updates/s max
                            last_emit = now
                            self.progress.emit(done, total)
                except (_Cancelled, OSError) as exc:
                    if isinstance(exc, OSError) and not _is_disk_error(exc):
                        raise _Transient() from None  # socket closed/reset
                    raise
                except requests.RequestException:
                    if self._cancel:
                        raise _Cancelled() from None
                    raise _Transient() from None
                except Exception:  # noqa: BLE001 - urllib3 internals after close()
                    if self._cancel:
                        raise _Cancelled() from None
                    raise
            self.progress.emit(done, total)
            if total and done < total:
                raise _Transient()  # server closed early — resume the rest
        finally:
            with self._lock:
                self._resp = None
            resp.close()


def _is_disk_error(exc: OSError) -> bool:
    return exc.errno in (errno.ENOSPC, errno.EACCES, errno.EPERM, errno.EROFS, errno.EDQUOT) \
        if hasattr(errno, "EDQUOT") else exc.errno in (errno.ENOSPC, errno.EACCES, errno.EPERM)


def _response_socket(resp) -> socket.socket | None:
    """The socket under a streaming ``requests`` response. http.client
    detaches it from the connection once the body starts, so look in the
    body's reader too (``raw._fp.fp.raw._sock``)."""
    raw = getattr(resp, "raw", None)
    sock = getattr(getattr(raw, "connection", None), "sock", None)
    if sock is None:
        fp = getattr(getattr(raw, "_fp", None), "fp", None)
        sock = getattr(getattr(fp, "raw", None), "_sock", None)
    return sock if isinstance(sock, socket.socket) else None


def _int_header(value) -> int:
    """Content-Length, defensively: duplicated headers arrive joined as
    ``"1234, 1234"`` and some panels send junk."""
    if not value:
        return 0
    try:
        return max(0, int(str(value).split(",")[0].strip()))
    except (TypeError, ValueError):
        return 0


def _content_range_total(value) -> int:
    """Total size from ``Content-Range: bytes 100-199/2000`` (or ``*/2000``)."""
    if not value or "/" not in str(value):
        return 0
    return _int_header(str(value).rsplit("/", 1)[1])


def _try_remove(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:  # pragma: no cover - best-effort cleanup
        pass


def _reveal(path: str) -> None:
    """Open Explorer with ``path`` selected (its folder elsewhere)."""
    if sys.platform == "win32" and os.path.exists(path):
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            return
        except OSError:
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


# --------------------------------------------------------------------------- #
class DownloadDialog(QDialog):
    """Modeless per-download progress card. Owns its worker.

    Closing it mid-transfer asks whether to keep downloading in the
    background (the card reappears when the download ends) or cancel. It
    never blocks the GUI thread waiting for the worker, and it deletes
    itself once closed with nothing left running."""

    def __init__(self, title: str, url: str, path: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Download")
        self.setModal(False)
        self.setFixedWidth(440)
        self._title = title
        self._url = url
        self._path = path
        self._state = "running"   # running | done | failed | cancelled
        self._background = False  # user chose "keep downloading" on close
        self._dispose = False     # delete once the worker has stopped
        self._worker: DownloadWorker | None = None
        self._rate = 0.0
        self._last = (0.0, 0)     # (monotonic, bytes) of the previous sample

        card = QFrame()
        card.setObjectName("DownloadCard")
        body = QVBoxLayout(card)
        body.setContentsMargins(22, 20, 22, 18)
        body.setSpacing(0)

        self._head = QLabel("Downloading")
        self._head.setObjectName("DownloadHead")
        name = QLabel(title)
        name.setObjectName("DownloadName")
        name.setWordWrap(True)
        name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
        name.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

        self._bar = QProgressBar()
        self._bar.setObjectName("DownloadBar")
        self._bar.setRange(0, 0)  # indeterminate until the size is known
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(8)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(8)
        self._stats = QLabel("Connecting…")
        self._stats.setObjectName("DownloadStats")
        self._stats.setFont(theme.mono(10))
        self._pct = QLabel("")
        self._pct.setObjectName("DownloadPct")
        self._pct.setFont(theme.mono(11, QFont.Weight.Bold))
        stats_row.addWidget(self._stats, 1)
        stats_row.addWidget(self._pct, 0, Qt.AlignmentFlag.AlignRight)

        self._note = QLabel("")
        self._note.setObjectName("DownloadNote")
        self._note.setWordWrap(True)
        self._note.setVisible(False)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._alt = QPushButton("")
        self._alt.setObjectName("DownloadAltBtn")
        self._alt.setCursor(Qt.CursorShape.PointingHandCursor)
        self._alt.clicked.connect(self._on_alt)
        self._btn = QPushButton("")
        self._btn.setObjectName("DownloadBtn")
        self._btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn.clicked.connect(self._on_button)
        btn_row.addStretch(1)
        btn_row.addWidget(self._alt)
        btn_row.addWidget(self._btn)

        body.addWidget(self._head)
        body.addSpacing(4)
        body.addWidget(name)
        body.addSpacing(16)
        body.addWidget(self._bar)
        body.addSpacing(9)
        body.addLayout(stats_row)
        body.addSpacing(6)
        body.addWidget(self._note)
        body.addSpacing(14)
        body.addLayout(btn_row)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.addWidget(card)

        _DIALOGS.append(self)
        # Parent teardown (app exit) deletes the dialog without _dispose_now.
        self.destroyed.connect(lambda *_a, d=self: d in _DIALOGS and _DIALOGS.remove(d))
        self._start()

    # -- public ------------------------------------------------------------- #
    def is_active(self) -> bool:
        """True while the transfer is running (or reconnecting)."""
        return self._state == "running"

    def title(self) -> str:
        return self._title

    def stop(self, keep_partial: bool = True) -> None:
        """Stop the transfer without asking (app shutdown). The partial file
        is kept by default so the next download to this path resumes."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel(keep_partial=keep_partial)

    # -- lifecycle ---------------------------------------------------------- #
    def _start(self) -> None:
        self._state = "running"
        self._rate = 0.0
        self._last = (time.monotonic(), -1)
        self._set_state_prop("running")
        self._head.setText("Downloading")
        self._stats.setText("Connecting…")
        self._stats.setVisible(True)
        self._pct.setText("")
        self._note.setVisible(False)
        self._bar.setRange(0, 0)
        self._alt.setText("Hide")
        self._alt.setToolTip("Keep downloading in the background")
        self._alt.setVisible(True)
        self._btn.setText("Cancel")
        if self._worker is not None:
            self._worker.deleteLater()  # the finished previous attempt (Retry)
        worker = DownloadWorker(self._url, self._path, self)
        worker.progress.connect(self._on_progress)
        worker.status.connect(self._on_status)
        worker.finished_ok.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        worker.finished.connect(self._on_worker_stopped)
        self._worker = worker
        worker.start()

    def _on_worker_stopped(self) -> None:
        worker = self.sender()
        if isinstance(worker, DownloadWorker):
            # ``finished`` is emitted just before the thread really exits;
            # this returns within microseconds and makes isRunning() final.
            worker.wait(1000)
        if self._dispose and not self._running():
            self._dispose_now()

    def _running(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _dispose_now(self) -> None:
        if self in _DIALOGS:
            _DIALOGS.remove(self)
        self.deleteLater()

    def _partial_text(self) -> str:
        try:
            size = os.path.getsize(self._path + ".part")
        except OSError:
            return ""
        return f"{_fmt_bytes(size)} saved" if size else ""

    def _set_state_prop(self, state: str) -> None:
        for w in (self._head, self._bar, self._note):
            w.setProperty("state", state)
            w.style().unpolish(w)
            w.style().polish(w)

    def _resurface(self) -> None:
        """A background download ended — bring its card back so the user
        learns the outcome."""
        if self._background and not self.isVisible():
            self._background = False
            self.show()
            self.raise_()

    # -- worker signals ----------------------------------------------------- #
    def _on_progress(self, done: int, total: int) -> None:
        now = time.monotonic()
        t0, b0 = self._last
        if b0 < 0:  # first sample (maybe a resumed offset) — no rate yet
            self._last = (now, done)
        elif now - t0 >= 0.4:
            inst = (done - b0) / (now - t0)
            self._rate = inst if self._rate <= 0 else self._rate * 0.7 + inst * 0.3
            self._last = (now, done)
        if self._state == "running" and self._head.text() != "Downloading":
            self._head.setText("Downloading")
            self._note.setVisible(False)
        speed = f"{_fmt_bytes(self._rate)}/s" if self._rate > 0 else "—"
        if total > 0:
            if self._bar.maximum() != 1000:
                self._bar.setRange(0, 1000)
            frac = min(1.0, done / total)
            self._bar.setValue(int(frac * 1000))
            self._pct.setText(f"{frac * 100:.0f}%")
            eta = ""
            if self._rate > 0 and done < total:
                eta = f"   ·   {_fmt_eta((total - done) / self._rate)} left"
            self._stats.setText(f"{_fmt_bytes(done)} of {_fmt_bytes(total)}   ·   {speed}{eta}")
        else:
            self._stats.setText(f"{_fmt_bytes(done)}   ·   {speed}")

    def _on_status(self, text: str) -> None:
        self._head.setText("Reconnecting")
        self._note.setText(text)
        self._note.setVisible(True)

    def _on_finished(self, path: str) -> None:
        self._state = "done"
        self._set_state_prop("done")
        self._head.setText("Download complete")
        self._bar.setRange(0, 1000)
        self._bar.setValue(1000)
        self._pct.setText("100%")
        size = os.path.getsize(path) if os.path.exists(path) else 0
        self._stats.setText(_fmt_bytes(size) if size else "")
        # One tidy line (a wrapped absolute path breaks at odd places);
        # the full path is the tooltip and "Show in folder" reveals it.
        shown = self._note.fontMetrics().elidedText(
            f"Saved to {os.path.normpath(path)}", Qt.TextElideMode.ElideMiddle, 360
        )
        self._note.setWordWrap(False)
        self._note.setText(shown)
        self._note.setToolTip(os.path.normpath(path))
        self._note.setVisible(True)
        self._alt.setText("Show in folder")
        self._alt.setToolTip("")
        self._btn.setText("Close")
        self._btn.setDefault(True)
        self._resurface()

    def _on_failed(self, reason: str) -> None:
        self._state = "failed"
        self._set_state_prop("failed")
        self._head.setText("Download failed")
        if self._bar.maximum() == 0:
            self._bar.setRange(0, 1000)
            self._bar.setValue(0)
        self._pct.setText("")
        self._stats.setText(self._partial_text())
        self._stats.setVisible(bool(self._stats.text()))
        self._note.setWordWrap(True)
        self._note.setText(reason)
        self._note.setVisible(True)
        self._alt.setText("Retry")
        self._alt.setToolTip("Continue from where it stopped")
        self._btn.setText("Close")
        self._resurface()

    def _on_cancelled(self, kept: bool) -> None:
        self._state = "cancelled"
        self._set_state_prop("failed")
        self._head.setText("Download cancelled")
        self._bar.setRange(0, 1000)
        self._bar.setValue(0)
        self._pct.setText("")
        self._stats.setVisible(True)
        self._stats.setText(
            f"{self._partial_text()} — Retry resumes it" if kept and self._partial_text()
            else "Nothing was saved."
        )
        self._alt.setText("Retry")
        self._alt.setToolTip("")
        self._btn.setText("Close")

    # -- buttons / closing -------------------------------------------------- #
    def _on_alt(self) -> None:
        if self._state == "running":
            self._background = True
            self.hide()
        elif self._state == "done":
            _reveal(self._path)
        elif not self._running():  # failed / cancelled -> Retry (resumes)
            self._start()

    def _on_button(self) -> None:
        if self._state == "running":
            self._confirm_cancel()
        else:
            self.close()

    def _confirm_cancel(self) -> bool:
        """Ask before throwing a transfer away. True if it was cancelled."""
        pct = self._pct.text()
        progress = f" It's {pct} done." if pct else ""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Cancel download?")
        box.setText(f"Cancel downloading “{self._title}”?{progress}")
        box.setInformativeText("The partial file will be deleted.")
        stop = box.addButton("Cancel download", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("Keep downloading", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is stop and self._state == "running":
            self._worker.cancel(keep_partial=False)
            return True
        return False

    def reject(self) -> None:
        # Esc — same rules as the window's close button.
        self.close()

    def _accept_close(self, event) -> None:
        # Not QDialog.closeEvent: it calls reject() -> close(), which is a
        # no-op mid-close, then sees the card still visible and ignores the
        # event — leaving it on screen until the worker unwinds.
        event.accept()
        self.hide()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._state == "running":
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Download in progress")
            box.setText(f"“{self._title}” is still downloading.")
            box.setInformativeText(
                "Keep it downloading in the background? This card comes back when it finishes."
            )
            bg = box.addButton("Keep downloading", QMessageBox.ButtonRole.AcceptRole)
            stop = box.addButton("Cancel download", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Stay here", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(bg)
            box.exec()
            clicked = box.clickedButton()
            if clicked is bg and self._state == "running":
                self._background = True
                event.ignore()
                self.hide()
                return
            if clicked is stop and self._state == "running":
                self._worker.cancel(keep_partial=False)
                self._dispose = True
                self._accept_close(event)
                return
            if self._state == "running":
                event.ignore()
                return
        # Nothing left to download: free the dialog (never wait on the worker
        # here — if it is still unwinding, delete once it stops).
        self._accept_close(event)
        if self._running():
            self._dispose = True
        else:
            QTimer.singleShot(0, self._dispose_now)


# --------------------------------------------------------------------------- #
def active_dialogs() -> list[DownloadDialog]:
    """Every download dialog still alive (running, hidden or finished)."""
    return list(_DIALOGS)


def shutdown_all(timeout_ms: int = 2500) -> bool:
    """Stop every running download (partial files are kept so the same
    download resumes next time) and wait up to ``timeout_ms`` in total for
    the workers to exit. Call once on app quit, before the main window is
    destroyed. Returns True when every worker stopped; any still in a
    connect attempt are detached from their dialog and kept referenced so
    Qt never destroys a running QThread."""
    workers = []
    for dlg in list(_DIALOGS):
        try:
            if dlg._worker is not None and dlg._worker.isRunning():
                dlg._worker.cancel(keep_partial=True)
                workers.append(dlg._worker)
        except RuntimeError:  # dialog's C++ side already gone
            continue
    deadline = time.monotonic() + timeout_ms / 1000
    clean = True
    for w in workers:
        left = int(max(0, deadline - time.monotonic()) * 1000)
        if not w.wait(left):
            clean = False
            w.setParent(None)
            _ORPHANS.append(w)
    return clean
