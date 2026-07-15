"""Background file downloads (VOD movies / series episodes) with a small
modeless progress dialog.

The download itself streams on a QThread (requests, 256 KiB chunks) into a
``.part`` sidecar that's renamed into place only on success, so a cancelled
or failed download never leaves a half-file that looks playable. Each
download owns one worker + one dialog; several can run side by side.

NOTE (provider constraint, see the project notes): most Xtream accounts are
``max_connections=1`` — a download occupies that single slot exactly like a
playing stream does. MainWindow warns before starting one while something is
playing; this module stays policy-free.
"""

from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

import requests

from . import theme

_CHUNK = 256 * 1024


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"  # pragma: no cover - not with this provider


class DownloadWorker(QThread):
    """Streams ``url`` to ``path`` (via ``path + '.part'``)."""

    progress = Signal(int, int)   # bytes_done, bytes_total (0 = unknown)
    finished_ok = Signal(str)     # final path
    failed = Signal(str)          # human-readable reason

    def __init__(self, url: str, path: str, parent=None) -> None:
        super().__init__(parent)
        self._url = url
        self._path = path
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:  # noqa: N802 - QThread override
        part = self._path + ".part"
        try:
            with requests.get(self._url, stream=True, timeout=(10, 60)) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                last_emit = 0.0
                with open(part, "wb") as fh:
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
                self.progress.emit(done, total)
            if os.path.exists(self._path):
                os.remove(self._path)
            os.replace(part, self._path)
            self.finished_ok.emit(self._path)
        except _Cancelled:
            _try_remove(part)
            self.failed.emit("Cancelled")
        except requests.RequestException as exc:
            _try_remove(part)
            self.failed.emit(str(exc) or "Network error")
        except OSError as exc:
            _try_remove(part)
            self.failed.emit(str(exc) or "Could not write file")


class _Cancelled(Exception):
    pass


def _try_remove(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:  # pragma: no cover - best-effort cleanup
        pass


class DownloadDialog(QDialog):
    """Modeless per-download progress card. Owns its worker: closing the
    dialog mid-transfer cancels the download."""

    def __init__(self, title: str, url: str, path: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Download")
        self.setModal(False)
        self.setFixedWidth(430)
        self._done = False
        self._started = time.monotonic()

        card = QFrame()
        card.setObjectName("SettingsCard")
        body = QVBoxLayout(card)
        body.setContentsMargins(22, 20, 22, 20)
        body.setSpacing(10)

        head = QLabel("Downloading")
        head.setObjectName("SettingsRowTitle")
        name = QLabel(title)
        name.setObjectName("SettingsRowHint")
        name.setWordWrap(True)
        name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
        name.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

        self._bar = QProgressBar()
        self._bar.setRange(0, 0)  # indeterminate until Content-Length arrives
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(8)

        self._stats = QLabel("Starting…")
        self._stats.setObjectName("SettingsRowHint")
        self._stats.setFont(theme.mono(10))

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self._btn = QPushButton("Cancel")
        self._btn.clicked.connect(self._on_button)
        btn_row.addWidget(self._btn)

        body.addWidget(head)
        body.addWidget(name)
        body.addWidget(self._bar)
        body.addWidget(self._stats)
        body.addLayout(btn_row)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.addWidget(card)

        self._worker = DownloadWorker(url, path, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    # ------------------------------------------------------------------ #
    def _on_progress(self, done: int, total: int) -> None:
        elapsed = max(0.001, time.monotonic() - self._started)
        speed = done / elapsed
        if total > 0:
            if self._bar.maximum() != 1000:
                self._bar.setRange(0, 1000)
            self._bar.setValue(int(done / total * 1000))
            self._stats.setText(
                f"{_fmt_bytes(done)} / {_fmt_bytes(total)}   ·   {_fmt_bytes(speed)}/s"
            )
        else:
            self._stats.setText(f"{_fmt_bytes(done)}   ·   {_fmt_bytes(speed)}/s")

    def _on_finished(self, path: str) -> None:
        self._done = True
        self._bar.setRange(0, 1000)
        self._bar.setValue(1000)
        self._stats.setText(f"Saved to {path}")
        self._btn.setText("Close")
        self._btn.setDefault(True)

    def _on_failed(self, reason: str) -> None:
        self._done = True
        self._bar.setRange(0, 1000)
        self._bar.setValue(0)
        self._stats.setText(reason)
        self._btn.setText("Close")

    def _on_button(self) -> None:
        if self._done:
            self.close()
        else:
            self._worker.cancel()  # failed("Cancelled") flips the button

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._done:
            self._worker.cancel()
        if self._worker.isRunning():
            self._worker.wait(3000)
        super().closeEvent(event)
