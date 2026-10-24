"""Shared composite widgets built from theme tokens (see DESIGN.md).

- ``EmptyState`` — the ONE composition for every "nothing here / no results /
  couldn't load" moment: a 48px accent icon tile, a title, a hint and an
  optional secondary action button, centred in a column capped at 420px.
- ``attach_row_paddles(scroll)`` — Netflix-style carousel chrome for a
  horizontal ``QScrollArea``: round ``#RowPaddle`` buttons shown on hover in
  the directions that can still scroll, plus a right-edge fade while more
  content exists to the right.

Import-light on purpose (theme / icons / motion only — never a page module),
so any page can use them.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from . import motion, theme
from .icons import nav_icon


# --------------------------------------------------------------------------- #
#  Empty / no-results / error state
# --------------------------------------------------------------------------- #
class EmptyState(QWidget):
    """Icon tile + title + hint + optional action, centred (V13).

    ``icon`` is a ``nav_icon`` kind ("search", "funnel", "info", "refresh",
    "movie", ...) or None for no tile. ``action`` is the button label or
    None for no button; clicks emit ``action_clicked``. Swap the whole
    composition with ``set_content(...)`` (e.g. loading -> no matches ->
    error) instead of building a new widget.

    objectNames (styled in theme._qss_home / _qss_vod): ``#EmptyState``,
    ``#EmptyIcon`` (48px ACCENT_FILL tile, radius 14), ``#EmptyTitle``
    (15px/700 TEXT_HI), ``#EmptyHint`` (13px TEXT_DIM), ``#EmptyAction``
    (the secondary button look shared with ``#LibraryMoreBtn``). ``framed=True`` adds the dashed
    SURFACE card (use inside a shelf/row, not for a whole-page state).
    ``top_margin`` is the gap above the icon (48 for a page, less in a row).
    The widget expands horizontally; its content column is at most
    ``max_width`` wide and centred."""

    action_clicked = Signal()

    ICON_SIZE = 48
    GLYPH_SIZE = 22

    def __init__(
        self,
        icon: str | None = "info",
        title: str = "",
        hint: str = "",
        action: str | None = None,
        parent: QWidget | None = None,
        *,
        framed: bool = False,
        top_margin: int = 48,
        max_width: int = 420,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("EmptyState")
        if framed:
            # Only a styled frame paints the dashed #EmptyState card.
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            self.setProperty("framed", True)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(16, top_margin, 16, 24 if framed else 8)
        outer.setSpacing(0)
        body = QWidget(self)
        body.setObjectName("EmptyStateBody")
        body.setMaximumWidth(max_width)
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        # Each optional part carries its own gap (a box margin), so hiding a
        # part never leaves stray spacing behind.
        self._icon_box = QWidget(body)
        il = QVBoxLayout(self._icon_box)
        il.setContentsMargins(0, 0, 0, 16)
        self._icon = QLabel(self._icon_box)
        self._icon.setObjectName("EmptyIcon")
        self._icon.setFixedSize(self.ICON_SIZE, self.ICON_SIZE)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        il.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addWidget(self._icon_box)

        self._title = QLabel(body)
        self._title.setObjectName("EmptyTitle")
        self._title.setWordWrap(True)
        self._title.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        col.addWidget(self._title)

        self._hint = QLabel(body)
        self._hint.setObjectName("EmptyHint")
        self._hint.setWordWrap(True)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._hint.setContentsMargins(0, 6, 0, 0)
        col.addWidget(self._hint)

        self._button_box = QWidget(body)
        bl = QVBoxLayout(self._button_box)
        bl.setContentsMargins(0, 18, 0, 0)
        bl.setSpacing(0)
        self._button = QPushButton(self._button_box)
        self._button.setObjectName("EmptyAction")
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.clicked.connect(self.action_clicked)
        bl.addWidget(self._button, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addWidget(self._button_box)

        # Stretch on both sides + a large stretch on the body: the body takes
        # up to max_width and stays centred in any width.
        outer.addStretch(1)
        outer.addWidget(body, 20, Qt.AlignmentFlag.AlignTop)
        outer.addStretch(1)
        self.set_content(icon, title, hint, action)

    def set_content(
        self, icon: str | None, title: str, hint: str = "", action: str | None = None
    ) -> None:
        """Replace the whole composition: icon kind (None = no tile), title,
        hint ("" hides it) and action label (None hides the button)."""
        if icon:
            self._icon.setPixmap(
                nav_icon(icon, theme.ACCENT_HI, self.GLYPH_SIZE).pixmap(
                    QSize(self.GLYPH_SIZE, self.GLYPH_SIZE)
                )
            )
        self._icon_box.setVisible(bool(icon))
        self._title.setText(title or "")
        self._title.setVisible(bool(title))
        self._hint.setText(hint or "")
        self._hint.setVisible(bool(hint))
        self._button.setText(action or "")
        self._button_box.setVisible(bool(action))

    def button(self) -> QPushButton:
        """The #EmptyAction button (e.g. to add an icon)."""
        return self._button

    def title_label(self) -> QLabel:
        return self._title

    def hint_label(self) -> QLabel:
        return self._hint


# --------------------------------------------------------------------------- #
#  Carousel paddles + edge fade
# --------------------------------------------------------------------------- #
class _EdgeFade(QWidget):
    """A 40px APP_BG gradient (alpha 0 -> 255) over the right edge of a
    carousel viewport: content runs "under" it instead of being cut off.
    Mouse-transparent; static (repainted only when what is under it is)."""

    WIDTH = 40

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        g = QLinearGradient(0, 0, self.width(), 0)
        c0 = QColor(theme.APP_BG)
        c0.setAlpha(0)
        g.setColorAt(0.0, c0)
        g.setColorAt(1.0, QColor(theme.APP_BG))
        p.fillRect(QRectF(self.rect()), g)
        p.end()


class RowPaddles(QObject):
    """Hover paddles + right-edge fade for one horizontal carousel (returned
    by ``attach_row_paddles``; a QObject child of the scroll area).

    - two ``#RowPaddle`` buttons (36px discs, chevron_left / chevron)
      overlaid on the viewport, vertically centred (``set_center_y``), shown
      only while the pointer is over the carousel and only toward a side that
      can still scroll; never in the Tab chain;
    - a click glides (motion.animate_bar) by one viewport minus one card, so
      the card cut off at the edge becomes the first one; repeated clicks
      accumulate;
    - a 40px right-edge fade while more content exists to the right.

    Content changes are picked up from the bar's rangeChanged; call
    ``refresh()`` after anything else that moves the viewport."""

    NAME = "row_paddles"
    SIZE = 36

    def __init__(self, scroll: QScrollArea, card_width: int | None, hide_scrollbar: bool,
                 fade: bool, inset: int) -> None:
        super().__init__(scroll)
        self.setObjectName(self.NAME)
        self._scroll = scroll
        self._card = card_width
        self._inset = inset
        self._center_y: int | None = None
        if hide_scrollbar:
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._fade = _EdgeFade(scroll) if fade else None
        self._left = self._paddle("chevron_left", -1)
        self._right = self._paddle("chevron", 1)
        self._hover = scroll.underMouse()
        bar = scroll.horizontalScrollBar()
        bar.valueChanged.connect(self._sync)
        bar.rangeChanged.connect(self._sync)
        scroll.installEventFilter(self)
        scroll.viewport().installEventFilter(self)
        self.refresh()

    def _paddle(self, kind: str, direction: int) -> QPushButton:
        b = QPushButton(self._scroll)
        b.setObjectName("RowPaddle")
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setIcon(nav_icon(kind, theme.TEXT_HI, 16))
        b.setIconSize(QSize(16, 16))
        b.setFixedSize(self.SIZE, self.SIZE)
        b.clicked.connect(lambda _=False, d=direction: self.page(d))
        b.hide()
        return b

    # -- public --------------------------------------------------------- #
    def page(self, direction: int) -> None:
        """Glide one page left (-1) or right (+1)."""
        bar = self._scroll.horizontalScrollBar()
        width = self._scroll.viewport().width()
        card = self.card_pitch()
        step = max(card, width - card) if card else max(1, int(width * 0.8))
        motion.animate_bar(bar, motion.scroll_target(bar) + direction * step)

    def card_pitch(self) -> int:
        """Card width + spacing: ``card_width`` if given, else measured from
        the first visible widget in the content's layout (0 if unknown)."""
        if self._card:
            return self._card
        inner = self._scroll.widget()
        lay = inner.layout() if inner is not None else None
        if lay is None:
            return 0
        for i in range(lay.count()):
            w = lay.itemAt(i).widget()
            if w is not None and not w.isHidden() and w.width() > 0:
                return w.width() + max(0, lay.spacing())
        return 0

    def set_card_width(self, px: int | None) -> None:
        self._card = px

    def set_center_y(self, y: int | None) -> None:
        """Centre the paddles on ``y`` px from the viewport top (e.g. the
        middle of the tile art, above any caption); None = viewport middle."""
        self._center_y = y
        self.refresh()

    def refresh(self) -> None:
        self._layout()
        self._sync()

    # -- internals ------------------------------------------------------ #
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        t = event.type()
        if obj is self._scroll:
            if t == QEvent.Type.Enter:
                self._hover = True
                self._sync()
            elif t == QEvent.Type.Leave:
                self._hover = False
                self._sync()
            elif t in (QEvent.Type.Resize, QEvent.Type.Show):
                self.refresh()
        elif t == QEvent.Type.Resize:  # the viewport
            self.refresh()
        return False

    def _layout(self) -> None:
        vp = self._scroll.viewport().geometry()
        s = self.SIZE
        cy = vp.top() + (self._center_y if self._center_y is not None else vp.height() // 2)
        self._left.move(vp.left() + self._inset, cy - s // 2)
        self._right.move(vp.left() + vp.width() - self._inset - s, cy - s // 2)
        if self._fade is not None:
            w = _EdgeFade.WIDTH
            self._fade.setGeometry(vp.left() + vp.width() - w, vp.top(), w, vp.height())
            self._fade.raise_()
        self._left.raise_()
        self._right.raise_()

    def _sync(self, *_args) -> None:
        bar = self._scroll.horizontalScrollBar()
        can_left = bar.value() > bar.minimum()
        can_right = bar.value() < bar.maximum()
        self._left.setVisible(self._hover and can_left)
        self._right.setVisible(self._hover and can_right)
        if self._fade is not None:
            self._fade.setVisible(can_right)


def attach_row_paddles(
    scroll: QScrollArea,
    card_width: int | None = None,
    *,
    hide_scrollbar: bool = True,
    fade: bool = True,
    inset: int = 8,
) -> RowPaddles:
    """Give a horizontal carousel ``scroll`` hover paddles + a right-edge
    fade (V6) and, by default, hide its scrollbar (the paddles, Shift-wheel
    / tilt-wheel and the keyboard replace it). ``card_width`` is the card
    pitch (width + spacing) used for paging; measured from the content when
    None. Idempotent: returns the existing controller on a second call.
    Wheel handling is untouched — pair with
    ``motion.install_smooth_scroll(scroll, Qt.Orientation.Horizontal)`` for
    eased tilt/Shift-wheel scrolling (a plain vertical wheel then still
    scrolls the page)."""
    existing = scroll.findChild(QObject, RowPaddles.NAME, Qt.FindChildOption.FindDirectChildrenOnly)
    if existing is not None:
        if card_width is not None:
            existing.set_card_width(card_width)
        return existing
    return RowPaddles(scroll, card_width, hide_scrollbar, fade, inset)


__all__ = ["EmptyState", "RowPaddles", "attach_row_paddles"]
