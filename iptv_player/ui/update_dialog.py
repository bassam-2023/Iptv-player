"""Modeless "Update available" dialog.

Shows the new version + release notes and, on "Update now", downloads the
installer (with progress) and launches it, then closes the app so it can be
replaced and relaunched.
"""

from __future__ import annotations

import logging
import webbrowser

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from .. import updater
from . import theme
from .workers import run_async

log = logging.getLogger(__name__)


class UpdateDialog(QDialog):
    """Non-blocking update prompt. Pass the MainWindow as ``parent``."""

    _progress = Signal(int, int)  # downloaded, total — marshals worker -> GUI

    def __init__(self, info: "updater.UpdateInfo", parent=None) -> None:
        super().__init__(parent)
        self._info = info
        self.setWindowTitle("Update available")
        self.setMinimumWidth(470)

        # Card-like panel around the content instead of bare dialog
        # background. Reuses the existing #SettingsCard rule (SURFACE bg,
        # 1px BORDER, 16px radius) rather than adding a new theme.py
        # selector — it already matches the weight this dialog needs.
        card = QFrame()
        card.setObjectName("SettingsCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(22, 20, 22, 20)
        cl.setSpacing(12)

        head = QLabel(
            f"<b>IPTV Player {info.version}</b> is available."
            f"<br><span style='color:{theme.TEXT_DIM}'>You have {updater.current_version()}.</span>"
        )
        head.setTextFormat(Qt.TextFormat.RichText)

        notes = QTextEdit()
        notes.setReadOnly(True)
        notes.setPlainText(info.notes or "(no release notes)")
        notes.setMinimumHeight(160)

        self.progress = QProgressBar()
        self.progress.hide()
        self.status = QLabel("")
        self.status.setObjectName("UpdateStatus")
        # Dynamic per-instance state (normal vs. error) — toggled between
        # theme.TEXT_DIM and theme.LIVE in code, same exception QSS grants
        # the OSD bar's other truly-dynamic states.
        self.status.setStyleSheet(f"color: {theme.TEXT_DIM};")

        self.btn_update = QPushButton("Update now")
        self.btn_update.setDefault(True)
        self.btn_github = QPushButton("View on GitHub")
        self.btn_later = QPushButton("Later")

        row = QHBoxLayout()
        row.addWidget(self.btn_github)
        row.addStretch(1)
        row.addWidget(self.btn_later)
        row.addWidget(self.btn_update)

        cl.addWidget(head)
        cl.addWidget(notes)
        cl.addWidget(self.progress)
        cl.addWidget(self.status)
        cl.addLayout(row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addWidget(card)

        self.btn_update.clicked.connect(self._on_update)
        self.btn_github.clicked.connect(self._open_page)
        self.btn_later.clicked.connect(self.reject)
        self._progress.connect(self._set_progress)

    # ------------------------------------------------------------------ #
    def _open_page(self) -> None:
        try:
            webbrowser.open(self._info.page_url)
        except Exception:  # pragma: no cover
            log.debug("Could not open release page", exc_info=True)

    def _set_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress.setMaximum(total)
            self.progress.setValue(done)
            self.status.setText(f"Downloading…  {done * 100 // total}%")
        else:
            self.progress.setMaximum(0)  # indeterminate
            self.status.setText("Downloading…")

    def _on_update(self) -> None:
        if not self._info.download_url:
            # No installer asset on this release -> send them to the page.
            self._open_page()
            self.reject()
            return
        self.btn_update.setEnabled(False)
        self.btn_later.setEnabled(False)
        self.btn_github.setEnabled(False)
        self.progress.show()
        self.status.setStyleSheet(f"color: {theme.TEXT_DIM};")
        self.status.setText("Downloading…")
        run_async(
            updater.download_installer,
            self._info.download_url,
            self._progress.emit,  # thread-safe: emitting a signal
            on_result=self._on_downloaded,
            on_error=self._on_error,
        )

    def _on_downloaded(self, path: str) -> None:
        self.status.setText("Starting installer…")
        try:
            updater.launch_installer(path)
        except Exception as exc:  # pragma: no cover - defensive
            self._on_error(exc)
            return
        # Close the app cleanly (releases the stream connection + saves config
        # via MainWindow.closeEvent) so the installer can replace files.
        self.accept()
        parent = self.parent()
        if parent is not None:
            parent.close()

    def _on_error(self, exc: Exception) -> None:
        log.warning("Update download/launch failed: %s", exc)
        self.status.setText(f"Update failed: {exc}")
        self.status.setStyleSheet(f"color: {theme.LIVE};")
        self.progress.hide()
        self.btn_update.setEnabled(True)
        self.btn_later.setEnabled(True)
        self.btn_github.setEnabled(True)
