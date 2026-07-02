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
   `theme.add_shadow(widget, blur, y, alpha)` for soft shadows. Gradients use
   `qlineargradient(...)`; `rgba()` alpha is **0–255**, not 0–1.

## Tokens (`theme.py`)

| Group   | Token | Value | Use |
|---------|-------|-------|-----|
| Surface | `APP_BG` | `#0A0C14` | window / page background |
|         | `SURFACE` | `#11131D` | sidebar, browser columns, inputs |
|         | `CARD` | `#161A26` | cards, tiles, menus |
|         | `RAISED` | `#1D2230` | hover / raised |
| Accent  | `ACCENT` | `#7C6CFF` | primary violet |
|         | `ACCENT_HI` | `#9A8CFF` | bright (hover / icons) |
|         | `ACCENT_DEEP` | `#5B4BE0` | deep (gradient end) |
|         | `ACCENT_FILL` | `rgba(124,108,255,36)` | selected/checked tint (~14%) |
|         | `ACCENT_LINE` | `rgba(124,108,255,102)` | accent border (~40%) |
| Text    | `TEXT_HI` `#F3F4FA` · `TEXT` `#C5CAD8` · `TEXT_DIM` `#868DA0` · `TEXT_FAINT` `#565D70` | | heading → disabled ramp |
| Signal  | `LIVE` `#FF4D6D` · `OK` `#36D399` · `GOLD` `#E5B567` | | see rule 3 |
| Lines   | `BORDER` `rgba(255,255,255,20)` · `HAIRLINE` `rgba(255,255,255,14)` | | borders / dividers |
| Gradient| `GRAD_ACCENT` (violet, L→R) · `GRAD_HERO` (deep violet, diagonal) | | buttons / hero |

**Radii:** controls 10 · cards/tiles 12–14 · hero/panels 16–20 · pills 999.
**Spacing:** 8-based — 8 / 12 / 16 / 20 / 24 / 34.

## Active / selected convention

- Nav items & list rows: **`ACCENT_FILL` background + 3px `ACCENT` left-rail.**
- Cards / tiles / inputs: **1px `ACCENT_LINE` (or `ACCENT`) border.**
- Primary button: **`GRAD_ACCENT` fill, white text** (`HeroResume`, default buttons).

## Helpers

- `theme.apply_theme(app)` — loads fonts, sets base font, applies `STYLESHEET`.
- `theme.mono(size=12, weight=Medium)` → QFont for numerics.
- `theme.add_shadow(widget, blur=40, y=14, alpha=150)` → soft drop-shadow.
- `theme.OSD_STYLE` — scoped stylesheet for the video OSD bar only.
- `theme.GRAD_ACCENT`, `theme.GRAD_HERO` — gradient strings for `qlineargradient`.

## Placeholders & names (`ui/textfmt.py`)

Providers ship emoji-laden names (✅ ⚙ ★) and frequently-broken logo URLs. So:

- **Never fake a logo.** When a real logo doesn't load, paint a **vivid
  per-channel gradient block + 2–3 letter call-sign** — `QColor.fromHsl(hue,…)`
  with `hue = textfmt.hue_for(name)` (deterministic) and `textfmt.initials(name)`.
  Used by `_BackdropTile` and the hero (`_placeholder_pixmap`). Real logos override
  the block when they arrive.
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
  close) on `WinMin`/`WinMax`/`WinClose`. Drag = `TitleBar.drag_requested` →
  `MainWindow._on_titlebar_drag` (native move); double-click/buttons →
  `_toggle_maximize` (a **manual** full-`availableGeometry` resize, not real
  OS maximize — avoids the WM_NCCALCSIZE taskbar-overlap dance a frameless
  window would otherwise need). Edge/corner resize via invisible `_WindowGrip`
  children calling `QWindow.startSystemResize()` (never raw WM_NCHITTEST/
  ctypes struct reads — those crash native-side with no Python traceback).
- **Sidebar:** `#Sidebar`, `NavButton` (`:hover`/`:checked`), `SoonBadge`,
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
- **Dashboard (Spotlight):** `#DashScroll`/`#DashContent`, full-bleed cinematic
  hero `#SpotHero` (painted) with `#SpotSearchPill`/`#SpotProfileChip` (floating
  bar), `#SpotEyebrow`+`#LivePill`, `#SpotLogo`+`#SpotTitle` (42px), `#SpotProgram`/
  `#SpotSub`, `#HeroProgress`, `#SpotWatch` (white primary) + `#SpotGlassBtn`
  (Favorite/Guide). The floating bar's `#SpotSearchPill`/`#SpotProfileChip` are
  `_Clickable` frames holding `#SpotSearchText` (placeholder) and a gradient
  avatar + `#SpotProfileName` + a drawn `caret` glyph. Below: `#SectionTitle`
  carousels whose headers may add a `#SeeAll`>`#SeeAllText`+`chevron` "See all"
  link (`_SectionHeader`); carousels of **landscape tiles**
  `#TileCol`>`#BackdropTile` (+`TileNameLand`/`TileCaption` and `LiveChip`/`HdChip`/
  `UhdChip`) via `#RowScroll`/`#RowInner`; compact `#PlaylistCard`
  (`[active="true"]`, +`#PlaylistName`/`#PlaylistMeta`) + `#AddCardNew` at the
  bottom; `#EmptyTitle`/`#EmptyHint`. (Aurora `#DashGreeting`/`#StatCard`/
  `#HeroBillboard` rules remain in the sheet but the layout no longer uses them.)
- **Search/Settings:** `DashSearch`, `SearchResults`, `#SettingsCard`,
  `SettingsBtn`, `DangerBtn`.
- **Player:** `#GlassPanel`, `#PanelHeader`, `#Filter`, list `::item:selected`,
  **now-playing overlay** `#NowPlayingCard` (+`#NowPlayingLogo`/
  `#NowPlayingName`/`#NowPlayingProgram`/`#NowPlayingTime`/
  `#NowPlayingProgress`, plus a `#LiveChipRed` — see the LIVE-indicator note
  below, this is the *small* chip family, not `#LivePill`). Small floating
  `#VideoGearBtn` top-right of the video (reload channel / toggle HLS) —
  replaces the old separate header strip; shows/hides with the OSD.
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
  Pulsing is `theme.LiveDot` (`QGraphicsOpacityEffect` + a looping
  `QPropertyAnimation`, 1.6s, opacity 1→.35→1) — a real small widget, not
  text, because you can't animate part of a QLabel's string. Only wire it
  into a chip where the *design itself* marks that exact element
  `animation:'livepulse'` (hero + now-playing) — carousel tiles and search
  rows use the identical-looking dot character in the design too, but
  without the animation property, so they must stay static.
- **OSD (scoped, `OSD_STYLE`):** `#OsdBar`, `#DelayLabel`, `#OsdPrimary` (play/pause
  — violet gradient via `[playing="true"]`), slider sub-page. Buttons use drawn
  glyphs via `icons.osd_icon(kind)` (play/pause/volume/mute/pip/fullscreen) —
  **never emoji**. Sidebar/UI glyphs via `icons.nav_icon(kind)` (incl. `guide`,
  `clock`). The gradient-block placeholder lives in `icons.placeholder_pixmap` /
  `icons.paint_hue_block` (shared by tiles, hero, now-playing, future posters).
  `theme.OSD_TEXT` (`#E6EAF4`) is the named token for that same near-white OSD
  tone when a glyph needs to match it *outside* `OSD_STYLE`'s scope — e.g.
  `#VideoGearBtn`'s floating settings icon over the video — so widget files
  never repeat the literal.
- **Overlays:** `#ZapBanner`, `#ReconnectPanel`/`#ReconnectText`/`ReconnectRetry`,
  `#Toast`.
- **TV Guide (`epg_guide.py`, custom-painted from tokens):** page header
  `#EpgTitle`/`#EpgSubtitle` (date + channel count), a `#EpgFilterChip`
  (funnel `nav_icon` + `#EpgFilterChipText`, static "All channels" — visual
  only, matches the design's position/style), and a day-nav trio: two
  `#EpgNavBtn` (`chevron_left`/`chevron`) flanking the live `#EpgNowPill`.
  **The day-nav carets are intentionally non-functional** (no click handler)
  — this provider's EPG endpoint has no date-scoped query, so wiring them to
  actually page the grid would show today's programmes mislabeled as another
  day, which is worse than the gap they're closing. Grid: `#EpgScroll`,
  `#EpgRuler`, `#EpgChannelCol`, `#EpgGrid`, `#EpgCorner` (panes paint the
  ruler, channel cells, programme blocks, on-air highlight + red now-line
  directly).
- **Movies / Series (`vod_page.py`):** `#PosterCard` (+`#PosterName`/`#PosterMeta`,
  gold/green/rating chips painted), `#FeaturedBanner` (+`#FeaturedEyebrow`/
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
  `#EpisodeRow`/`#EpisodeTitle`/`#EpisodePlot`/`SeasonTab`. `SeriesDetail` now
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
  page header) and `#DetailSectionTitle` (15px/700, "Cast"/"More like this").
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
- **Settings:** `#AccountCard` (+`#AccountName`/`#AccountMeta`), `#DecoderPill`
  (`[hw]`), `AccentSwatch` (`[tone=…]`), `DensitySeg`, `#SettingsCard`,
  `SettingsBtn`/`DangerBtn`.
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
3. Numbers → `theme.mono()`. Shadows → `theme.add_shadow()`.
4. Run the app (or render it offscreen with `QWidget.grab().save(...)`) and confirm
   it matches this system before moving on.
