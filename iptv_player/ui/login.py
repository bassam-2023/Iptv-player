"""Login / config dialog: host, username, password — validated against auth."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..config import Config
from ..xtream import AuthError, XtreamClient, XtreamError
from .workers import run_async

log = logging.getLogger(__name__)


class LoginDialog(QDialog):
    """Collects credentials and validates them before accepting.

    On success the (mutated) :class:`Config` is available as ``self.config``;
    the caller is responsible for persisting it.
    """

    def __init__(self, config: Config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.user_info: dict | None = None  # populated on successful validation

        self.setWindowTitle("IPTV Player — Login")
        self.setModal(True)
        self.setMinimumWidth(420)

        self.ed_host = QLineEdit(config.xtream.host, self)
        self.ed_host.setPlaceholderText("http://host:port")
        self.ed_user = QLineEdit(config.xtream.username, self)
        self.ed_pass = QLineEdit(config.xtream.password, self)
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)

        form = QFormLayout()
        form.addRow("Host", self.ed_host)
        form.addRow("Username", self.ed_user)
        form.addRow("Password", self.ed_pass)

        self.lbl_status = QLabel("", self)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.btn_ok = QPushButton("Validate && Save", self)
        self.btn_ok.setDefault(True)
        self.btn_cancel = QPushButton("Cancel", self)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addWidget(self.lbl_status)
        root.addLayout(buttons)

        self.btn_ok.clicked.connect(self._on_validate)
        self.btn_cancel.clicked.connect(self.reject)

    # ------------------------------------------------------------------ #
    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.btn_ok.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        self.ed_host.setEnabled(not busy)
        self.ed_user.setEnabled(not busy)
        self.ed_pass.setEnabled(not busy)
        self.lbl_status.setText(message)

    def _on_validate(self) -> None:
        host = self.ed_host.text().strip()
        user = self.ed_user.text().strip()
        pwd = self.ed_pass.text()
        if not (host and user and pwd):
            self.lbl_status.setText("Please fill in host, username and password.")
            return

        self._set_busy(True, "Validating…")
        client = XtreamClient(host, user, pwd)

        run_async(
            client.authenticate,
            on_result=lambda info: self._on_auth_ok(host, user, pwd, info),
            on_error=self._on_auth_err,
        )

    def _on_auth_ok(self, host: str, user: str, pwd: str, info: dict) -> None:
        self.user_info = info
        self.config.xtream.host = XtreamClient._normalize_host(host)
        self.config.xtream.username = user
        self.config.xtream.password = pwd
        exp = info.get("exp_date")
        log.info("Login validated (status=%s, exp_date=%s).", info.get("status"), exp)
        self._set_busy(False)
        self.accept()

    def _on_auth_err(self, exc: Exception) -> None:
        self._set_busy(False)
        if isinstance(exc, AuthError):
            title, msg = "Authentication failed", str(exc)
        elif isinstance(exc, XtreamError):
            title, msg = "Connection problem", str(exc)
        else:  # pragma: no cover - unexpected
            title, msg = "Error", f"{type(exc).__name__}: {exc}"
        self.lbl_status.setText(msg)
        QMessageBox.warning(self, title, msg)
