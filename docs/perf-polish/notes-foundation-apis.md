# Foundation APIs + requests left for other files

## New stable APIs (documented in DESIGN.md "Helpers" + "Motion and shared widgets")

theme.py
- `add_shadow(widget, blur=40, y=14, alpha=150, radius=14, color=None)` — same call as before, now a
  cached underlay sibling (no QGraphicsEffect). Works before/after the widget has a parent. Pass
  `radius=` = the widget's QSS border-radius. Calling it twice updates params.
- `LiveDot(color=LIVE, size=6, parent=None)` — unchanged signature; timer only while visible.
- Tokens: `GLASS`, `GLASS_HOVER`, `PAGE_GUTTER = 40`, `PAGE_TOP = 26`.
- `focus_visible(widget)` (unchanged) for self-painted focus rings.
- `qcolor(token) -> QColor` parses hex AND `rgba(r,g,b,a)` tokens (ACCENT_LINE, BORDER, ...) for hand painting.
- New QSS objectNames: `#RowPaddle`, `#TileMeta`, `#EmptyAction` (alias of LibraryEmptyBtn look),
  `#EmptyIcon` radius now 14 (48px tile). `#DetailSectionTitle` is now 18px/700.

icons.py
- Every QIcon from icons.py has a TEXT_DISABLED Disabled pixmap; the app style also dims any other
  disabled icon/pixmap to 35% (generatedIconPixmap).
- `image_tone(pixmap | QImage) -> (QColor, luma)`; `logo_plate_needed(luma) -> bool` (luma < 0.25).

motion.py (new)
- `install_smooth_scroll(area, orientation=Qt.Orientation.Vertical, duration_ms=200, step_px=None) -> SmoothScroll`
- `animate_bar(bar, target, duration_ms=260)`, `scroll_target(bar) -> int`
- `crossfade(stack, index, duration_ms=150, enabled=True)` — pass enabled=False when either page hosts the video.
- `fade_in(widget, duration_ms=180) -> Fader` (`.value()`, `.start()`, `.finish()`, `.running()`)

widgets.py (new)
- `EmptyState(icon="info", title="", hint="", action=None, parent=None, *, framed=False, top_margin=48, max_width=420)`
  — `.set_content(icon, title, hint="", action=None)`, `.button()`, `.title_label()`, `.hint_label()`,
  signal `action_clicked`.
- `attach_row_paddles(scroll, card_width=None, *, hide_scrollbar=True, fade=True, inset=8) -> RowPaddles`
  — `.page(dir)`, `.set_center_y(y|None)`, `.set_card_width(px)`, `.refresh()`, `.card_pitch()`.

## Requests for files I don't own

home_page.py (Home agent)
- `_HeroArt`: `theme.add_shadow(self, blur=46, y=18, alpha=150, radius=18)` (its art clip is 18).
  Stat cards (`_build_stats_row`, dead code) are fine with the default radius 14.
- S5: `_NavButton.paintEvent` should draw the keyboard focus ring itself:
  `QPen(theme.qcolor(theme.ACCENT_LINE), 1)` rounded rect radius 10 on `rect().adjusted(.5,.5,-.5,-.5)`
  when `theme.focus_visible(self)` — the QSS only gives NavButton the focus wash (its border-left is the
  rail's reserved space, so a QSS ring would be lopsided). `QPushButton#NavButton:checked:hover` (ACCENT_HOVER)
  and `:checked:pressed` (ACCENT_PRESS) are in the sheet now.
- S4: `_NavButton` builds its own icons — add `QIcon.Mode.Disabled` pixmaps (TEXT_DISABLED) or use
  `icons.nav_icon` (which now carries them). The style fallback already dims, so this is optional.
- V13: replace `_empty_state()` with `widgets.EmptyState(..., framed=True, top_margin=...)` for shelves and the
  plain one for Search "Find anything"/"No matches".
- V6: `_HScroll.wheelEvent` must ignore plain vertical wheels (only consume `angleDelta().x()` or Shift);
  then `widgets.attach_row_paddles(row_scroll)` + optionally `motion.install_smooth_scroll(row_scroll, Qt.Orientation.Horizontal)`.
- V2: page margins -> `theme.PAGE_GUTTER` / `theme.PAGE_TOP`.
- V8: in-tile second line uses objectName `TileMeta`.
- V4/V5: `icons.image_tone()` / `icons.logo_plate_needed()` are ready.
- `paint_poster_art` painted straight onto a widget is now cached (QPixmapCache) — no change needed in
  `_BackdropTile` / `_HeroArt`; just keep calling it with the same rect.

vod_page.py (VOD agent)
- `_DetailPoster` add_shadow: default radius 14 matches `#DetailPoster` (14) — no change needed.
- `#DetailSectionTitle` is 18px now (V10) — check the Cast / More-like-this header rows still fit.
- `#SeasonTab:checked` is now the solid ACCENT_HI pill with APP_BG text (shared with GenreChip, S12);
  hover is a neutral WHITE_HOVER wash. If a SeasonTab ever carries an icon, give it an APP_BG-tinted
  "On" pixmap.
- `#EpisodeDownloadBtn` is pinned in QSS to a 34x34 box (1px transparent border + 32 content) — keep
  `setFixedSize(34, 34)`; don't set `min-width` elsewhere.
- `#HeroResume` (all variants) now has a 1px transparent border with padding 1px smaller — same box size.
- V6: vod `_HScroll` (genre chips / More like this) — same wheel fix + paddles as Home.
- V13: the "No results / Couldn't load" panel can become `widgets.EmptyState(..., action=...)`
  (`#LibraryEmpty` QSS is untouched so nothing breaks before you switch).

video_container.py (Player agent)
- Pass radii so the shadow follows the real corners: OsdBar `radius=20`, NowPlayingCard `radius=14`,
  StatusPanel `radius=14`, ReconnectOverlay panel `radius=16`.
- Do not put any QGraphicsEffect back on overlays; LiveDot inside the card is now cheap (≈20 small
  repaints/s, timer stops when the card hides).
- OSD QSS gained `#OsdVolumeBtn:hover/:pressed` discs and slider-handle `:hover/:pressed` rings (same
  handle box, so the value mapping never shifts).

main_window.py (Live/shell agent)
- `_notice` (WindowNotice, radius 12): `theme.add_shadow(self._notice, blur=30, y=10, alpha=140, radius=12)`.
- Page switches: `motion.crossfade(stack, idx, enabled=<neither page hosts the video>)`.
- `#BrowserCatBtn` now has `border: 1px solid transparent; padding: 3px 1px` (same box) so its focus ring fits.
- Live filter "No matches" can use `widgets.EmptyState` (the `#ChannelState*` QSS is untouched).

login.py (whoever owns it)
- `LoginCard` radius=20, `SplashCard` radius=18, `btn_ok` radius=12 and, for the design's violet glow,
  `color=theme.ACCENT` (alpha 107 is already passed). `#LoginCard QPushButton#HeroResume:disabled` keeps a
  transparent 1px border now (was `border: none`, which shrank the button 2px when disabled).

epg_guide.py
- `#EpgPopupWatch` gained a 1px transparent border with padding -1px (same size) + white focus ring.

## Notes for the lead
- build/iptv_player.spec lists no ui modules in hiddenimports (only mpv + QtSvg), so motion.py /
  widgets.py need no spec change (PyInstaller follows the static imports).
- Pre-change harness run against scratchpad/snapshot_pre segfaulted at interpreter exit (after writing
  its JSON) once; the current tree exits 0. Looks like a teardown race in the old code path, not new.
- Remaining live QGraphicsEffect in the harness window: the checked AccentSwatch add_glow (by design).
