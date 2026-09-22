"""Modeless "Update available" dialog.

Shows the new version + release notes and, on "Update now", downloads the
installer (with progress), verifies it, launches it, then closes the app so it
can be replaced and relaunched. Closing the dialog (Cancel, X, Esc) during the
download cancels it — the installer is only ever launched from a download the
user is still waiting for.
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
        self._downloading = False
        self._cancelled = False
        self.setWindowTitle("Update available")
        # Wide enough that "View on GitHub" / "Cancel download" / "Update
        # now" never clip once the card's padding is taken off.
        self.setMinimumWidth(540)

        # Card-like panel around the content instead of bare dialog
        # background. Reuses the existing #SettingsCard rule (SURFACE bg,
        # 1px BORDER, 16px radius) rather than adding a new theme.py
        # selector — it already matches the weight this dialog needs.
        card = QFrame()
        card.setObjectName("SettingsCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(22, 20, 22, 20)
        cl.setSpacing(0)

        title = QLabel(f"IPTV Player {info.version} is available")
        title.setObjectName("UpdateTitle")
        theme.track(title, -0.2)
        sub = QLabel(
            f"You have {updater.current_version()}. The update installs in the "
            "background and reopens the app."
        )
        sub.setObjectName("UpdateSub")
        sub.setWordWrap(True)

        notes = QTextEdit()
        notes.setObjectName("UpdateNotes")
        notes.setReadOnly(True)
        if info.notes:
            notes.setMarkdown(info.notes)  # release notes are GitHub markdown
        else:
            notes.setPlainText("No release notes for this version.")
        notes.setMinimumHeight(170)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        self.status = QLabel("")
        self.status.setObjectName("UpdateStatus")
        self.status.setWordWrap(True)
        self.status.hide()

        self.btn_update = QPushButton("Update now")
        self.btn_update.setDefault(True)
        self.btn_github = QPushButton("View on GitHub")
        self.btn_later = QPushButton("Later")
        for btn in (self.btn_update, self.btn_github, self.btn_later):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # In a QDialog every button is auto-default, so whichever one holds
        # focus is painted as the primary (QPushButton:default). Only "Update
        # now" is the primary action; the others must never take that look.
        for btn in (self.btn_github, self.btn_later):
            btn.setAutoDefault(False)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.btn_github)
        row.addStretch(1)
        row.addWidget(self.btn_later)
        row.addWidget(self.btn_update)

        cl.addWidget(title)
        cl.addSpacing(4)
        cl.addWidget(sub)
        cl.addSpacing(14)
        cl.addWidget(notes, 1)
        cl.addSpacing(12)
        cl.addWidget(self.progress)
        cl.addSpacing(6)
        cl.addWidget(self.status)
        cl.addSpacing(12)
        cl.addLayout(row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addWidget(card)

        self.btn_update.clicked.connect(self._on_update)
        self.btn_github.clicked.connect(self._open_page)
        self.btn_later.clicked.connect(self.reject)
        self._progress.connect(self._set_progress)
        self.btn_update.setFocus()

    # ------------------------------------------------------------------ #
    def _set_status(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))
        tone = "error" if error else ""
        if self.status.property("tone") != tone:
            self.status.setProperty("tone", tone)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)

    def _open_page(self) -> None:
        try:
            webbrowser.open(self._info.page_url)
        except Exception:  # pragma: no cover
            log.debug("Could not open release page", exc_info=True)

    def _set_progress(self, done: int, total: int) -> None:
        if self._cancelled:
            return
        mb = done / 1_048_576
        if total > 0:
            self.progress.setMaximum(total)
            self.progress.setValue(done)
            self._set_status(
                f"Downloading…  {done * 100 // total}%   ({mb:.1f} of {total / 1_048_576:.1f} MB)"
            )
        else:
            self.progress.setMaximum(0)  # indeterminate
            self._set_status(f"Downloading…  {mb:.1f} MB")

    def _set_downloading(self, on: bool) -> None:
        self._downloading = on
        self.btn_update.setEnabled(not on)
        self.btn_github.setEnabled(not on)
        # "Later" turns into a real Cancel while the download runs (it used to
        # be disabled, leaving only X/Esc — which didn't cancel anything).
        self.btn_later.setText("Cancel download" if on else "Later")
        self.progress.setVisible(on)

    def _on_update(self) -> None:
        if not self._info.download_url:
            # No installer asset on this release -> send them to the page.
            self._open_page()
            self.reject()
            return
        self._cancelled = False
        self._set_downloading(True)
        self.progress.setMaximum(0)
        self._set_status("Starting download…")
        run_async(
            updater.download_installer,
            self._info.download_url,
            self._progress.emit,  # thread-safe: emitting a signal
            info=self._info,
            cancelled=lambda: self._cancelled,  # plain bool read, thread-safe
            on_result=self._on_downloaded,
            on_error=self._on_error,
        )

    def _on_downloaded(self, path: str) -> None:
        if self._cancelled or not self.isVisible():
            # Closed while the last bytes arrived: never launch behind the
            # user's back — throw the file away instead.
            updater.discard_download(path)
            return
        self._set_status("Starting installer…")
        try:
            updater.launch_installer(path)
        except Exception as exc:  # noqa: BLE001 - surface it in the dialog
            updater.discard_download(path)
            self._on_error(exc)
            return
        # Close the app cleanly (releases the stream connection + saves config
        # via MainWindow.closeEvent) so the installer can replace files.
        self._downloading = False
        self.accept()
        parent = self.parent()
        if parent is not None:
            parent.close()

    def _on_error(self, exc: Exception) -> None:
        self._set_downloading(False)
        if isinstance(exc, updater.UpdateCancelled) or self._cancelled:
            log.info("Update download cancelled.")
            self._set_status("")
            return
        log.warning("Update download/launch failed: %s", exc)
        if isinstance(exc, updater.UpdateError):
            msg = str(exc)
        else:
            msg = f"Something went wrong ({type(exc).__name__}). You can download it from GitHub instead."
        self._set_status(f"Update failed: {msg}", error=True)
        self.btn_update.setText("Try again")
        self.btn_update.setFocus()  # re-enabled: Enter retries

    # ------------------------------------------------------------------ #
    def reject(self) -> None:
        # Later / Cancel download / Esc / title-bar X all land here.
        if self._downloading:
            self._cancelled = True  # the worker stops at its next chunk
            self._set_downloading(False)
            self._set_status("")
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._downloading:
            self._cancelled = True
            self._set_downloading(False)
        super().closeEvent(event)
