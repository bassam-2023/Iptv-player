"""Profile dialog: name + host/username/password, validated against auth.

Used both for first-run login and for adding/editing a saved profile. On
success, ``self.profile`` (a :class:`Profile`) and ``self.user_info`` are set.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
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
from . import theme
from .icons import nav_icon, osd_icon, placeholder_pixmap, win_icon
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
        # Card is a fixed 440px (design spec) + 20px breathing room each side
        # from the content margins below — hug the card, don't float it in a
        # larger frame.
        self.setMinimumWidth(480)
        # Frameless, like every other window in the design (titlebar() is
        # used uniformly across screens, login included) — a modal card has
        # no use for minimize/maximize, so this bar only has a close button.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        titlebar = QWidget()
        titlebar.setObjectName("TitleBar")
        titlebar.setFixedHeight(40)
        tb_row = QHBoxLayout(titlebar)
        tb_row.setContentsMargins(14, 0, 0, 0)  # close flush to the corner
        tb_row.setSpacing(10)
        tb_mark = QLabel()
        tb_mark.setPixmap(osd_icon("play", theme.ACCENT, 13).pixmap(QSize(13, 13)))
        tb_name = QLabel(title)
        tb_name.setObjectName("TitleAppName")
        tb_row.addWidget(tb_mark)
        tb_row.addWidget(tb_name)
        tb_row.addStretch(1)
        tb_close = QPushButton()
        tb_close.setObjectName("WinClose")
        close_off_icon = win_icon("close", theme.WIN_BTN_HI, 12)
        close_on_icon = win_icon("close", theme.WHITE, 12)
        tb_close.setIcon(close_off_icon)
        tb_close.setIconSize(QSize(12, 12))
        # Native caption-button footprint, same as TitleBar's _WinButton.
        tb_close.setFixedSize(46, 40)
        tb_close.setCursor(Qt.CursorShape.PointingHandCursor)
        tb_close.clicked.connect(self.reject)
        # Same white-glyph-on-hover swap as MainWindow's TitleBar (_WinButton)
        # — copied, not shared, per the file's own drag-trick convention above.
        def _close_enter(event, btn=tb_close, icon=close_on_icon):
            btn.setIcon(icon)
            QPushButton.enterEvent(btn, event)

        def _close_leave(event, btn=tb_close, icon=close_off_icon):
            btn.setIcon(icon)
            QPushButton.leaveEvent(btn, event)

        tb_close.enterEvent = _close_enter
        tb_close.leaveEvent = _close_leave
        tb_row.addWidget(tb_close)
        titlebar.mousePressEvent = self._titlebar_mouse_press  # drag the dialog

        card = QFrame()
        card.setObjectName("LoginCard")
        card.setFixedWidth(440)
        theme.add_shadow(card, blur=70, y=30, alpha=128)
        self._card = card  # geometry read back in paintEvent() for the glow
        cl = QVBoxLayout(card)
        cl.setContentsMargins(34, 34, 34, 26)
        cl.setSpacing(0)

        mark = QLabel()
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QApplication.windowIcon().pixmap(52, 52)
        if pix.isNull():
            pix = placeholder_pixmap("IPTV", QSize(52, 52), 14, 16)
        mark.setPixmap(pix)
        cl.addWidget(mark)
        cl.addSpacing(15)
        head = QLabel(title)
        head.setObjectName("LoginTitle")
        theme.track(head, -0.3)
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(head)
        cl.addSpacing(5)
        sub = QLabel("Enter your IPTV login to add this playlist.")
        sub.setObjectName("LoginSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        cl.addWidget(sub)
        cl.addSpacing(24)

        self.ed_name = QLineEdit(profile.name if profile else "")
        self.ed_name.setPlaceholderText("e.g. Home, Cabin")
        self.ed_host = QLineEdit(profile.host if profile else "")
        self.ed_host.setPlaceholderText("http://host:port")
        self.ed_user = QLineEdit(profile.username if profile else "")
        self.ed_user.setPlaceholderText("Username")
        self.ed_pass = QLineEdit(profile.password if profile else "")
        self.ed_pass.setPlaceholderText("Password")
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)

        fields = (
            ("Nickname", "tag", self.ed_name, True),
            ("Host", "globe", self.ed_host, False),
            ("Username", "user", self.ed_user, False),
            ("Password", "lock", self.ed_pass, False),
        )
        # Kept alive alongside the QLineEdits (see theme.FocusGlow docstring)
        # so the soft focus-ring halo isn't garbage-collected mid-dialog.
        self._field_glows = []
        for i, (label_text, glyph, ed, optional) in enumerate(fields):
            ed.setObjectName("LoginField")
            field_action = ed.addAction(
                nav_icon(glyph, theme.ACCENT, 17),
                QLineEdit.ActionPosition.LeadingPosition,
            )
            self._wire_field_focus_icon(ed, field_action, glyph)
            self._field_glows.append(theme.FocusGlow(ed))
            cl.addLayout(self._field_label(label_text, optional))
            cl.addSpacing(7)
            cl.addWidget(ed)
            if i < len(fields) - 1:
                cl.addSpacing(14)

        # Trailing show/hide toggle on the password field (Foundation's "eye"
        # glyph — no separate "hidden" glyph exists in icons.py, so the icon
        # itself stays the same across both states, only the echo mode flips).
        pw_action = self.ed_pass.addAction(
            nav_icon("eye", theme.TEXT_DIM, 16),
            QLineEdit.ActionPosition.TrailingPosition,
        )
        pw_action.triggered.connect(self._toggle_password_visibility)
        cl.addSpacing(14)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("LoginStatus")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        cl.addWidget(self.lbl_status)
        cl.addSpacing(8)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("LoginCancelBtn")
        self.btn_ok = QPushButton("  Validate && save")  # && -> literal & in Qt
        self.btn_ok.setObjectName("HeroResume")
        self.btn_ok.setIcon(nav_icon("shield", theme.WHITE, 17))
        self.btn_ok.setIconSize(QSize(17, 17))
        self.btn_ok.setDefault(True)
        # Design: "a soft violet shadow" under the primary button
        # (0 12px 28px rgba(124,108,255,.42)) -- a per-instance effect, not a
        # shared QSS rule, since #HeroResume is also reused undecorated
        # elsewhere (home_page.py) and QSS has no box-shadow anyway.
        theme.add_shadow(self.btn_ok, blur=28, y=12, alpha=107)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok, 1)
        cl.addLayout(buttons)
        cl.addSpacing(18)

        footer = QHBoxLayout()
        footer.setSpacing(7)
        footer.addStretch(1)
        lock = QLabel()
        lock.setPixmap(nav_icon("lock", theme.TEXT_FAINT, 13).pixmap(13, 13))
        foot = QLabel("Saved only on your PC — never shared.")
        foot.setObjectName("LoginFooter")
        footer.addWidget(lock)
        footer.addWidget(foot)
        footer.addStretch(1)
        cl.addLayout(footer)

        content = QWidget()
        content.setObjectName("Root")
        inner = QVBoxLayout(content)
        inner.setContentsMargins(20, 20, 20, 20)
        inner.addStretch(1)
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(card)
        center.addStretch(1)
        inner.addLayout(center)
        inner.addStretch(1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(titlebar)
        outer.addWidget(content, 1)

        self.btn_ok.clicked.connect(self._on_validate)
        self.btn_cancel.clicked.connect(self.reject)

    def paintEvent(self, event) -> None:  # noqa: N802
        """Paint the QSS background, then a soft violet radial glow behind/
        above the card (design: ~520x420, centered horizontally, fading to
        transparent by ~65% radius) before the card and titlebar (separate
        child widgets) paint on top in the normal Qt pass."""
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        glow_w, glow_h = 520, 420
        cx = self.width() / 2
        cy = self._card.mapTo(self, self._card.rect().topLeft()).y() if hasattr(self, "_card") else self.height() * 0.4
        radius = glow_h / 2
        p.save()
        p.translate(cx, cy)
        p.scale(glow_w / glow_h, 1.0)
        grad = QRadialGradient(0, 0, radius)
        near = QColor(theme.ACCENT)
        near.setAlpha(56)
        far = QColor(theme.ACCENT)
        far.setAlpha(0)
        grad.setColorAt(0.0, near)
        grad.setColorAt(0.65, far)
        grad.setColorAt(1.0, far)
        p.fillRect(QRectF(-radius, -radius, radius * 2, radius * 2), QBrush(grad))
        p.restore()
        p.end()

    def _titlebar_mouse_press(self, event) -> None:
        """Drag the dialog via the OS move-loop (same trick as the main
        window's title bar — see MainWindow._native_move)."""
        if event.button() != Qt.MouseButton.LeftButton or not sys.platform.startswith("win"):
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            user32.ReleaseCapture()
            user32.SendMessageW(hwnd, 0x00A1, 0x0002, 0)  # WM_NCLBUTTONDOWN/HTCAPTION
        except Exception:  # pragma: no cover - defensive
            log.debug("Native dialog move failed.", exc_info=True)

    @staticmethod
    def _field_label(text: str, optional: bool = False) -> QHBoxLayout:
        """The small caption row above a field box (label + optional "optional" tag)."""
        row = QHBoxLayout()
        row.setSpacing(7)
        lbl = QLabel(text)
        lbl.setObjectName("LoginFieldLabel")
        row.addWidget(lbl)
        if optional:
            opt = QLabel("optional")
            opt.setObjectName("LoginFieldOptional")
            row.addWidget(opt)
        row.addStretch(1)
        return row

    @staticmethod
    def _wire_field_focus_icon(ed: QLineEdit, action, glyph: str) -> None:
        """Swap a field's leading glyph to ACCENT_HI while it has focus
        (design: "leading icon ... ACCENT normally, ACCENT_HI when focused").
        QAction icons aren't stylesheet-able, so this is a per-instance
        focus-event override -- the same "assign directly to the event
        method" trick already used above for the close button's hover swap,
        not a shared QSS rule."""
        icon_off = nav_icon(glyph, theme.ACCENT, 17)
        icon_on = nav_icon(glyph, theme.ACCENT_HI, 17)
        action.setIcon(icon_off)

        def _focus_in(event, ed=ed, action=action, icon_on=icon_on):
            action.setIcon(icon_on)
            QLineEdit.focusInEvent(ed, event)

        def _focus_out(event, ed=ed, action=action, icon_off=icon_off):
            action.setIcon(icon_off)
            QLineEdit.focusOutEvent(ed, event)

        ed.focusInEvent = _focus_in
        ed.focusOutEvent = _focus_out

    def _toggle_password_visibility(self) -> None:
        showing = self.ed_pass.echoMode() == QLineEdit.EchoMode.Normal
        self.ed_pass.setEchoMode(
            QLineEdit.EchoMode.Password if showing else QLineEdit.EchoMode.Normal
        )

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
