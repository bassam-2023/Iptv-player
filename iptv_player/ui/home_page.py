"""Home / start page: branding, profile picker, continue-watching, settings.

The app opens straight to the player and resumes the last channel; this page is
reached via the ⌂ Home button (and shown on a first launch with no last channel).
It emits signals that :class:`MainWindow` wires to its existing handlers.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

_GRID_COLS = 3


class HomePage(QWidget):
    profile_chosen = Signal(object)  # Profile
    add_profile_requested = Signal()
    remove_profile_requested = Signal()
    continue_requested = Signal()
    format_changed = Signal(str)  # "ts" / "m3u8"
    check_updates_requested = Signal()
    account_requested = Signal()
    hotkeys_requested = Signal()

    def __init__(self, version: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HomePage")

        # --- header (icon + title + version) --------------------------- #
        icon = QLabel()
        pix = QApplication.windowIcon().pixmap(56, 56)
        if not pix.isNull():
            icon.setPixmap(pix)
        title = QLabel("IPTV Player")
        title.setObjectName("HomeTitle")
        self._version = QLabel(f"v{version}")
        self._version.setObjectName("HomeVersion")
        header = QHBoxLayout()
        header.addWidget(icon)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self._version, 0, Qt.AlignmentFlag.AlignBottom)

        # --- continue watching ----------------------------------------- #
        self.btn_continue = QPushButton("▶  Continue watching")
        self.btn_continue.setObjectName("HomeContinue")
        self.btn_continue.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_continue.clicked.connect(self.continue_requested)
        self.btn_continue.hide()

        # --- playlists (profile cards) --------------------------------- #
        lbl_play = QLabel("PLAYLISTS")
        lbl_play.setObjectName("HomeSection")
        self._grid = QGridLayout()
        self._grid.setSpacing(12)
        grid_host = QWidget()
        grid_host.setLayout(self._grid)

        # --- settings & about ------------------------------------------ #
        lbl_set = QLabel("SETTINGS")
        lbl_set.setObjectName("HomeSection")
        self.chk_hls = QCheckBox("Prefer HLS (.m3u8) streams")
        self.chk_hls.toggled.connect(
            lambda on: self.format_changed.emit("m3u8" if on else "ts")
        )
        btn_acct = QPushButton("Account info")
        btn_acct.clicked.connect(self.account_requested)
        btn_upd = QPushButton("Check for updates")
        btn_upd.clicked.connect(self.check_updates_requested)
        btn_keys = QPushButton("Hotkeys")
        btn_keys.clicked.connect(self.hotkeys_requested)
        btn_rm = QPushButton("Remove current profile")
        btn_rm.clicked.connect(self.remove_profile_requested)
        self.btn_remove = btn_rm

        set_row = QHBoxLayout()
        set_row.addWidget(btn_acct)
        set_row.addWidget(btn_upd)
        set_row.addWidget(btn_keys)
        set_row.addWidget(btn_rm)
        set_row.addStretch(1)

        # --- assemble in a centered, scrollable column ----------------- #
        body = QVBoxLayout()
        body.setContentsMargins(40, 32, 40, 32)
        body.setSpacing(14)
        body.addLayout(header)
        body.addSpacing(6)
        body.addWidget(self.btn_continue)
        body.addWidget(lbl_play)
        body.addWidget(grid_host)
        body.addStretch(1)
        body.addWidget(_divider())
        body.addWidget(lbl_set)
        body.addWidget(self.chk_hls)
        body.addLayout(set_row)

        inner = QWidget()
        inner.setObjectName("HomeInner")
        inner.setLayout(body)
        inner.setMaximumWidth(820)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        center = QWidget()
        center_lay = QHBoxLayout(center)
        center_lay.addStretch(1)
        center_lay.addWidget(inner)
        center_lay.addStretch(1)
        scroll.setWidget(center)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

    # ------------------------------------------------------------------ #
    def set_profiles(self, profiles, active_name: str) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for index, profile in enumerate(profiles):
            card = QPushButton(profile.name)
            card.setObjectName("ProfileCard")
            card.setProperty("active", profile.name == active_name)
            card.setMinimumHeight(66)
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.clicked.connect(
                lambda _=False, p=profile: self.profile_chosen.emit(p)
            )
            self._grid.addWidget(card, index // _GRID_COLS, index % _GRID_COLS)
        add = QPushButton("＋  Add playlist")
        add.setObjectName("AddCard")
        add.setMinimumHeight(66)
        add.setCursor(Qt.CursorShape.PointingHandCursor)
        add.clicked.connect(self.add_profile_requested)
        n = len(profiles)
        self._grid.addWidget(add, n // _GRID_COLS, n % _GRID_COLS)
        self.btn_remove.setEnabled(len(profiles) > 1)

    def set_continue(self, channel_name: str | None) -> None:
        if channel_name:
            self.btn_continue.setText(f"▶  Continue watching — {channel_name}")
            self.btn_continue.show()
        else:
            self.btn_continue.hide()

    def set_format(self, fmt: str) -> None:
        self.chk_hls.blockSignals(True)
        self.chk_hls.setChecked(fmt == "m3u8")
        self.chk_hls.blockSignals(False)


def _divider() -> QFrame:
    line = QFrame()
    line.setObjectName("HomeDivider")
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFixedHeight(1)
    return line
