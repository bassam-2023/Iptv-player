"""Profile dialog: name + host/username/password, validated against auth.

Used both for first-run login and for adding/editing a saved profile. On
success, ``self.profile`` (a :class:`Profile`) and ``self.user_info`` are set.
"""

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

from ..config import Profile
from ..xtream import AuthError, XtreamClient, XtreamError
from .workers import run_async

log = logging.getLogger(__name__)


class ProfileDialog(QDialog):
    """Collects + validates an IPTV profile before accepting."""

    def __init__(
        self,
        parent: QWidget | None = None,
        profile: Profile | None = None,
        title: str = "Add IPTV profile",
    ) -> None:
        super().__init__(parent)
        self.profile: Profile | None = None
        self.user_info: dict | None = None

        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(440)

        self.ed_name = QLineEdit(profile.name if profile else "", self)
        self.ed_name.setPlaceholderText("A name for this playlist (e.g. Home)")
        self.ed_host = QLineEdit(profile.host if profile else "", self)
        self.ed_host.setPlaceholderText("http://host:port")
        self.ed_user = QLineEdit(profile.username if profile else "", self)
        self.ed_pass = QLineEdit(profile.password if profile else "", self)
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)

        form = QFormLayout()
        form.addRow("Name", self.ed_name)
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
        for widget in (
            self.btn_ok,
            self.btn_cancel,
            self.ed_name,
            self.ed_host,
            self.ed_user,
            self.ed_pass,
        ):
            widget.setEnabled(not busy)
        self.lbl_status.setText(message)

    def _on_validate(self) -> None:
        name = self.ed_name.text().strip()
        host = self.ed_host.text().strip()
        user = self.ed_user.text().strip()
        pwd = self.ed_pass.text()
        if not (host and user and pwd):
            self.lbl_status.setText("Please fill in host, username and password.")
            return
        if not name:
            name = host.split("://")[-1].strip("/")  # default the name from host

        self._set_busy(True, "Validating…")
        client = XtreamClient(host, user, pwd)
        run_async(
            client.authenticate,
            on_result=lambda info: self._on_auth_ok(name, host, user, pwd, info),
            on_error=self._on_auth_err,
        )

    def _on_auth_ok(self, name: str, host: str, user: str, pwd: str, info: dict) -> None:
        self.user_info = info
        self.profile = Profile(
            name=name,
            host=XtreamClient._normalize_host(host),
            username=user,
            password=pwd,
        )
        log.info(
            "Profile %r validated (status=%s, exp_date=%s).",
            name,
            info.get("status"),
            info.get("exp_date"),
        )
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
