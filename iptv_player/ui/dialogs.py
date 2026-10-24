"""Designed modal dialogs: the app's replacement for stock QMessageBox.

Every dialog is the same floating glass card (frameless + translucent window,
soft shadow): a header with a tinted icon disc, title and close button, a body,
and a right-aligned button row using the app's button families
(``#HeroResume`` primary gradient, ``#LoginCancelBtn`` secondary,
``#DangerBtn`` destructive). Drag it by the header.

- ``message(parent, title, text, kind)``  — info / warning / error notice
- ``confirm(parent, title, text, ok, cancel, danger)`` -> bool
- ``HotkeysDialog`` — keycaps + what they do
- ``AccountDialog`` — profile tile, status chip, expiry / connections rows
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .icons import nav_icon, win_icon
from .textfmt import clean_name, initials

# kind -> (icon kind, tone) ; tone picks the disc tint in QSS (#DialogIcon[tone=…])
_KINDS = {
    "info": ("info", "accent"),
    "question": ("info", "accent"),
    "warning": ("shield", "warn"),
    "error": ("x", "danger"),
    "danger": ("trash", "danger"),
    "keyboard": ("keyboard", "accent"),
    "account": ("user", "accent"),
}


class CardDialog(QDialog):
    """Frameless modal glass card with a header (icon disc, title, close)."""

    def __init__(self, parent: QWidget | None, title: str, kind: str = "info", width: int = 440) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 34)  # room for the shadow
        self.card = QFrame(self)
        self.card.setObjectName("DialogCard")
        self.card.setFixedWidth(width)
        theme.add_shadow(self.card, blur=60, y=22, alpha=150, radius=18)
        outer.addWidget(self.card)

        col = QVBoxLayout(self.card)
        col.setContentsMargins(24, 20, 16, 22)
        col.setSpacing(0)

        head = QWidget(self.card)
        head.setObjectName("DialogHead")
        hrow = QHBoxLayout(head)
        hrow.setContentsMargins(0, 0, 0, 0)
        hrow.setSpacing(12)
        icon_kind, tone = _KINDS.get(kind, _KINDS["info"])
        disc = QLabel(head)
        disc.setObjectName("DialogIcon")
        disc.setProperty("tone", tone)
        disc.setFixedSize(38, 38)
        disc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tint = {"accent": theme.ACCENT_HI, "warn": theme.GOLD, "danger": theme.DANGER_HI}[tone]
        disc.setPixmap(nav_icon(icon_kind, tint, 20).pixmap(QSize(20, 20)))
        hrow.addWidget(disc, 0, Qt.AlignmentFlag.AlignVCenter)
        ttl = QLabel(title, head)
        ttl.setObjectName("DialogTitle")
        theme.track(ttl, -0.2)
        hrow.addWidget(ttl, 1, Qt.AlignmentFlag.AlignVCenter)
        close = QPushButton(head)
        close.setObjectName("DialogClose")
        close.setIcon(win_icon("close", theme.TEXT_DIM, 12))
        close.setIconSize(QSize(12, 12))
        close.setFixedSize(32, 32)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        close.clicked.connect(self.reject)
        hrow.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        head.mousePressEvent = self._drag
        col.addWidget(head)
        col.addSpacing(16)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 8, 0)
        self.body.setSpacing(10)
        col.addLayout(self.body)
        col.addSpacing(22)
        self.buttons = QHBoxLayout()
        self.buttons.setContentsMargins(0, 0, 8, 0)
        self.buttons.setSpacing(10)
        self.buttons.addStretch(1)
        col.addLayout(self.buttons)
        self.result_key: str | None = None

    # -- building blocks ------------------------------------------------ #
    def add_text(self, text: str) -> QLabel:
        lbl = QLabel(text, self.card)
        lbl.setObjectName("DialogText")
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.addWidget(lbl)
        return lbl

    def add_button(self, label: str, key: str, role: str = "secondary", default: bool = False) -> QPushButton:
        btn = QPushButton(label, self.card)
        btn.setObjectName({"primary": "HeroResume", "danger": "DangerPill"}.get(role, "LoginCancelBtn"))
        btn.setProperty("variant", "dialog")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setMinimumWidth(96)
        btn.clicked.connect(lambda _=False, k=key: self._finish(k))
        if default:
            btn.setDefault(True)
            btn.setFocus()
        self.buttons.addWidget(btn)
        return btn

    def _finish(self, key: str) -> None:
        self.result_key = key
        if key == "cancel":
            self.reject()
        else:
            self.accept()

    def _drag(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not sys.platform.startswith("win"):
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            user32.ReleaseCapture()
            user32.SendMessageW(int(self.winId()), 0x00A1, 0x0002, 0)  # HTCAPTION move
        except Exception:  # pragma: no cover - defensive
            pass


def choose(
    parent: QWidget | None, title: str, text: str, buttons: list[tuple[str, str, str]],
    kind: str = "question", detail: str | None = None, default: str | None = None,
) -> str | None:
    """A prompt with any buttons: ``(label, key, role)`` with role
    primary / secondary / danger. Returns the clicked key (None = closed)."""
    dlg = CardDialog(parent, title, kind)
    dlg.add_text(text)
    if detail:
        dlg.add_text(detail).setObjectName("DialogTextDim")
    for label, key, role in buttons:
        dlg.add_button(label, key, role, default=(key == default))
    dlg.exec()
    return dlg.result_key


def message(parent: QWidget | None, title: str, text: str, kind: str = "info", ok: str = "OK") -> None:
    dlg = CardDialog(parent, title, kind)
    dlg.add_text(text)
    dlg.add_button(ok, "ok", "primary", default=True)
    dlg.exec()


def confirm(
    parent: QWidget | None, title: str, text: str, ok: str = "OK", cancel: str = "Cancel",
    danger: bool = False, kind: str | None = None,
) -> bool:
    dlg = CardDialog(parent, title, kind or ("danger" if danger else "question"))
    dlg.add_text(text)
    # A destructive confirm defaults to Cancel, so Enter never deletes.
    dlg.add_button(cancel, "cancel", "secondary", default=danger)
    dlg.add_button(ok, "ok", "danger" if danger else "primary", default=not danger)
    return dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_key == "ok"


# --------------------------------------------------------------------------- #
_HOTKEYS = (
    (("Space",), "Play / pause"),
    (("F",), "Fullscreen"),
    (("P",), "Picture-in-Picture mini player"),
    (("M",), "Mute"),
    (("↑", "↓"), "Previous / next channel"),
    (("←", "→"), "Skip 10 s back / forward (movies & episodes)"),
    (("Esc",), "Leave fullscreen / PiP"),
    (("2×",), "Double-click the video: fullscreen"),
)


class HotkeysDialog(CardDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, "Keyboard shortcuts", "keyboard", width=500)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(9)
        for r, (keys, what) in enumerate(_HOTKEYS):
            caps = QHBoxLayout()
            caps.setContentsMargins(0, 0, 0, 0)
            caps.setSpacing(6)
            for k in keys:
                cap = QLabel(k, self.card)
                cap.setObjectName("KeyCap")
                cap.setFont(theme.mono(12, QFont.Weight.Bold))
                cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cap.setMinimumWidth(64 if len(k) > 2 else 34)
                caps.addWidget(cap)
            caps.addStretch(1)
            holder = QWidget(self.card)
            holder.setLayout(caps)
            holder.setFixedWidth(128)
            desc = QLabel(what, self.card)
            desc.setObjectName("DialogText")
            grid.addWidget(holder, r, 0)
            grid.addWidget(desc, r, 1)
        self.body.addLayout(grid)
        self.add_button("Done", "ok", "primary", default=True)


class AccountDialog(CardDialog):
    def __init__(self, parent: QWidget | None, profile: str, status: str | None, rows: list[tuple[str, str]]) -> None:
        super().__init__(parent, "Account info", "account", width=460)
        top = QHBoxLayout()
        top.setSpacing(14)
        tile = QLabel(initials(profile or "?", 1), self.card)
        tile.setObjectName("AccountTile")
        tile.setFixedSize(52, 52)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(tile)
        col = QVBoxLayout()
        col.setSpacing(4)
        name = QLabel(clean_name(profile) or profile or "—", self.card)
        name.setObjectName("AccountName")
        col.addWidget(name)
        if status:
            ok = status.casefold() == "active"
            chip = QLabel(status.upper(), self.card)
            chip.setObjectName("StatusChip")
            chip.setProperty("tone", "ok" if ok else "bad")
            chip.setFont(theme.track(theme.mono(10, QFont.Weight.Bold), 1))
            chip_row = QHBoxLayout()
            chip_row.setContentsMargins(0, 0, 0, 0)
            chip_row.addWidget(chip)
            chip_row.addStretch(1)
            col.addLayout(chip_row)
        top.addLayout(col, 1)
        self.body.addLayout(top)
        self.body.addSpacing(8)
        panel = QFrame(self.card)
        panel.setObjectName("DialogPanel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setVerticalSpacing(10)
        for r, (label, value) in enumerate(rows):
            k = QLabel(label, panel)
            k.setObjectName("DialogKey")
            v = QLabel(value, panel)
            v.setObjectName("DialogValue")
            v.setFont(theme.mono(12, QFont.Weight.Medium))
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(k, r, 0)
            grid.addWidget(v, r, 1)
        self.body.addWidget(panel)
        self.add_button("Done", "ok", "primary", default=True)
