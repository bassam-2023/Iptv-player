# Midnight-Violet — IPTV Player design system

The single source of truth for how the app looks. **All** styling flows from
`iptv_player/ui/theme.py`. If you are adding UI, read this first.

## Hard rules

1. **No hard-coded colours in widgets.** Never put a hex/rgba in a `.py` widget.
   Import a token from `theme.py` (e.g. `theme.ACCENT`) or — far better — give the
   widget a semantic `objectName` and add a rule to `theme.STYLESHEET`.
2. **Style centrally by objectName** via `theme.STYLESHEET`. The only allowed
   per-widget `setStyleSheet` are `theme.OSD_STYLE` (the video OSD) and genuinely
   dynamic, per-instance states.
3. **One accent: violet.** Reserved signal colours, used for nothing else:
   - `LIVE` red `#FF4D6D` → on-air / live only
   - `OK` green `#36D399` → HD / active / connected only
   - `GOLD` `#E5B567` → 4K only
4. **Numbers use mono.** Times, durations, channel numbers, ratings, stats, and
   badges use JetBrains Mono via `theme.mono(size, weight)`. Everything else uses
   Hanken Grotesk (the app base font). Both fall back (Segoe UI / Consolas) if the
   `.ttf`s aren't bundled in `iptv_player/resources/fonts/`.
5. **Depth lives in code, not QSS.** QSS has no `box-shadow`/`backdrop-filter`. Use
   `theme.add_shadow(widget, blur, y, alpha, radius=…)` for soft shadows (a cached
   underlay widget, see Helpers). Gradients use `qlineargradient(...)`; `rgba()`
   alpha is **0–255**, not 0–1.
6. **No `QGraphicsEffect` on anything that updates often or overlaps the
   video.** An effect (shadow, opacity, blur) re-renders its widget's whole
   subtree offscreen on *every* repaint of any child, and over the GL video
   each of those repaints is a full window composition. Shadows →
   `theme.add_shadow` (underlay), pulsing → `theme.LiveDot` (self-painted
   alpha), fades → `motion.py` (painted opacity). `theme.add_glow` is the one
   effect left, and only for transient hover/selection halos on static
   widgets. Qt widgets over the video (OSD, now-playing card, badges, toasts)
   must keep their update rate low and their dirty rects small.
7. **One page keyline.** Every sidebar page's content starts `theme.PAGE_GUTTER`
   (40px) from the sidebar and `theme.PAGE_TOP` (26px) below the title bar —
   never a per-page literal, so the content edge never jumps between pages.
8. **Page scroll areas glide.** Call `motion.install_smooth_scroll(area)` on
   every page-level (pixel-scrolled) scroll area; carousels use
   `widgets.attach_row_paddles` (+ a horizontal smooth scroll) instead of a
   visible scrollbar, and must not swallow the page's vertical wheel.
9. **Empty states are one composition.** Every "nothing here / no matches /
   couldn't load" moment is a `widgets.EmptyState` — never a page-specific
   card or label stack.

## Tokens (`theme.py`)

| Group   | Token | Value | Use |
|---------|-------|-------|-----|
| Surface | `APP_BG` | `#0A0C14` | window / page background |
|         | `SURFACE` | `#11131D` | sidebar, inputs |
|         | `SURFACE_DEEP` | `#0D0F18` | darker-than-`SURFACE` tone — Live TV `#ChannelBrowser` column bg |
|         | `PANEL` | `#0E1119` | card/panel background (e.g. behind `#LoginCard`) |
|         | `CARD` | `#161A26` | cards, tiles, menus |
|         | `RAISED` | `#1D2230` | hover / raised |
| Accent  | `ACCENT` | `#7C6CFF` | primary violet |
|         | `ACCENT_HI` | `#9A8CFF` | bright (hover / icons) |
|         | `ACCENT_DEEP` | `#5B4BE0` | deep (gradient end) |
|         | `ACCENT_FILL` | `rgba(124,108,255,36)` | selected/checked tint (~14%) |
|         | `ACCENT_LINE` | `rgba(124,108,255,102)` | accent border (~40%) |
| Text    | `TEXT_HI` `#F3F4FA` · `TEXT` `#C5CAD8` · `TEXT_DIM` `#868DA0` · `TEXT_FAINT` `#565D70` | | heading → disabled ramp |
| Signal  | `LIVE` `#FF4D6D` · `OK` `#36D399` · `GOLD` `#E5B567` | | see rule 3 |
|         | `LIVE_FILL` `rgba(255,77,109,46)` · `LIVE_LINE` `rgba(255,77,109,102)` | | LIVE-tint bg/border dedup — `LivePill`/`LiveChipRed`/`LiveChipRedFlat` family only, **not** the neutral `#LiveChip` |
| Lines   | `BORDER` `rgba(255,255,255,20)` · `HAIRLINE` `rgba(255,255,255,14)` | | borders / dividers |
|         | `BORDER_STRONG` `rgba(255,255,255,26)` | | ~10% hairline for chrome floating over video/art (`NowPlayingCard`, `VideoGearBtn`, `OsdBar`, `LoginField`, etc.) |
| Glass   | `GLASS` `rgba(255,255,255,31)` · `GLASS_HOVER` `rgba(255,255,255,48)` | | translucent secondary buttons over artwork (`SpotGlassBtn`, `HeroSecondary`, `FeaturedDetailsBtn`): hover **brightens** the glass, never swaps to an opaque slab |
| Gradient| `GRAD_ACCENT` (violet, ~135deg diagonal) · `GRAD_HERO` (deep violet, diagonal) | | buttons / hero |
| Layout  | `PAGE_GUTTER` `40` · `PAGE_TOP` `26` | | page content keyline (left/right) and top inset for every sidebar page |
|         | `PAGE_MEASURE` `960` | | max content width of single-column pages (Settings, Search) |

**Radii:** controls 10 · cards/tiles 12–14 · hero/panels 16–20 · pills 999.
**Spacing:** 8-based — 8 / 12 / 16 / 20 / 24 / 34; page gutter = `theme.PAGE_GUTTER`
(40), page top = `theme.PAGE_TOP` (26) — use the tokens, not literals.
Single-column pages (Settings, Search) cap their content at `theme.PAGE_MEASURE`
(960) on the left keyline; they never centre it.

## Active / selected convention

- Nav items & list rows: **`ACCENT_FILL` background + a 3px `ACCENT` left-rail,
  painted via `theme.draw_active_rail()`** (a short floating inset bar, not a
  full-bleed QSS `border-left`) — see `theme.draw_active_rail` under Helpers.
- Cards / tiles / inputs: **1px `ACCENT_LINE` (or `ACCENT`) border.**
- Chips / tabs (`GenreChip`, `SeasonTab`): **one selected look — a solid
  `ACCENT_HI` pill with `APP_BG` text**. Hover is neutral (`RAISED` /
  `WHITE_HOVER` fill, no accent border): the accent border is reserved for
  selection and keyboard focus, so "hovered" never reads as "selected".
- Keyboard focus rings never change a control's box size (they recolour an
  existing 1px border — buttons that had none reserve a transparent one with
  1px less padding) and never look like hover: bordered buttons → `ACCENT`
  ring, gradient/solid primaries → `WHITE` ring, flat buttons → hover wash +
  `ACCENT_LINE` ring, a selected chip → `WHITE` ring.
- Primary button: **`GRAD_ACCENT` fill, white text** (`HeroResume`, default
  buttons); pressed = `GRAD_ACCENT_PRESS` (never a pale fill). `QPushButton#HeroResume` supports a `variant` dynamic property (never
  `size` — that is QWidget's own QSize property, so the string never sticks) —
  default padding 14×30, `[variant="detail"]` 13×30 (`MovieDetail`'s Play),
  `[variant="series"]` 12×26 (`SeriesDetail`'s Resume) — remember
  `style().unpolish()`/`.polish()` after `setProperty()`.

## Helpers

- `theme.apply_theme(app)` — loads fonts, sets base font, applies `STYLESHEET`.
- `theme.mono(size=12, weight=Medium)` → QFont for numerics.
- `theme.add_shadow(widget, blur=40, y=14, alpha=150, radius=14, color=None)` →
  soft drop-shadow, **without** a `QGraphicsEffect`: a `_ShadowUnderlay` — a
  mouse-transparent, non-focusable sibling stacked directly under `widget` in
  its parent — paints a pre-blurred pixmap (Qt's own blur, matched to the old
  drop-shadow falloff; nine-slice composed, so resizing never re-blurs;
  templates cached). It follows the widget's move/resize, show/hide,
  raise/lower, re-parenting (call it before or after `layout.addWidget`) and
  deletion. Pass `radius` = the widget's QSS border-radius. The shadow draws in
  the parent, so leave room around the card (a parent that clips, clips the
  shadow — same as before). Calling it again updates the parameters.
- `theme.LiveDot(color, size, *, schedule=None)` → the pulsing LIVE dot:
  paints its own alpha (cosine ease 1→.35→1 over 1.6s) at ~20 fps, repainting
  only its own pixels; its timer runs only while it is visible. Over the
  video pass `schedule=` (the player's `_FrameSync.call_soon`) so each repaint
  runs just after a video frame — never inside one (see below).
- `theme.add_glow(widget, color, blur=10, alpha=200)` → symmetric colored halo
  (`QGraphicsDropShadowEffect`, no offset) — e.g. the violet ring around a
  checked `AccentSwatch` in Settings > Appearance.
- `theme.track(widget_or_font, px)` → applies real letter-spacing
  (`QFont.setLetterSpacing(AbsoluteSpacing, px)`), since QSS `letter-spacing`
  is a silent no-op in Qt. Pass a `QLabel`/`QWidget` to mutate its font in
  place (also returns the `QFont`), or a `QFont` to get a spaced copy back.
- `theme.FocusGlow(widget, color=ACCENT, blur=9, alpha=90)` — install on a
  `QLineEdit` for a soft ~3px accent halo on focus (design's
  `box-shadow: 0 0 0 3px rgba(124,108,255,.14)`), removed on blur. Keep a
  reference (`self._glow = theme.FocusGlow(ed)`) so it isn't garbage
  collected.
- `theme.draw_active_rail(painter, rect, color=ACCENT, width=3, inset=8)` —
  call from a selected/checked item's `paintEvent` to paint the design's
  floating inset selection rail (a short rounded bar, inset ~8px top/bottom)
  instead of a QSS `border-left`. Used by `_NavButton` (sidebar) and
  `_ChannelRow` (Live TV). The QSS `:checked`/`[selected="true"]` rules for
  both keep `border-left: 3px solid transparent` purely to reserve the same
  layout space — the rail itself is painted, not styled.
- `theme.OSD_STYLE` — scoped stylesheet for the video OSD bar only.
- `theme.qcolor(token)` → `QColor` for any token, including the QSS
  `rgba(r,g,b,a)` ones (`ACCENT_LINE`, `BORDER`…) that `QColor(str)` can't
  parse — for painters drawing a token by hand (read it at paint time).
- `theme.focus_visible(widget)` — True while `widget` has keyboard focus
  (for self-painted focus rings, e.g. `_NavButton`, tiles, toggles).
- **Disabled icons dim.** Every `QIcon` from `icons.py` carries an explicit
  Disabled pixmap in `TEXT_DISABLED`, and `_TabFocusStyle.generatedIconPixmap`
  renders any other disabled icon/pixmap at 35% opacity (Qt's default grey
  wash *brightens* glyphs on this dark palette). Hand-built `QIcon`s should
  `addPixmap(…, QIcon.Mode.Disabled)` too.
- `icons.image_tone(pixmap_or_qimage)` → `(QColor, luma 0..1)`: the
  saturation-weighted dominant colour + mean luma of a logo/poster (16×16
  sample, alpha ≥ 0.3, memoised by `cacheKey()`, thread-safe for a `QImage`).
  Use it to tint a logo tile / the hero from the logo itself.
  `icons.logo_plate_needed(luma)` → True (luma < 0.25) when a dark logo would
  vanish on a dark tile: draw it on a light `TEXT_HI` plate.
- `icons.logo_tile(logo, edge, radius, inset=4)` → the ONE small-logo look
  (Live list rows 38px, Search rows 40px, the Guide's channel column 38px,
  the now-playing card 42px): the logo fitted whole on a rounded `RAISED`
  tile, or on the light plate when `logo_plate_needed`; cached per (logo,
  size, dpr), so painting it is one blit. A channel looks the same on every
  screen.
- **Tooltips** are rounded cards like the menus: `_TabFocusStyle.polish`
  makes the `QTipLabel` frameless + translucent and `_TipCardPainter` paints
  the `CARD` fill + `ACCENT_LINE` hairline (radius 8); `QToolTip` QSS only
  sets text colour and box metrics.

## Motion (`ui/motion.py`) and shared widgets (`ui/widgets.py`)

Both modules are import-light (theme/icons only — never a page module).

- `motion.install_smooth_scroll(area, orientation=Qt.Vertical, duration_ms=300,
  step_px=None)` → `SmoothScroll`. Mouse-wheel **notches** glide on a soft
  cubic (Hermite) ease that starts at the scroll's current speed and ends at
  rest: from rest it starts at 1.6× the average speed (OutCubic's 3× read as
  a jump), and quick notches accumulate onto the in-flight target while the
  speed carries over, so a fast spin is one continuous motion. Driven by a
  precise 8 ms timer evaluated by elapsed time. Touchpad `pixelDelta`,
  Ctrl/Alt-wheel and (vertical areas) Shift/tilt pass through to Qt; at the
  end of the range the event is *not* swallowed (Qt's default chaining to an
  outer page applies). A horizontal controller animates tilt / Shift-wheel and
  lets the plain wheel scroll the page. Idempotent; lives as a child of the
  area. For pixel-scrolled areas (`ScrollPerPixel` item views like the Live
  TV channel list included; not per-item lists).
- `motion.animate_bar(bar, target, duration_ms=260)` /
  `motion.scroll_target(bar)` — eased programmatic scroll (paddles, "back to
  top"); shares the bar's animation with the wheel smoothing, and any other
  move of the bar (drag, keys, `ensureVisible`, `setValue`) cancels it.
- `motion.crossfade(stack, index, duration_ms=150, enabled=True)` — snapshot
  the outgoing page, switch immediately (new page live), fade the snapshot out
  in a mouse-transparent overlay. Pass `enabled=False` whenever either page
  hosts the GL video. Re-entrant.
- `motion.fade_in(widget, duration_ms=180)` → `Fader` — call when an image
  arrives; in `paintEvent` use `p.setOpacity(fader.value())`. Repaints only
  while fading. **Art arrival:** poster / backdrop / episode-still art
  cross-fades (180 ms) from what was on screen (the generative stand-in) only
  when something of that title was already painted; cached art on open and
  art for off-screen / pooled tiles shows instantly (no animation object).
- `widgets.EmptyState(icon, title, hint="", action=None, parent=None, *,
  framed=False, top_margin=48, max_width=420)` — 48px `#EmptyIcon` tile
  (`nav_icon` kind, `ACCENT_FILL`, radius 14) + `#EmptyTitle` (15/700) +
  `#EmptyHint` (13, `TEXT_DIM`) + optional `#EmptyAction` button
  (`action_clicked`), centred in a ≤420px column. `set_content(icon, title,
  hint, action)` swaps states (loading → no matches → error). `framed=True`
  gives the dashed `SURFACE` card for an empty shelf.
- `widgets.attach_row_paddles(scroll, card_width=None, *, hide_scrollbar=True,
  fade=True, inset=8)` → `RowPaddles` — for horizontal carousels: 36px
  `#RowPaddle` discs (chevrons) shown only on hover and only toward a side that
  can scroll, paging by one viewport minus one card; a 40px `APP_BG` fade on
  the right edge while more content exists. Never in the Tab chain. Pair with
  `motion.install_smooth_scroll(scroll, Qt.Orientation.Horizontal)`.
- **Rails** (Home shelves, genre chips, season tabs, cast, More like this):
  no scrollbar, paddles + edge fade, horizontal smooth scroll. A rail consumes
  only horizontal wheel input (tilt, touchpad, Shift+wheel); a plain vertical
  wheel over it scrolls the page. Rails and page scrollers are `NoFocus`
  (layout only — their cards are the Tab stops and scroll into view).
- New objectNames: `#RowPaddle`, `#TileMeta` (11px `TEXT_DIM` second line
  inside a home tile, under `#TileNameLand`), `#EmptyState`/`#EmptyIcon`/
  `#EmptyTitle`/`#EmptyHint`/`#EmptyAction` (`#EmptyAction` shares the
  `#LibraryMoreBtn` secondary-button look).
- `theme.GRAD_ACCENT`, `theme.GRAD_HERO` — gradient strings for `qlineargradient`.

## Runtime theming, focus & shared infrastructure

**Accent is switchable.** `theme.STYLESHEET` / `theme.OSD_STYLE` are *built* by
`_build_stylesheet()` / `_build_osd_style()` from the current tokens.
`theme.set_accent(key)` (keys in `theme.ACCENT_PRESETS`: violet, blue, cyan,
magenta, orange — none of them a signal colour) rewrites `ACCENT`, `ACCENT_HI`,
`ACCENT_DEEP`, `ACCENT_FILL`, `ACCENT_LINE`, `ACCENT_HOVER`, `ACCENT_PRESS`,
`ACCENT_WASH` and the `GRAD_ACCENT*` gradients, then rebuilds both sheets.
`main.py` applies the saved `cfg.ui.accent` *before* any widget exists; Settings
re-applies it live (QSS-styled parts recolour at once, pre-rendered icons on the
next launch). Consequences for new code:

- Read tokens as `theme.X` at paint/construct time — never `from .theme import
  ACCENT`, never an accent colour captured in a default argument.
- Never spell an accent-derived `rgba(124,108,255,…)` literal in a sheet; use
  the tokens so `set_accent()` reaches it.
- Put new rules in the area's extension function appended to the sheet:
  `_qss_core()`, `_qss_states()` (pressed / keyboard-focus), `_qss_live()`,
  `_qss_home()`, `_qss_vod()`, `_qss_player()`, `_qss_startup()`.

**New tokens.** `TEXT_SOFT` (between body and secondary), `TEXT_FAINT` raised to
`#737B90` (≥4:1 on `CARD` — tertiary *content*), `TEXT_DISABLED` `#565D70`
(disabled/decorative only, never content). `DANGER` / `DANGER_HI` /
`DANGER_SOFT` / `DANGER_FILL` / `DANGER_LINE` for errors and destructive
actions — **not** `LIVE`, which stays on-air only. `RATING` for rating stars.

**Numbers:** `theme.mono(size)` takes **pixels** (same unit as QSS `font-size`).

**Focus rings are keyboard-only.** Widgets get a `focusVisible` dynamic property
while they hold focus that arrived by Tab/Backtab (not a click); style it as
`#Thing[focusVisible="true"] { … }` in `_qss_states()` rather than `:focus`,
which would also ring every clicked button.

**Qt QSS gotchas seen in this codebase** (all verified):

- A pseudo-state on the *ancestor* of a descendant selector is ignored —
  `#Btn:disabled #Label` matches even when `#Btn` is enabled. Put a dynamic
  property on the child and select on that.
- A rule keyed on a parent's *dynamic property* (`#Row[selected="true"] #Name`)
  doesn't restyle the child on change; set the property on the child too and
  `unpolish`/`polish` it.
- A selector-less `setStyleSheet("background: …")` on a container cascades to
  every descendant and beats the app sheet — always use a selector.
- A `QWidget` *subclass* paints its QSS background only with
  `WA_StyledBackground`; a plain `QWidget` ignores QSS `padding` (use `QFrame`).

**Images & threads.** `workers.run_async(fn, …, pool="image")` runs logo/poster
downloads on a dedicated 6-thread pool so they never queue ahead of API calls;
`workers.clear_image_queue()` drops queued image jobs (page switch, shutdown).
`run_async(…, priority=1)` starts before every queued priority-0 job, and
`workers.promote(job, priority)` moves a still-queued one up: a detail page's
own art (backdrop, poster, episode stills) and the now-playing card ask with
priority 1 (`_ArtLoader(url, cb, priority)` / `_load_card_logo(url, cb,
priority)`), so they never wait behind a grid's worth of posters — even when
the grid already queued that same URL.
Decode + downscale happens off the GUI thread as a `QImage`
(`main_window._fetch_image`); only `QPixmap.fromImage` runs on the GUI thread.
`ui/image_cache.py` keeps the downscaled copies on disk
(`%LOCALAPPDATA%\IPTVPlayer\cache\img`, ~200 MB, 14-day refresh, one
background trim per session) — worker threads only; the GUI thread never
touches the disk.
Generated art is DPR-aware (`icons._hidpi`, `icons.device_pixel_ratio()`) —
allocate `size × dpr` device pixels and `setDevicePixelRatio(dpr)`.

**Status contract (player).** `VideoContainer.show_status(text, busy)`,
`clear_status()` and the idle state ("Pick a channel to start watching") are the
only way to tell the user what the player is doing; `MainWindow._notify(text)`
shows a brief notice (the video toast when the player is visible, otherwise the
window notice). Never let a failure end in a silent black screen.

**Text helpers** in `textfmt.py` are `lru_cache`d — call them freely.
`hue_for()` returns hues in 0–29° or 170–359° (no olive/lime placeholders).

## Placeholders & names (`ui/textfmt.py`)

Providers ship emoji-laden names (✅ ⚙ ★) and frequently-broken logo URLs. So:

- **Never fake a logo.** Small logo slots (Live list rows, Search rows, the
  Guide's channel column, the hero's logo tile) show the channel's **real
  logo** (`icons.logo_tile`) once it is fetched, and the **per-channel gradient
  block + 2–3 letter call-sign** (`icons.placeholder_pixmap`) until then or
  when there is none. Search rows and the Guide share the Live list's bounded
  logo LRU and fetch path (`MainWindow._cached_row_logo` / `_load_row_logo`,
  handed to `HomePage.set_row_logo_source`), and only ever ask for the rows
  on screen. The now-playing card shows the **channel number in a mono tile**
  instead while a live channel has no logo.
- **Generative art for big surfaces (`ui/poster_art.py`).** Posters, episode
  thumbnails, home tiles (`_BackdropTile`), the hero key-art card and the
  featured banner paint `paint_poster_art(p, rect, name)` when no real art
  loaded: one of seven abstract motifs (synthwave sun, ringed planet, sunset
  ridge, neon spike, twin moons, neon grid, aurora) × 13 hue shifts (91
  palettes) plus one seed-derived composition knob per motif, picked
  deterministically from the name, with the title set in ExtraBold on posters.
  The art only *intersects* the caller's clip (clip to your rounded shape
  first) and, painted straight onto a widget, is cached in `QPixmapCache` by
  (name, size, dpr, title). It's abstract
  shapes + type — never an imitation cover. `poster_pixmap(name)` gives the same
  art as a cached pixmap for code that expects cover art. Real art always wins.
- **Clean names for display only.** `textfmt.clean_name(name)` strips emoji/dingbats
  for list items, tiles, and the hero — the **raw** provider string is always kept
  for matching, favorites, and URL building. Favorites use the **star icon**, never a
  `★` in the text.
- **Signal chips:** 4K/UHD → `UhdChip` (gold), HD/FHD → `HdChip` (green), on-air →
  `LiveChip` (red). No other use of those colours.

## Where each objectName lives

- **Title bar (`titlebar.py`, frameless window chrome):** `#TitleBar` (40px,
  spans the whole app above the sidebar), `#TitleAppName`/`#TitleSep`/
  `#TitleProfile`, drawn glyphs via `icons.win_icon(kind)` (min/max/restore/
  close) on `WinMin`/`WinMax`/`WinClose`. The three window buttons are
  **46×40, square, contiguous, flush to the top-right corner** (native
  Windows caption-button footprint; login's close button matches) — a
  deliberate usability override of the design's 34×28 rounded pills, which
  read too small next to every other app's chrome. Drag = `TitleBar.drag_requested` →
  `MainWindow._on_titlebar_drag` (native move); double-click/buttons →
  `_toggle_maximize` (a **manual** full-`availableGeometry` resize, not real
  OS maximize — avoids the WM_NCCALCSIZE taskbar-overlap dance a frameless
  window would otherwise need). Edge/corner resize via invisible `_WindowGrip`
  children calling `QWindow.startSystemResize()` (never raw WM_NCHITTEST/
  ctypes struct reads — those crash native-side with no Python traceback).
- **Sidebar:** `#Sidebar`, `NavButton` (`:hover`/`:checked`; `_NavButton`
  paints its own keyboard focus ring — 1px `ACCENT_LINE`, radius 10 — since
  its reserved left border would make a QSS ring lopsided), `SoonBadge`,
  two-line wordmark `#BrandWord` ("IPTV." + accent dot) / `#BrandSub`
  ("PLAYER", mono, tracked) — matches the design's sidebar() exactly, incl.
  the item list (Home, Live TV, Movies, Series, Favorites, Search + Settings
  below the divider — **no persistent "TV Guide" entry**, since the design
  doesn't have one; Guide is reached only via the Home hero's Guide button
  and highlights "Live TV" active while open, per the design's
  `sidebar('live')` call on the epg() screen). `#SidebarDivider`,
  `SidebarCollapse`, `#SidebarVersion` (footer app-version label — mono,
  `TEXT_FAINT`, 11px).
- **Live TV (`main_window.py`):** the categories/channels/video split is
  installed as `HomePage`'s `PAGE_LIVE` page via `HomePage.set_live_page()` —
  the persistent sidebar stays visible here too (matches the design; there is
  no separate top-level "player page" any more). `HomePage.show_live()` is the
  public entry point hosts call directly (channel picked from search/
  favorites/continue); the sidebar's own Live TV click / carousel "See all"
  links go through the private `_go_live()` instead, which also emits
  `live_tv_requested` so `MainWindow` can focus the video widget — **do not
  make `show_live()` emit that signal too**, or the two handlers recurse into
  each other (this crashed the app once, silently, no Python traceback — it's
  a Qt signal feedback loop, not a catchable exception).
  **Two screens in `#LivePage` (a `QStackedWidget`, `ui/live_browser.py`):**
  1. **Categories** (`#LiveCategories`, `CategoryGrid`, the landing page; Esc
     or "← Categories" returns here): `#LiveCatTitle` "Live TV" +
     `#LiveCatMeta`, `#LiveCatSearch` (filters the tiles; Enter opens the first
     match, or the "Search channels for …" tile when none is left — All
     channels filtered by the text), three pinned tiles (Favorites / Recently
     watched / All channels), then every provider category as a delegate-
     painted tile in `#CategoryTiles` (icon-mode list, cells ≥ 250px stretched
     to fill the row) — **in the provider's order and under the provider's own
     name** (`provider_name`: whitespace tidied, nothing renamed, regrouped or
     sorted). Each tile: icon from `icons.category_kind`, tinted per
     country/code prefix, the name, a mono channel count from the full channel
     index; the playing category gets ACCENT_FILL + an equalizer + "playing".
     It only emits `category_chosen(id)` — MainWindow drives the same headless
     `list_cat` (rows 0 Favorites, 1 Recently watched, 2 All, 3+ categories;
     `_FAV_CAT` / `_RECENT_CAT` are pseudo ids) through
     `currentRow`/`_on_category_changed` as ever. The sidebar's Live TV opens
     the split view while a channel plays, else this page.
  2. **Split view** (`self._live_split`), two equal halves:
     - left `#ChannelBrowser` (`self.left_panel`, `SURFACE_DEEP`, 1px right
       `BORDER`): `#LiveBackBtn` "← Categories", `QPushButton#BrowserTitle`
       (the provider's category name; click = back) over `#BrowserMeta`
       ("24 channels", mono counts), `#Filter` on the right, then the list
       painted by `_ChannelDelegate`: 72px rows, 44px logo tile, name with the
       quality suffix moved into a 4K-gold / HD-green chip, the programme on
       air, a progress bar (wider on wide rows) + next show (`_ROLE_EPG`);
       number + small favorite star on the right, a round star button on
       hover (click toggles favorite, never tunes in), the equalizer on the
       playing row.
     - right `#WatchColumn` (`WatchColumn`): `video_container` on top at 16:9
       (capped so `WatchInfo` keeps ≥ 300px), `#WatchInfo` under it — logo
       tile, `#WatchName`, "Channel N · category", fullscreen + favorite
       `#WatchIconBtn`s, and `#WatchCard`: ON NOW (`LIVE` red label, times,
       progress, time left, description) and UP NEXT (up to 3). Fed by the
       now-playing EPG fetch (`_on_now_playing_epg`, short EPG with
       descriptions); it re-reads the clock every 30 s.
  Fullscreen, PiP and movies are "immersive" (`_sync_live_chrome`): no
  channel pane, no `WatchInfo`, the video fills the page. The app sidebar
  folds to icons while Live TV shows and unfolds on the way out (unless the
  user toggled it there).
  Now-playing text is fetched only for on-screen rows (`_load_visible_epg`,
  keyed by stream id, cached + in-flight-deduped) via the standard
  `run_async` background-worker pattern — `get_short_epg` is read-only
  metadata, safe alongside the account's one live stream connection, but
  never call anything that could open a second stream connection from here.
  There is no status bar any more (`_set_status()` just logs; the old
  decode-color-coded `QStatusBar` readout is gone — `HomePage`'s Settings
  decoder pill is the only decoder indicator left).
- **Dashboard (Spotlight):** `#DashScroll`/`#DashContent`, full-bleed cinematic
  hero `#SpotHero` (painted) with `#SpotSearchPill`/`#SpotProfileChip` (floating
  bar), `#SpotEyebrow`+`#LivePill`, `#SpotLogo`+`#SpotTitle` (42px), `#SpotProgram`/
  `#SpotSub`, `#HeroProgress`, `#SpotWatch` (white primary) + `#SpotGlassBtn`
  (Favorite/Guide). The floating bar's `#SpotSearchPill`/`#SpotProfileChip` are
  `_Clickable` frames holding `#SpotSearchText` (placeholder) and a gradient
  avatar + `#SpotProfileName` + a drawn `caret` glyph. Below: `#SectionTitle`
  carousels whose headers may add a `#SeeAll`>`#SeeAllText`+`chevron` "See all"
  link (`_SectionHeader`); carousels of **landscape tiles**
  `#TileCol`>`#BackdropTile` (+`TileNameLand`/`TileMeta` and `LiveChip`/`HdChip`/
  `UhdChip`) via `#RowScroll`/`#RowInner`; compact `#PlaylistCard`
  (`[active="true"]`, +`#PlaylistName`/`#PlaylistMeta`) + `#AddCardNew` at the
  bottom; `#EmptyTitle`/`#EmptyHint`. (`#StatCard`/`#StatLabel`/`#StatValue`
  rules remain in the sheet for `_build_stats_row`, which still exists but
  isn't called from `_build_dashboard` — dead code, not dead CSS. The old
  Aurora-era `#DashTitle`/`#DashGreeting`/`#ProfileChip`/`#HeroCard`/
  `#HeroEyebrow`/`#HeroTitle`/`#HeroMeta`/`#HeroLogo`/`#ChannelTile`/
  `#TileLogo`/`#TileName` selectors were removed from
  `theme.STYLESHEET` entirely after confirming zero live `setObjectName()`
  references — don't resurrect those names for new work. (`#TileMeta` was
  re-introduced on purpose: the in-tile second line, see Motion & shared
  widgets.)
  `#HeroBillboard`/`#SoonBadge`/`#HeaderIconBtn` look similar but **are**
  live (Spotlight hero / nav badge / back buttons) — verify with a repo grep
  before assuming an unfamiliar objectName is dead.)
- **Search/Settings:** `DashSearch`, `SearchResults`, `#SettingsCard`,
  `SettingsBtn`, `DangerBtn`.
- **Player:** `#Filter`, list `::item:selected`. The old `QFrame#GlassPanel` / `QLabel#PanelHeader` rules were removed with the rest of the dead CSS; use `#SettingsCard` or a new semantic objectName for new panels.
  **Now-playing overlay** `#NowPlayingCard` (+`#NowPlayingLogo`/
  `#NowPlayingName`/`#NowPlayingProgram`/`#NowPlayingTime`/
  `#NowPlayingProgress`, plus a `#LiveChipRed` — see the LIVE-indicator note
  below, this is the *small* chip family, not `#LivePill`). Small floating
  `#VideoGearBtn` top-right of the video (reload channel / toggle HLS) —
  replaces the old separate header strip; shows/hides with the OSD.
  Real logos sit inside the 44px slot with a rounded clip (radius 9 inside
  the 1px border). **VOD:** the slot becomes a 30×44 poster
  (`#NowPlayingLogo[vod="true"]`, radius 8, art cover-cropped) and the card
  shows one quiet second line instead of the programme + time row —
  "Movie · 1993 · 1h 40m" (runtime once mpv knows it) or "S2 · E5 · Title"
  under the series name (`set_vod_details` / `set_runtime`).
  **Say it once:** the OSD leaves out the channel name while the card shows
  it and the WxH readout while the `#VideoBadge` tier shows
  (`OsdBar.set_shown_elsewhere`, judged for the OSD-up state).
  **Overlay repaints run just after a video frame, never inside one:** the
  video is a render-to-texture QOpenGLWidget, and a raster update that lands
  in the same window repaint as a video frame makes Qt repaint the video's
  whole area in raster — every overlay on it — instead of the dirty pixels
  (measured on the GPU: a full-area repaint per LIVE-dot tick, GUI lag p99
  10.6 ms vs 1.6 ms). `VideoContainer._frame_sync`
  (`_FrameSync.call_soon(fn)`) therefore runs a repaint on the next
  `frameSwapped` (emitted after every window composition) unless
  `MpvGlWidget.frame_pending()` says a video frame is already on its way —
  then it waits for the next swap, so the repaint gets a small window repaint
  of its own between frames (fallback after 40 ms with no swaps, e.g. paused
  video). The now-playing LIVE dot and the 1 s stats readouts use it; the
  stats timer runs only while the OSD is up. Anything new that animates over
  the video should do the same.
- **LIVE indicators — three families, don't conflate them** (found by
  diffing exact design rgba values, not just the general look):
  - `#LivePill` (hero eyebrow only) — **pulsing**, translucent red tint
    (`rgba(255,77,109,46)` bg / `rgba(255,77,109,115)` border, text
    `#FF8298` in `#LivePillText`), padding 4×10, radius 7.
  - `#LiveChipRed` (now-playing card only) — **pulsing**, same red tint,
    smaller (padding 2×7, radius 6, text `#LiveChipRedText`).
  - `#LiveChipRedFlat` (search rows) — same small red tint, but a single
    static `QLabel("● LIVE")` — the design doesn't pulse this one.
  - `#LiveChip` (carousel tiles only) — **neutral dark** (`rgba(10,12,20,184)`,
    white text), *not* red-tinted at all — it sits over arbitrary-hue
    backdrop art and a red tint would clash; also static, single QLabel.
  Pulsing is `theme.LiveDot` (self-painted alpha, 1.6s cosine ease 1→.35→1,
  ~20 fps, timer only while visible — never an opacity effect) — a real small
  widget, not text, because you can't animate part of a QLabel's string. Only wire it
  into a chip where the *design itself* marks that exact element
  `animation:'livepulse'` (hero + now-playing) — carousel tiles and search
  rows use the identical-looking dot character in the design too, but
  without the animation property, so they must stay static.
- **OSD (scoped, `OSD_STYLE`):** `#OsdBar` (radius 20 glass), `#DelayLabel`,
  `#OsdPrimary` (play/pause — solid white disc, dark glyph), borderless icon
  buttons with a soft hover, pill `#OsdLowLat`, slider sub-page. Top-right over
  the video, left of the gear: `VideoBadges` (`#VideoBadge[tone="uhd"|"hd"]` —
  resolution tier from the decoded size, plus HDR / FPS from
  `PlayerController.video_format()`) and `#VideoClock`.
- **Icons (`ui/svg_icons.py`).** One SVG line-icon family (24 grid, 2px round
  strokes; filled play/pause/skip/volume). `icons.nav_icon(kind)` and
  `icons.osd_icon(kind)` render from it first and fall back to the old painted
  glyphs only for kinds it lacks — add new icons there — **never emoji**.
- **Primary buttons** (`#SpotWatch` "Watch live", `#WatchBtn` "Play",
  `#HeroResume`) are the violet `GRAD_ACCENT` with white text/glyph.
- **Menus.** Every `QMenu` is a rounded glass card: `_TabFocusStyle.polish`
  makes it frameless + translucent and `_MenuCardPainter` paints the card
  (Qt drops a stylesheet background on translucent popups on Windows). Items
  carry an 18px icon; checked rows get `ACCENT_WASH` + a generated check mark.
  Menus that act on something start with `menus.add_header(menu, title, sub,
  tile)` (mono number tile + name). Category glyphs come from
  `icons.category_kind(name)`.
- **Dialogs.** Never a stock `QMessageBox` — use `ui/dialogs.py`: `message()`,
  `confirm(danger=…)`, `choose()` for multi-button prompts, `HotkeysDialog`
  (keycaps), `AccountDialog`. Only the crash / fatal-startup boxes in
  `main.py` stay stock, so they still work if the UI layer is what broke. The gradient-block
  placeholder lives in `icons.placeholder_pixmap` / `icons.paint_hue_block`
  (shared by tiles, hero, now-playing, future posters). `theme.OSD_TEXT`
  (`#E6EAF4`) is the named token for that same near-white OSD tone when a
  glyph needs to match it *outside* `OSD_STYLE`'s scope — e.g.
  `#VideoGearBtn`'s floating settings icon over the video — so widget files
  never repeat the literal. Skip-back/skip-forward (38×38, radius 11, same
  family as pip/fullscreen) flank play/pause in a tight 4px-spaced `play_row`
  — Live TV has no seekable timeline, so they're previous/next-**channel**
  shortcuts (mirroring the Up/Down zap hotkeys), not seek buttons. `OsdBar`
  emits `skip_back_requested`/`skip_forward_requested`, re-exposed by
  `VideoContainer` under the same names — **the owning window must connect
  these to its zap method** (e.g.
  `video_container.skip_back_requested.connect(lambda: self._zap(-1))`) the
  same way it already connects `fullscreen_requested`/`pip_requested`, or the
  buttons render but do nothing when clicked.
  **VOD mode** (`Stream.kind != "live"` — movies/episodes):
  `OsdBar.set_live_mode(False)` hides the live-only controls (Low-Latency
  pill — its profile reload would restart the file from zero — the delay
  readout and the channel-zap skip pair, replaced by ±10 s seek buttons) and
  swaps the top `BufferBar` strip for the seek row (`#OsdTimeLabel` position
  — `#SeekSlider` — duration). The card hides the pulsing LIVE chip for VOD. MainWindow's `_vod_mode` also hides the live
  `#ChannelBrowser` column (the movie isn't one of its channels); playing a
  live channel or clicking sidebar "Live TV" restores it — and the
  fullscreen/PiP exit paths must keep respecting `_vod_mode` when re-showing
  `left_panel`. `_play_media` always wraps the Movie/Episode in a `Stream`
  shim (`kind="vod"/"series"`, display name via `_vod_display_title`) —
  Episode has no `.name`, and passing it raw crashes `controller.load`.
  QSS gotcha baked into `OSD_STYLE`: once `QSlider::groove` is styled,
  `::add-page` MUST be styled too (transparent) or Qt paints an opaque black
  bar to the right of the handle; the slider widget itself also needs
  `background: transparent`.
- **Overlays:** `#ZapBanner`, `#ReconnectPanel`/`#ReconnectText`/`ReconnectRetry`,
  `#Toast`.
- **TV Guide (`epg_guide.py`, custom-painted from tokens):** page header
  `#EpgTitle`/`#EpgSubtitle` (date + channel count), a `#EpgFilterChip`
  (funnel `nav_icon` + `#EpgFilterChipText`, static "All channels" — visual
  only, matches the design's position/style), and a nav trio: two
  `#EpgNavBtn` (`chevron_left`/`chevron`) flanking the `#EpgNowBtn` pill.
  The provider's EPG has no date-scoped query, so the carets page the
  ~3.5 h window by an hour and "Now" jumps back to the on-air slot — they
  never pretend to switch days. Grid: `#EpgScroll`, `#EpgRuler`,
  `#EpgChannelCol`, `#EpgGrid`, `#EpgCorner` (panes paint the ruler, channel
  cells, programme blocks, on-air highlight + red now-line directly). The
  now-line runs **behind** the programme cards: card fills are pre-blended
  onto the row background (`epg_guide._over`, opaque), so the line shows in
  the gutters and never strikes through an on-air title; the elapsed part of
  the on-air card is the in-card "now" cue and the ruler dot caps the line.
  Page margins are `PAGE_GUTTER`/`PAGE_TOP`; the panes are `NoFocus` and the
  grid glides on the wheel (a wheel over the channel column is handed to it).
- **Movies / Series (`vod_page.py`):** `PosterTile` (objectName `PosterTile`)
  is ONE self-painting widget: art + hover/focus chrome + name + year·genre
  caption (gold/green/rating chips painted). The caption keeps the
  `#PosterName` / `#PosterMeta` look — the tile reads both fonts (and line
  heights) from two polished probe labels, so those two rules must stay in
  the sheet. **Tile states:** hover = 2px `ACCENT` ring + `ACCENT` wash +
  play disc + name in `ACCENT_HI`; keyboard focus (`theme.focus_visible`) =
  the same with a 2px `ACCENT_HI` ring; pressed = `APP_BG` wash;
  Enter/Space activates. **Hover glow:** one shared, mouse-transparent
  anchor per tile host (objectName `PosterHoverGlow`) carrying
  `theme.add_shadow(blur=30, y=0, alpha=95, radius=12, color=ACCENT)`, moved
  under the hot tile — never a per-tile effect. **Episode rows:** Tab focus,
  Enter/Space plays; focus = 1px `ACCENT_HI` ring painted over the QSS card;
  pressed = `ACCENT` wash (alpha 26) + ring. **Library page:** the vertical
  scrollbar is always on (it paints nothing while there is nothing to
  scroll), so the header and chips never shift by its width; the search box
  is a fixed 220px. **Stripe texture:** `_diagonal_stripe` fills from one
  cached seamless tile (~29.7° rather than exactly 30°, so the tile repeats).
  `#FeaturedBanner` (+`#FeaturedEyebrow`/
  `#FeaturedTitle`/`#FeaturedMeta` — these three force
  `AlignLeft|AlignAbsolute` + `LayoutDirection.LeftToRight`; **without
  `AlignAbsolute` an Arabic/RTL title re-flows to hug the far right of the
  whole banner** instead of staying in the left content column — this app's
  chrome is LTR-only even though provider titles often aren't. Same fix on
  the Spotlight hero's `#SpotTitle`/`#SpotProgram`/`#SpotSub`), a
  `#SectionTitle` + `#LibraryCount` header, a
  horizontally-scrolling `#ChipScroll` of `GenreChip`s (fixed to natural width so
  long provider labels never crush), detail `#DetailPoster`/
  `#DetailTitle`/`#DetailMeta`/`#DetailSynopsis`/`#CastName`, series
  `#EpisodeRow`/`#EpisodeTitle`/`#EpisodePlot`/`SeasonTab`. The library header
  carries a `QLineEdit#LibrarySearch` (leading magnifier, debounced 250ms)
  that filters the **whole loaded list** by `clean_name()` match — it's also
  the only way to reach titles past the MAX_CARDS grid cap; the count label
  flips to "N of M titles" while filtering. Detail pages have download
  affordances: MovieDetail's fifth `#DetailIconBtn` (download glyph) and a
  flat 32px `#EpisodeDownloadBtn` on every `#EpisodeRow`; both emit
  `download_requested` up through `MoviesPage`/`SeriesPage` to
  `MainWindow._download_media` (save-file dialog → `download.py`'s
  `DownloadDialog`, a modeless `#SettingsCard`-styled progress card whose
  QThread streams to `path + ".part"` and renames on success; MainWindow
  warns first when something is playing — the account is max_connections=1
  and a download occupies the slot like a stream). `Episode.series_name` is
  stamped by `SeriesDetail.set_series` via `dataclasses.replace()` (models
  are frozen dataclasses — never setattr them). `SeriesDetail` now
  also shows a synopsis (`#DetailSynopsis`, sourced from `plot`/`description`)
  — the design's `seriesDetail()` has one, the app previously didn't build
  the label at all. **Every** wide provider-text label in this file
  (`DetailTitle`/`DetailMeta`/`DetailSynopsis` on both detail views,
  `EpisodeTitle`/`EpisodePlot`) goes through the module's `_force_ltr()`
  helper — apply it to any *new* label that shows a name/title/plot inside a
  stretch=1 container; narrow fixed-width cards (poster names, etc.) are
  lower-risk and don't need it. `DetailSynopsis`/`FeaturedTitle` additionally
  cap `setMaximumWidth(560–620)` (matches the design's `maxWidth`) — the
  Library/detail headings now use their own sizes instead of the
  carousel-tuned `#SectionTitle`: `#LibraryTitle` (20px/800, "Movies"/"Series"
  page header) and `#DetailSectionTitle` (18px/700 — same as the Home shelf
  `#SectionTitle`, "Cast"/"More like this").
  Banner + both detail pages' meta rows compose from per-segment
  `#MetaStar`/`#MetaDot`/`#MetaMono[tone="dim"|"bright"]` labels instead of one
  concatenated string, so mixed mono-number/plain-text runs get correct
  per-segment fonts/colours. `#FeaturedBanner`'s Play button is `#WatchBtn`;
  its Details button is the separate `#FeaturedDetailsBtn` (own bg/border/
  radius — do not reuse `#HeroSecondary`, which is Trailer/My List only).
  `AlignAbsolute` fix alone stops the right-hugging but an uncapped label
  still won't *wrap*, it just overflows past the visible width on one line.
- **Search (`home_page.py`):** `DashSearch`, filter `GenreChip`s, `#SearchGroup`
  headers, `#SearchRow` (`[first="true"]` highlight) +`#SearchRowLogo`/
  `#SearchRowName`/`#SearchRowMeta` (also `AlignLeft|AlignAbsolute`+LTR — same
  RTL-hugging risk as vod_page.py's labels). Home carousel `#TileNameLand`
  (`_BackdropTile`) has the same fix defensively, even though its 232px fixed
  card width makes the failure mode milder.
- **Settings:** `_ToggleSwitch` is 48×30 (a 2px ring margin around the
  44×26 track): Tab focus, Space/Enter toggles, `ACCENT_HI` track on hover
  when on / `TOGGLE_OFF` mixed 25% toward `TEXT_DIM` when off, and a 2px
  `ACCENT_LINE` ring (radius 15) while `theme.focus_visible`.
  `#AccountCard` (+`#AccountName`/`#AccountMeta`), `#DecoderPill`
  (`[hw]`), `AccentSwatch` (`[tone=…]`) — checked swatch gets a white QSS ring
  **plus** `theme.add_glow(swatch, theme.ACCENT)` toggled on/off per-swatch in
  code (swapped, never stacked) for the design's soft violet halo — `DensitySeg`,
  `#SettingsCard`, `SettingsBtn`/`DangerBtn`.
- **Login (`login.py`, `ProfileDialog`):** frameless with its own inline
  `#TitleBar` strip (reuses the objectName/styling, but close-only — no
  min/max, since a fixed-size modal card has no use for either; the design's
  `titlebar()` helper is just reused uniformly across every screen in the
  mockup, it isn't a deliberate "dialogs are resizable" statement) + a
  `#Root` content widget holding the centered `#LoginCard`, `#LoginTitle`,
  `#LoginSub`, `#LoginStatus`, `#LoginFooter`; fields carry leading `nav_icon`
  glyphs (tag/globe/user/lock); the primary button carries a drawn `shield`
  glyph (escape literal `&` as `&&`). Drag = the same native-move trick as
  `MainWindow`/`TitleBar` (own small copy, not shared — matches the existing
  convention of `video_container.py` and `main_window.py` each keeping their
  own copy of this platform-specific snippet rather than sharing it).
- **Page headings:** Search/Settings use `_page_header()` → `#PageTitle` (24px/800)
  + optional `#PageSubtitle`. New `icons.nav_icon` glyphs this pass: `chevron`
  (See-all), `caret` (down), `shield` (login).
- **Icon shapes:** `nav_icon("movie")` is a clapperboard (angled striped bar +
  body, matches Phosphor `FilmSlate`); `nav_icon("series")` is a monitor with
  a play triangle (Phosphor `MonitorPlay`) — redrawn to match the design's
  `sidebar()` icon set exactly (it previously used a generic filmstrip /
  stacked-cards look). `icons.win_icon(kind)` (min/max/restore/close) is new,
  used only by the title bar. `nav_icon("chevron_left")` (mirror of the
  existing right-pointing `chevron`) and `nav_icon("funnel")` are new, used
  only by the TV Guide's day-nav/filter chip.

## Adding a new screen

1. Build the widget; give every styled part a **semantic objectName**.
2. Add its rules to `theme.STYLESHEET` using **tokens only**.
3. Numbers → `theme.mono()`. Shadows → `theme.add_shadow()`. Margins →
   `theme.PAGE_GUTTER`/`PAGE_TOP` (single column: cap at `PAGE_MEASURE`).
   Scroll areas → `motion.install_smooth_scroll`. Empty/error states →
   `widgets.EmptyState`. Anything animating over the video → the player's
   `_FrameSync`.
4. Run the app (or render it offscreen with `QWidget.grab().save(...)`) and confirm
   it matches this system before moving on.
