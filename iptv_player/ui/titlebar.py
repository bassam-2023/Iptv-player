"""Custom frameless-window title bar (Midnight-Violet chrome).

Replaces the native Windows title bar per the redesign: a 40px dark strip
with a play mark + app name + active profile on the left, and drawn
minimize/maximize/close glyphs on the right. Purely presentational — the
actual move/resize/window-state logic lives in :class:`MainWindow`, which
connects to this widget's signals.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from . import theme
from .icons import osd_icon, win_icon


class _WinButton(QPushButton):
    """A window-control button that can swap its glyph colour on hover."""

    def __init__(self, kind: str, object_name: str, hover_color: str | None = None) -> None:
        super().__init__()
        self._kind = kind
        self._icon_off = win_icon(kind, theme.WIN_BTN_HI if kind == "close" else theme.WIN_BTN, 12)
        self._icon_on = win_icon(kind, hover_color, 12) if hover_color else self._icon_off
        self.setObjectName(object_name)
        self.setIcon(self._icon_off)
        self.setIconSize(QSize(12, 12))
        # Native Windows caption-button footprint (~46px wide, full bar
        # height, flush to the top-right corner) — the design's 34x28 pills
        # read too small next to every other app's chrome, so this is a
        # deliberate usability override of the mockup (see DESIGN.md).
        self.setFixedSize(46, 40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_kind_icon(self, icon_off, icon_on=None) -> None:
        self._icon_off = icon_off
        self._icon_on = icon_on or icon_off
        # Keep the hover glyph if the swap happens under the pointer (the
        # maximize button is still hovered right after it is clicked).
        self.setIcon(self._icon_on if self.underMouse() else self._icon_off)

    def enterEvent(self, event) -> None:  # noqa: N802
        self.setIcon(self._icon_on)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.setIcon(self._icon_off)
        super().leaveEvent(event)


class TitleBar(QWidget):
    minimize_clicked = Signal()
    maximize_clicked = Signal()
    close_clicked = Signal()
    drag_requested = Signal()
    double_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TitleBar")
        # A QWidget subclass paints its QSS background/border only with
        # WA_StyledBackground (else the #TitleBar hairline never draws).
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(40)

        row = QHBoxLayout(self)
        # Right margin 0 so the close button sits flush in the corner like a
        # native caption button (Fitts's law: the corner pixel must hit it).
        row.setContentsMargins(14, 0, 0, 0)
        row.setSpacing(10)

        mark = QLabel()
        self._mark = mark
        mark.setPixmap(osd_icon("play", theme.ACCENT, 13).pixmap(QSize(13, 13)))
        self._name = QLabel("IPTV Player")
        self._name.setObjectName("TitleAppName")
        self._sep = QLabel("—")
        self._sep.setObjectName("TitleSep")
        self._profile = QLabel("")
        self._profile.setObjectName("TitleProfile")
        self._sep.setVisible(False)

        row.addWidget(mark)
        row.addWidget(self._name)
        row.addWidget(self._sep)
        row.addWidget(self._profile)
        row.addStretch(1)

        # Every glyph brightens under the pointer (close turns white on red).
        self._btn_min = _WinButton("min", "WinMin", hover_color=theme.TEXT_HI)
        self._btn_max = _WinButton("max", "WinMax", hover_color=theme.TEXT_HI)
        self._btn_close = _WinButton("close", "WinClose", hover_color=theme.WHITE)
        self._btn_min.setToolTip("Minimize")
        self._btn_max.setToolTip("Maximize")
        self._btn_close.setToolTip("Close")
        self._btn_min.clicked.connect(self.minimize_clicked)
        self._btn_max.clicked.connect(self.maximize_clicked)
        self._btn_close.clicked.connect(self.close_clicked)
        # Buttons are contiguous (no gap), like native caption buttons.
        btns = QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(0)
        btns.addWidget(self._btn_min)
        btns.addWidget(self._btn_max)
        btns.addWidget(self._btn_close)
        row.addLayout(btns)

    def set_profile(self, name: str) -> None:
        self._profile.setText(name or "")
        self._sep.setVisible(bool(name))

    def set_maximized(self, maximized: bool) -> None:
        kind = "restore" if maximized else "max"
        self._btn_max.set_kind_icon(win_icon(kind, theme.WIN_BTN, 12), win_icon(kind, theme.TEXT_HI, 12))
        self._btn_max.setToolTip("Restore" if maximized else "Maximize")

    def refresh_theme(self) -> None:
        """Re-draw the accent-tinted app mark after theme.set_accent()."""
        self._mark.setPixmap(osd_icon("play", theme.ACCENT, 13).pixmap(QSize(13, 13)))

    # -- drag / double-click-to-maximize, actual work done by MainWindow -- #
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_requested.emit()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)
