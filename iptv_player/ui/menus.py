"""Shared bits for the app's popup menus (QMenu is styled globally in theme.py).

``add_header(menu, ...)`` puts a non-clickable header row at the top of a
menu — a mono number/letter tile, a bold title and a dim subtitle — naming
what the menu acts on (the channel under the gear or the right-click).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget, QWidgetAction

from . import theme
from .textfmt import clean_name


class MenuHeader(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MenuHeader")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 14, 10)
        row.setSpacing(11)
        self._num = QLabel(self)
        self._num.setObjectName("MenuHeaderNum")
        self._num.setFont(theme.mono(12, QFont.Weight.Bold))
        self._num.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._num.setMinimumWidth(34)
        row.addWidget(self._num, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self._title = QLabel(self)
        self._title.setObjectName("MenuHeaderTitle")
        self._sub = QLabel(self)
        self._sub.setObjectName("MenuHeaderSub")
        col.addWidget(self._title)
        col.addWidget(self._sub)
        row.addLayout(col, 1)

    def set(self, title: str, sub: str | None = None, tile: str | None = None) -> None:
        title = clean_name(title) or title
        if len(title) > 34:
            title = title[:33].rstrip() + "…"
        self._title.setText(title)
        self._sub.setText(sub or "")
        self._sub.setVisible(bool(sub))
        self._num.setText(tile or "")
        self._num.setVisible(bool(tile))


def add_header(
    menu: QMenu, title: str, sub: str | None = None, tile: str | None = None
) -> tuple[QWidgetAction, MenuHeader]:
    """Append a header row + separator to ``menu``; returns (action, header)
    so a long-lived menu can re-``set()`` it before each show."""
    header = MenuHeader(menu)
    header.set(title, sub, tile)
    action = QWidgetAction(menu)
    action.setDefaultWidget(header)
    action.setEnabled(False)  # not a hover/click target
    menu.addAction(action)
    menu.addSeparator()
    return action, header
