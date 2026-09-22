"""Profile dialog: name + host/username/password, validated against auth.

Used both for first-run login and for adding/editing a saved profile. On
success, ``self.profile`` (a :class:`Profile`) and ``self.user_info`` are set.

Also home to :class:`ConnectingSplash`, the small branded "Connecting to
<profile>…" card shown while the app signs in at startup.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..config import Profile
from ..xtream import AccountInactiveError, AuthError, XtreamClient, XtreamError
from ..xtream.client import ProviderServerError, ProviderUnreachableError
from . import theme
from .icons import nav_icon, osd_icon, placeholder_pixmap, win_icon
from .workers import run_async

log = logging.getLogger(__name__)

_SPIN_STEP = 30  # degrees per frame
_SPIN_MS = 33  # ~30 fps — smooth enough for a 16-20px arc, cheap on the GUI thread


def _paint_spinner(p: QPainter, rect: QRectF, angle: float, color: str, width: float) -> None:
    """A faint full ring plus a bright ~100° arc starting at ``angle``."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(Qt.BrushStyle.NoBrush)
    track = QColor(color)
    track.setAlpha(48)
    pen = QPen(track, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawEllipse(rect)
    pen.setColor(QColor(color))
    p.setPen(pen)
    # Qt angles are 1/16th degree, counter-clockwise; negate to spin clockwise.
    p.drawArc(rect, int(-angle * 16), int(-100 * 16))


def spinner_icon(angle: float, color: str, size: int = 17) -> QIcon:
    """One frame of the busy spinner as an icon (for a QPushButton)."""
    dpr = 2.0  # render at 2x so the arc stays crisp on scaled displays
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    inset = 2.0
    _paint_spinner(p, QRectF(inset, inset, size - 2 * inset, size - 2 * inset), angle, color, 2.0)
    p.end()
    return QIcon(pm)


class Spinner(QWidget):
    """Small indeterminate busy ring in the current accent. Animates only
    while visible, so a hidden spinner costs nothing."""

    def __init__(self, size: int = 22, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(_SPIN_MS)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._angle = (self._angle + _SPIN_STEP) % 360
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        w = 2.5
        r = QRectF(w, w, self.width() - 2 * w, self.height() - 2 * w)
        _paint_spinner(p, r, self._angle, theme.ACCENT, w)
        p.end()


class ProfileDialog(QDialog):
    """Collects + validates an IPTV profile before accepting."""

    def __init__(
        self,
        parent: QWidget | None = None,
        profile: Profile | None = None,
        title: str = "Add IPTV profile",
        subtitle: str | None = None,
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
        if subtitle is None:
            subtitle = (
                "Update the login details for this playlist."
                if profile is not None
                else "Enter your IPTV login to add this playlist."
            )
        sub = QLabel(subtitle)
        sub.setObjectName("LoginSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        cl.addWidget(sub)
        cl.addSpacing(24)

        self.ed_name = QLineEdit(profile.name if profile else "")
        self.ed_name.setPlaceholderText("e.g. Home, Cabin")
        self.ed_host = QLineEdit(profile.host if profile else "")
        self.ed_host.setPlaceholderText("panel.example.com:8080")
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
            # Editing the flagged field clears its red outline.
            ed.textEdited.connect(
                lambda _t, ed=ed: ed.property("invalid") and self._mark_invalid(None)
            )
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
        self.lbl_status.hide()  # takes no space until there's something to say
        cl.addWidget(self.lbl_status)
        cl.addSpacing(10)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("LoginCancelBtn")
        self.btn_ok = QPushButton("  Validate && save")  # && -> literal & in Qt
        self.btn_ok.setObjectName("HeroResume")
        self.btn_ok.setIcon(nav_icon("shield", theme.WHITE, 17))
        self.btn_ok.setIconSize(QSize(17, 17))
        self.btn_ok.setDefault(True)
        self._ok_text = self.btn_ok.text()
        # Busy state: the primary button's icon becomes a spinning ring.
        self._spin_angle = 0.0
        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(_SPIN_MS)
        self._spin_timer.timeout.connect(self._spin)
        self._attempt = 0  # bumps per validation; stale answers are ignored
        self._attempt_busy = False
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

        def _set_icon(icon) -> None:
            # Focus can move while the dialog is being torn down, after Qt
            # has already deleted the field's QAction.
            try:
                action.setIcon(icon)
            except RuntimeError:
                pass

        def _focus_in(event, ed=ed, icon_on=icon_on):
            _set_icon(icon_on)
            QLineEdit.focusInEvent(ed, event)

        def _focus_out(event, ed=ed, icon_off=icon_off):
            _set_icon(icon_off)
            QLineEdit.focusOutEvent(ed, event)

        ed.focusInEvent = _focus_in
        ed.focusOutEvent = _focus_out

    def _toggle_password_visibility(self) -> None:
        showing = self.ed_pass.echoMode() == QLineEdit.EchoMode.Normal
        self.ed_pass.setEchoMode(
            QLineEdit.EchoMode.Password if showing else QLineEdit.EchoMode.Normal
        )

    # ------------------------------------------------------------------ #
    def _set_status(self, text: str, tone: str = "error") -> None:
        """Inline status under the fields. ``tone`` is "busy" (neutral, dim)
        or "error" — QSS colours it via ``#LoginStatus[tone=…]``."""
        self.lbl_status.setText(text)
        self.lbl_status.setVisible(bool(text))
        if self.lbl_status.property("tone") != tone:
            self.lbl_status.setProperty("tone", tone)
            self.lbl_status.style().unpolish(self.lbl_status)
            self.lbl_status.style().polish(self.lbl_status)

    def show_error(self, error: Exception | str) -> None:
        """Pre-fill the inline error line (e.g. why the saved login failed).

        Given the exception itself, the culprit field is outlined too, exactly
        as after a failed "Validate & save"."""
        if isinstance(error, BaseException):
            msg, field = self._describe_error(error)
        else:
            msg, field = str(error), None
        self._set_status(msg)
        self._mark_invalid(field)

    def _mark_invalid(self, field: QLineEdit | None) -> None:
        """Outline one field as the culprit (or clear every mark with None)."""
        for ed in (self.ed_name, self.ed_host, self.ed_user, self.ed_pass):
            invalid = ed is field
            if bool(ed.property("invalid")) != invalid:
                ed.setProperty("invalid", invalid)
                ed.style().unpolish(ed)
                ed.style().polish(ed)
        if field is not None:
            field.setFocus()
            field.selectAll()

    def _spin(self) -> None:
        self._spin_angle = (self._spin_angle + _SPIN_STEP) % 360
        self.btn_ok.setIcon(spinner_icon(self._spin_angle, theme.WHITE, 17))

    def _set_busy(self, busy: bool, message: str = "") -> None:
        """Lock the form while a validation request is in flight.

        The fields and the primary button are disabled (their :disabled QSS
        makes that visible) and the primary button itself reports progress
        with a spinner. Cancel stays live so a slow/unreachable server never
        traps the user in the dialog.
        """
        for widget in (self.btn_ok, self.ed_name, self.ed_host, self.ed_user, self.ed_pass):
            widget.setEnabled(not busy)
        if busy:
            self.btn_ok.setText("  Validating…")
            self._spin_angle = 0.0
            self._spin()
            self._spin_timer.start()
            self._set_status(message, "busy")
        else:
            self._spin_timer.stop()
            self.btn_ok.setText(self._ok_text)
            self.btn_ok.setIcon(nav_icon("shield", theme.WHITE, 17))
            self._set_status(message)

    def _on_validate(self) -> None:
        if self._attempt_busy:
            return
        name = self.ed_name.text().strip()
        host = self.ed_host.text().strip()
        user = self.ed_user.text().strip()
        pwd = self.ed_pass.text()
        missing = next(
            (ed for ed, val in ((self.ed_host, host), (self.ed_user, user), (self.ed_pass, pwd))
             if not val),
            None,
        )
        if missing is not None:
            self._set_status("Please fill in host, username and password.")
            self._mark_invalid(missing)
            return
        problem = XtreamClient.host_problem(host)
        if problem:
            self._set_status(problem)
            self._mark_invalid(self.ed_host)
            return
        self._mark_invalid(None)

        client = XtreamClient(host, user, pwd)
        # Show the user what we'll actually use ("panel.tv:8080" -> "http://…").
        if self.ed_host.text().strip() != client.host:
            self.ed_host.setText(client.host)
        if not name:
            name = client.display_host  # default the nickname from the host

        self._attempt += 1
        attempt = self._attempt
        self._attempt_busy = True
        self._set_busy(True, f"Signing in to {client.display_host}…")
        run_async(
            client.authenticate,
            on_result=lambda info: self._on_auth_ok(attempt, client, name, user, pwd, info),
            on_error=lambda exc: self._on_auth_err(attempt, exc),
            on_finished=client.close,
        )

    def reject(self) -> None:
        # Cancel/close/Esc mid-validation: forget the in-flight attempt so its
        # late answer can't accept a dialog the user already dismissed.
        self._attempt += 1
        self._attempt_busy = False
        self._spin_timer.stop()
        super().reject()

    def _on_auth_ok(
        self, attempt: int, client: XtreamClient, name: str, user: str, pwd: str, info: dict
    ) -> None:
        if attempt != self._attempt:
            return
        self._attempt_busy = False
        self.user_info = info
        self.profile = Profile(name=name, host=client.host, username=user, password=pwd)
        log.info(
            "Profile %r validated (status=%s, exp_date=%s).",
            name,
            info.get("status"),
            info.get("exp_date"),
        )
        self._set_busy(False)
        self.accept()

    def _describe_error(self, exc: BaseException) -> tuple[str, QLineEdit | None]:
        """User-facing text for a sign-in failure + the field to outline.

        XtreamError text is written for users and never carries the URL /
        credentials; anything else is unexpected, so it stays generic here
        and the detail goes to the log."""
        if isinstance(exc, AccountInactiveError):
            return str(exc), None  # the login is right; nothing to correct
        if isinstance(exc, AuthError):
            return str(exc), self.ed_pass
        if isinstance(exc, ProviderServerError):
            return str(exc), (self.ed_host if exc.status in (403, 404) else None)
        if isinstance(exc, ProviderUnreachableError):
            return str(exc), self.ed_host
        if isinstance(exc, XtreamError):
            return str(exc), self.ed_host
        log.error("Profile validation failed unexpectedly.", exc_info=exc)
        return "Something went wrong while signing in. Please try again.", None

    def _on_auth_err(self, attempt: int, exc: Exception) -> None:
        if attempt != self._attempt:
            return
        self._attempt_busy = False
        self._set_busy(False)
        msg, field = self._describe_error(exc)
        self._set_status(msg)
        self._mark_invalid(field)


class ConnectingSplash(QWidget):
    """Small branded "Connecting to <profile>…" card for app startup.

    Shown while the saved profile signs in (off the GUI thread) and while the
    main window is being built, so a slow or unreachable provider never looks
    like the app failed to launch. After a short grace period it offers
    "Start without waiting" (``skip_requested``) — the main window copes with
    an unreachable provider on its own (network banner + retry).
    """

    skip_requested = Signal()

    _CARD_W = 380
    _SHADOW = 28  # transparent margin the drop shadow paints into
    _SKIP_AFTER_MS = 3000

    def __init__(self, profile_name: str, host: str = "") -> None:
        super().__init__(None)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("IPTV Player")

        card = QFrame()
        card.setObjectName("SplashCard")
        card.setFixedWidth(self._CARD_W)
        theme.add_shadow(card, blur=48, y=16, alpha=140)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(28, 28, 28, 22)
        cl.setSpacing(0)

        mark = QLabel()
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QApplication.windowIcon().pixmap(44, 44)
        if pix.isNull():
            pix = placeholder_pixmap("IPTV", QSize(44, 44), 12, 14)
        mark.setPixmap(pix)
        cl.addWidget(mark)
        cl.addSpacing(14)

        self._title = QLabel()
        self._title.setObjectName("SplashTitle")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        theme.track(self._title, -0.2)
        cl.addWidget(self._title)
        cl.addSpacing(4)

        self._host = QLabel()
        self._host.setObjectName("SplashHost")
        self._host.setFont(theme.mono(9))
        self._host.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(self._host)
        cl.addSpacing(20)

        spin_row = QHBoxLayout()
        spin_row.setSpacing(10)
        spin_row.addStretch(1)
        self._spinner = Spinner(18)
        spin_row.addWidget(self._spinner)
        self._status = QLabel("Signing in…")
        self._status.setObjectName("SplashStatus")
        spin_row.addWidget(self._status)
        spin_row.addStretch(1)
        cl.addLayout(spin_row)
        cl.addSpacing(18)

        # Fixed-height slot so the card doesn't jump when the link appears.
        skip_slot = QWidget()
        skip_slot.setFixedHeight(30)
        sl = QHBoxLayout(skip_slot)
        sl.setContentsMargins(0, 0, 0, 0)
        self._skip = QPushButton("Start without waiting")
        self._skip.setObjectName("SplashSkip")
        self._skip.setCursor(Qt.CursorShape.PointingHandCursor)
        self._skip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._skip.clicked.connect(self.skip_requested.emit)
        self._skip.hide()
        sl.addStretch(1)
        sl.addWidget(self._skip)
        sl.addStretch(1)
        cl.addWidget(skip_slot)

        outer = QVBoxLayout(self)
        m = self._SHADOW
        outer.setContentsMargins(m, m - 8, m, m + 8)  # shadow falls downward
        outer.addWidget(card)

        self._skip_timer = QTimer(self)
        self._skip_timer.setSingleShot(True)
        self._skip_timer.setInterval(self._SKIP_AFTER_MS)
        self._skip_timer.timeout.connect(self._skip.show)
        self._dismissed = False

        self.set_target(profile_name, host)

    def set_target(self, profile_name: str, host: str = "") -> None:
        """Retarget the card (e.g. after the profile was fixed/renamed)."""
        # Measure with the QSS font (#SplashTitle is 17px/800): before the
        # first show the labels still carry the default font, so nothing
        # would be elided and the polished text would overflow the card.
        self._title.ensurePolished()
        self._host.ensurePolished()
        fm = QFontMetrics(self._title.font())
        width = self._CARD_W - 56
        self._title.setText(fm.elidedText(
            f"Connecting to {profile_name}", Qt.TextElideMode.ElideMiddle, width
        ))
        host_fm = QFontMetrics(self._host.font())
        self._host.setText(host_fm.elidedText(host, Qt.TextElideMode.ElideMiddle, width))
        self._host.setVisible(bool(host))

    def set_status(self, text: str, can_skip: bool = True) -> None:
        """Update the line next to the spinner. ``can_skip=False`` hides the
        "Start without waiting" link (e.g. while the window itself builds)."""
        self._status.setText(text)
        if can_skip:
            if not self._skip.isVisible() and not self._skip_timer.isActive():
                self._skip_timer.start()
        else:
            self._skip_timer.stop()
            self._skip.hide()
        QApplication.processEvents()  # paint now: the caller may block next

    def show_centered(self) -> None:
        self.adjustSize()
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.center() - self.rect().center())
        self.show()
        self.raise_()
        self._skip_timer.start()
        QApplication.processEvents()

    def dismiss(self) -> None:
        """Close for good (the main window is up, or startup was aborted)."""
        self._dismissed = True
        self._skip_timer.stop()
        self.close()
        self.deleteLater()

    def closeEvent(self, event) -> None:  # noqa: N802
        # Alt+F4 / taskbar "Close window" while connecting means "don't wait",
        # not "quit" — the caller owns when the splash really goes away.
        if not self._dismissed:
            event.ignore()
            self.skip_requested.emit()
            return
        super().closeEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._skip.isVisible():
            self.skip_requested.emit()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # Frameless: let the user drag the card out of the way.
        if event.button() == Qt.MouseButton.LeftButton and sys.platform.startswith("win"):
            try:
                import ctypes

                user32 = ctypes.windll.user32
                user32.ReleaseCapture()
                user32.SendMessageW(int(self.winId()), 0x00A1, 0x0002, 0)
            except Exception:  # pragma: no cover - defensive
                log.debug("Native splash move failed.", exc_info=True)
            return
        super().mousePressEvent(event)
