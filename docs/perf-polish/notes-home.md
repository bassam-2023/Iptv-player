# Home page notes (requests for other files + DESIGN.md notes)

## main_window.py (Live/shell agent)
- Hero programme times (V5): `HomePage.set_now_next(now, nxt, fraction, *, start=None, end=None)`
  now takes the current programme's start/stop (epoch seconds or datetimes) and shows a mono
  "15:00 – 15:30 · 18 min left" line. `_parse_now_next` already has `start, stop` of the current
  row (main_window.py ~1995) — return them too and pass `start=, end=` at ~1905. Without them the
  hero simply shows no times line (no regression).
- `set_trending(category, items)` accepts `None` / `[]` (hides the shelf) and strips a trailing
  " (N)" count from the label itself ("From {category}", fallback "More channels"). What to pass
  (skip when the list is Favorites/Recent, drop ids already in Continue/Favorites) is yours.
- `set_recent` / `set_favorites` / `set_trending` now REUSE identical tiles and skip unchanged
  rows; a click opens the item object passed in the LATEST call (card.item), so keep passing
  fresh objects as today — no change needed.
- Home revisit with unchanged data is now ~0.5-3 ms (was 60-85 ms). The remaining first-visit
  cost after zapping is legitimately new tiles (~1.1 ms each to build + first paint).

## theme.py / DESIGN.md (Foundation / lead)
- `#TileCaption` (theme.py ~1193 and ~1521) is no longer used anywhere (the "when"/resume line is
  the in-tile `#TileMeta`). Safe to delete both rules.
- `#RowScroll QScrollBar:horizontal` rules: Home shelves now have the scrollbar AlwaysOff
  (paddles + fade). vod_page's `_rail` also uses `#RowScroll`; once it hides its bar too, those
  rules can go.
- Legacy `QFrame#EmptyState` horizontal strip: home_page's `_empty_state()` helper is deleted;
  every Home/Favorites/Search empty moment is `widgets.EmptyState` now.
- New layout constant in home_page: `_MEASURE = 960` — max width of single-column pages
  (Settings content and the Search column, aligned to the PAGE_GUTTER keyline). Suggest a theme
  token `PAGE_MEASURE = 960` + a DESIGN.md "Spacing" line ("single-column pages cap their
  content at PAGE_MEASURE on the left keyline"); vod/detail pages could share it.
- Hero times label reuses objectName `#SpotSub` with `theme.mono(12)` (numbers in mono; QSS
  keeps the colour). No new objectName.
- `_ToggleSwitch` is now 48x30 (a 2px ring margin around the 44x26 track): TabFocus, Space/Enter
  toggle, ACCENT_HI track on hover when on / TOGGLE_OFF mixed 25% toward TEXT_DIM when off,
  2px ACCENT_LINE ring (radius 15) when `theme.focus_visible`. Worth a DESIGN.md line next to
  the toggle description (theme.py ~1055 comment mentions `_ToggleSwitch`).
- `_NavButton` paints its own keyboard focus ring (1px ACCENT_LINE, radius 10) per S5.
- DashSearch clear button = Qt's `setClearButtonEnabled(True)` (same chip as `#Filter` / library
  search). The custom "x" QAction is gone.
- Settings > App card: the duplicate "Account info" row is removed (the account card keeps its
  button); the grid is now three actions in one row.

## Lead — things the offscreen harness cannot prove
- Wheel over a shelf: `_HScroll` now IGNORES plain vertical wheels (harness:
  `wheel_over_shelf_accepted_by_row: 0`). Qt6 propagates only SPONTANEOUS wheel events to the
  parent, so the harness hands the event to the page by hand (page scrolled 60 px). Confirm with a
  real mouse wheel that the dashboard scrolls with the pointer over a shelf, and that
  tilt-wheel / Shift+wheel glide the shelf.
- Crossfade cost: `motion.crossfade` grabs the outgoing page before switching, so a switch pays
  one render of the page you leave (Guide -> Settings 5.9 -> 21.8 ms; Dash -> Fav 5.5 -> 9.9 ms).
  Never used when Live TV (the video) is either side.
