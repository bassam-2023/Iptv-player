# Visual audit — component states & micro-details (S1–S16)
(Probe scripts and PNGs referenced below lived in a local scratch folder and are not in the repo.)

## S1 WatchBtn/SpotWatch pressed = white text on light grey (1.64:1)
- files: iptv_player/ui/theme.py@1529 (overrides @838 and @884)
- problem: `_qss_states()` sets `QPushButton#WatchBtn:pressed, QPushButton#SpotWatch:pressed { background: TEXT }` (#C5CAD8) while the label/icon stay WHITE. Appended last, it beats the GRAD_ACCENT_PRESS rules at 838/884.
- evidence: measure.py contrast(WHITE, TEXT)=1.64:1; png/hero_buttons.png + png/banner_buttons.png "pressed" cell: button flashes pale grey, label nearly vanishes.
- fix: delete theme.py:1529 (or set `background: {GRAD_ACCENT_PRESS}`), matching HeroResume/ReconnectRetry at 1525-1527.
- impact: high (every click on the home hero "Browse Live TV"/"Watch" and the Movies/Series banner "Play" flashes a washed-out grey button) / risk low

## S2 Focus ring on WatchBtn/SpotWatch shifts layout by 2px
- files: theme.py@1553 vs @832-835 / @878-882
- problem: idle border is 1px, focusVisible border is `2px solid WHITE` -> box grows 2px each way.
- evidence: states.log: WatchBtn geom idle=(36,160,138,42) focus=(36,158,140,44); SpotWatch sizeHint 198x48 -> 200x50. Neighbour "Details" button and text row jiggle when tabbing.
- fix: keep width: `QPushButton#WatchBtn[focusVisible="true"], QPushButton#SpotWatch[focusVisible="true"] { border: 1px solid {WHITE}; }` (or make the idle border 2px rgba(255,255,255,46) and reduce padding by 1px).
- impact: medium / risk low

## S3 Generative poster art bleeds past rounded corners (3 of 7 motifs)
- files: iptv_player/ui/poster_art.py@77 (_grid) and @172 (_spike)
- problem: `p.setClipRect(rect)` uses the default ReplaceClip, discarding the caller's rounded clip path (BackdropTile home_page.py@719-721, PosterCard, etc.) and paint_poster_art's own IntersectClip @257. Grid rungs / spike hatching are drawn square into the 14px (tile) / 12px (poster) corners.
- evidence: measure.py: pixels outside the rounded rect, 232x130 r=14: _synth_sun 12, _spike 13, _neon_grid 12, others 0; with IntersectClip in _grid -> 0. png/tile_card.png: the grid line under the name visibly runs straight out through both bottom corners.
- fix: `p.setClipRect(..., Qt.ClipOperation.IntersectClip)` at poster_art.py:77 and :172.
- impact: medium (~3/7 of logo-less tiles and cover-less posters show a hard square line at the corners) / risk low

## S4 Disabled icons render BRIGHTER than enabled ones (inverted disabled state)
- files: iptv_player/ui/icons.py@166-168 (nav_icon), @497-500 (osd_icon); home_page.py@933-942 (_NavButton icon); epg_guide.py@697/761 (EpgNavBtn); main_window.py@2841-2843 (channel context-menu "Playing now"); vod_page.py@2713 (series HeroResume)
- problem: icons are QIcon(single pixmap) with only Normal mode. For Disabled, Qt's style generates a pixmap from the palette, which on this dark palette LIGHTENS the glyph. Labels dim to TEXT_DISABLED/TEXT_FAINT via QSS, icons go the other way.
- evidence (states2.py): EpgNavBtn chevron brightest px disabled #b6b6b6 vs enabled #868da0 (png2/epg_nav_disabled_vs_enabled.png: the disabled "Earlier" arrow is whiter than the enabled "Later" arrow); channel context menu disabled "Playing now": icon #b6b6b6 vs its label #565d70 (png2/menu_disabled_action.png); NavButton icon idle #999 -> disabled #ccc; series detail HeroResume disabled: label TEXT_FAINT but play glyph stays pure white (png/heroresume_disabled.png).
- fix: build icons with an explicit disabled pixmap. In icons.nav_icon / osd_icon: `ic = QIcon(_nav_icon(...)); ic.addPixmap(svg_icons.render(kind, theme.TEXT_DISABLED, size, dpr), QIcon.Mode.Disabled)` (cache it alongside the normal one); in _NavButton add Disabled/Off and Disabled/On pixmaps in TEXT_DISABLED. Optionally an app-wide fallback: override `_TabFocusStyle.generatedIconPixmap(mode==Disabled)` to return the pixmap at 35% opacity (QPainter.setOpacity(0.35)) so every QIcon dims consistently.
- impact: medium (TV-guide "Earlier" at the left edge, the right-click menu on the playing channel, series with no episodes all look clickable when they are not) / risk low

## S5 Keyboard focus is invisible or indistinguishable from hover on several controls
- files: theme.py@1533-1555 (_qss_states focus rules), @1306-1311 (LibrarySortBtn), @1421-1427 (dialog DangerPill), @1549-1551 (gradient primaries), home_page.py@969-975 (_NavButton.paintEvent)
- problem: (a) the generic `QPushButton[focusVisible="true"] { border-color: ACCENT_LINE }` (type+attr) loses to every `QPushButton#Id { border: ... }` rule (id specificity), so any objectName button not listed in _qss_states gets NO ring; (b) gradient primaries use GRAD_ACCENT_HOVER for focus = identical to hover; (c) NavButton focus = WHITE_HOVER = identical to hover; checked NavButton has no hover state at all.
- evidence (states2.py pixel-equality matrix of idle/hover/pressed/focus/disabled grabs): LibrarySortBtn idle==focus; dialog DangerPill idle==focus AND hover==pressed; dialog primary (HeroResume) hover==focus; NavButton(unchecked) hover==focus; NavButton(checked) idle==hover, pressed==focus. png/dialog_danger.png "danger focusVisible"/"pressed" cells are identical to idle; png/nav_button.png hover vs focusVisible identical.
- fix: one rule family that is NOT colour-of-hover: for bordered buttons `border-color: {ACCENT}` (already used for HeaderIconBtn etc.) — add #LibrarySortBtn, #LibraryEmptyBtn, #LibraryMoreBtn, #DownloadBtn, #DownloadAltBtn, #EpgPopupWatch, #DialogClose to the @1535-1542 list; for gradient/solid primaries (HeroResume, ReconnectRetry, NetBannerRetry, EpgPopupWatch, dialog DangerPill) give the idle rule `border: 1px solid transparent` and focus `border-color: {WHITE}` (white ring on violet/red reads clearly and doesn't shift size); add `#DialogCard QPushButton#DangerPill[variant="dialog"]:pressed { background: {_rgba(DANGER,150)}; }`; NavButton: in _NavButton.paintEvent draw `QPen(ACCENT_LINE,1)` rounded rect (radius 10, rect.adjusted(.5,.5,-.5,-.5)) when `theme.focus_visible(self)`, and add `QPushButton#NavButton:checked:hover { background: {ACCENT_HOVER}; }` (and move the checked:pressed rule to ACCENT_PRESS) so the active row still answers the pointer.
- impact: medium (keyboard/remote-style users cannot see where focus is in the sidebar, dialogs and the library header; destructive "Remove" gives no press feedback) / risk low

## S6 Live TV category header hard-clips long names mid-word (no ellipsis)
- files: iptv_player/ui/main_window.py@797-818 (QPushButton#BrowserCatBtn), @2027 and @2886 (setText)
- problem: QPushButton never elides; with a provider name wider than the 316px column the text is cut at the button edge.
- evidence (states2.py): setText("|AR| BEIN SPORTS 4K UHD PREMIUM MAX CHANNELS • HEVC"): button width 251 vs sizeHint 471 -> png2/cat_btn_long.png renders "|AR| BEIN SPORTS 4K UHD PREM" sliced through the M, at 17px bold the most prominent text in the column.
- fix: keep the full name in a `_cat_full` attribute + tooltip and set the visible text elided to the live width: `cb.setText(QFontMetrics(cb.font()).elidedText(full, Qt.ElideRight, cb.width() - 8))` in a small helper called from both setText sites and from the button's resizeEvent (subclass or eventFilter). Also `setMinimumWidth(0)`/sizePolicy Ignored so the long sizeHint can't push the count/caret.
- impact: medium (Arabic/Xtream panels routinely have 40-60 char category names) / risk low

## S7 Glass secondary buttons go DARKER on hover (Details / Download / Trailer)
- files: theme.py@847-849 (HeroSecondary:hover), @855 (FeaturedDetailsBtn:hover) vs @890-892 (SpotGlassBtn:hover)
- problem: idle is translucent white glass over artwork; hover swaps to opaque RAISED (#1D2230), so the button sinks into a navy slab instead of lifting. Same family on the home hero (SpotGlassBtn) correctly brightens.
- evidence (glass.py, window-context pixel at the button's inner edge): FeaturedDetailsBtn idle #312c31 -> hover #1d2230 (40% darker); HeroSecondary idle #263437 -> hover #1d2230 (49% darker); SpotGlassBtn idle #2a2d38 -> hover #3a3d47 (77% lighter). png/banner_buttons.png + png/detail_buttons.png "hover" cells.
- fix: `QPushButton#HeroSecondary:hover, QPushButton#FeaturedDetailsBtn:hover { background: rgba(255,255,255,48); border-color: {ACCENT_LINE}; }` (= SpotGlassBtn). Optionally add a `GLASS`/`GLASS_HOVER` token pair (rgba 31/48) and use it for all three.
- impact: medium (the Details/Download buttons sit on every Movies/Series banner and detail hero; hover reads as "disabled/pressed") / risk low

## S8 Fixed-size icon buttons are squeezed into tall narrow capsules
- files: theme.py@564-568 (EpisodeDownloadBtn `min-width: 0`), @1419 (DialogClose `min-width: 0`); vod_page.py@2348 (setFixedSize(34,34)); dialogs.py@91 (setFixedSize(32,32))
- problem: QSS min-width beats setFixedSize (as theme.py@440-442 itself documents for WinMin/Max/Close and the OSD buttons). `min-width: 0` lets the layout shrink these to the icon's sizeHint, so the hover/press pill is a vertical lozenge.
- evidence (states4.py): EpisodeDownloadBtn actual 20x34 (intent 34x34), DialogClose actual 16x32 (intent 32x32); png4/dl_btn_hover.png shows the narrow capsule; also a 20px-wide hit target.
- fix: pin both axes in QSS like the OSD rule: `QPushButton#EpisodeDownloadBtn { min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; }` and `QPushButton#DialogClose { min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; }` (padding 0, border none -> content box = outer box).
- impact: low-medium (looks unfinished on every episode row hover and every dialog's close X) / risk low

## S9 Library header + chip rail jump 9px sideways when the scrollbar comes and goes
- files: vod_page.py@1311-1316 (MediaLibrary._scroll, vertical policy AsNeeded), @1202-1203 (search min 160 / max 260 -> width floats)
- problem: the page-level vertical scrollbar only exists when content overflows. "No results", "Couldn't load", short categories remove it, the viewport widens 9px and the right-aligned search + sort button + chip rail all shift; the search width also floats 175<->201px with the count label's text length.
- evidence (states5.py): grid: viewport 1359, sort right edge x=1323, search x=965/w=201; search "no results": viewport 1368, sort x=1332, search x=974; error panel: viewport 1368, sort x=1332, search x=1000/w=175. png/movies_loading.png vs png/movies_error.png.
- fix: `self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)` (the slim QSS bar has a transparent track, so an idle gutter is invisible) — or reserve the gutter with `setViewportMargins(0,0,9,0)` + overlay bar; and `self._search.setFixedWidth(220)` so the box doesn't breathe with the count text. Same for the home DashScroll pages if they toggle overflow.
- impact: low-medium (visible jitter every time a library search narrows to one screen) / risk low

## S10 Tab focus lands on invisible stops, skips whole grids, and runs out of visual order
- files: home_page.py@2767-2781 (_h_scroller/_HScroll RowScroll), vod_page.py@1166-1173 (ChipScroll), @1311-1316 (DashScroll), epg_guide.py (EpgScroll), home_page.py DashScroll; vod_page.py@828-918 (PosterTile: no focus policy), @2284-2374 (_EpisodeRow: no focus, no pressed state); home_page.py@2625-2668 (_ToggleSwitch: NoFocus, no key handling, no hover/focus paint)
- problem: QAbstractScrollArea defaults to StrongFocus, and _TabFocusStyle only rewrites QPushButtons, so every layout-only scroll area is a Tab stop that draws nothing. Custom cards/rows/switches that ARE interactive have no focus policy at all. Carousels rebuilt after startup append their tiles to the END of the focus chain.
- evidence (tabwalk.py, real QTest Tab presses): Home = DashScroll(invisible) -> SearchPill -> ProfileChip -> Watch -> Favorite -> Guide -> SeeAll -> RowScroll(invisible) -> SeeAll -> RowScroll -> SeeAll -> RowScroll -> RowScroll -> PlaylistCard -> AddCardNew -> TileCol x7 (the carousel tiles come AFTER the playlists below them). Movies = DashScroll(invisible) -> Play -> Details -> Search -> Sort -> ChipScroll(invisible) -> "Show 120 more" (bottom of page) -> GenreChip 'All' -> sidebar; the 6,000-poster grid is never reachable. Settings: both pill toggles (Prefer HLS / Low latency) skipped. states3.py focus census: DashScroll/RowScroll/ChipScroll/EpgScroll changed_px=0 when focused.
- fix: `setFocusPolicy(Qt.NoFocus)` on DashScroll, RowScroll (_h_scroller), ChipScroll, EpgScroll, the detail rails (children still scroll into view via _ensure_visible / QScrollArea.focusNextPrevChild); after each carousel/grid rebuild call `QWidget.setTabOrder` along visual order (hero -> row SeeAll -> row tiles -> playlists; sort -> chips -> posters -> more). PosterTile: `setFocusPolicy(TabFocus)`, Enter/Space -> clicked, and in focusIn/Out call `self.card.set_hot(theme.focus_visible(self))` plus a 2px ACCENT_HI ring (mirror _BackdropTile@763-765). _EpisodeRow: TabFocus + Enter/Space + `#EpisodeRow[focusVisible="true"] { border-color: {ACCENT}; }` + a `[down="true"]` press state like _Clickable. _ToggleSwitch: TabFocus, Space/Enter toggles, paint a 2px ACCENT_LINE ring (radius 15, rect.adjusted(-2..)) when theme.focus_visible(self), and lighten TOGGLE_OFF -> _mix(TOGGLE_OFF, TEXT_DIM, .25) on hover (WA_Hover + underMouse()).
- impact: medium-high for keyboard/remote users (the app ships keyboard shortcuts and Tab rings, but a Tab press often does visibly nothing) / risk low-medium (tab order calls must be redone after every rebuild)

## S11 Tooltips render as square CARD boxes with a rounded border inset
- files: theme.py@381-384 (QToolTip border-radius 8px) and @1606-1634 (_TabFocusStyle.polish only makes QMenu translucent)
- problem: QTipLabel is an opaque top-level; Qt fills the whole rect with CARD and draws the 8px rounded ACCENT_LINE border inside it, so the four corners show square CARD wedges outside the violet curve (same bug the menus already fixed with WA_TranslucentBackground + _MenuCardPainter).
- evidence (states5.py): tooltip 162x53, corner pixel (0,0) = #ff161a26 (opaque CARD), not transparent; png5/tooltip.png.
- fix: in _TabFocusStyle.polish, `if arg.metaObject().className() == "QTipLabel":` set FramelessWindowHint|NoDropShadowWindowHint + WA_TranslucentBackground (and the same rounded painter as menus, or rely on QSS background once translucent). Simpler alternative: `QToolTip { border-radius: 0; }` so the shape is honestly square.
- impact: low-medium (every tooltip: channel names, nav labels, buttons) / risk low

## S12 Selected vs hovered: SeasonTab states nearly identical; three different "selected chip" styles
- files: theme.py@569-576 (SeasonTab), @510-515 (GenreChip), @593-596 (NavButton:checked)
- problem: an unselected SeasonTab on hover gets the SAME ACCENT_LINE border and TEXT_HI label as the selected tab; only the fill differs (#0a0c14 vs #1b1935 = 1.15:1). With the pointer on Season 2, both tabs look selected. Meanwhile GenreChip:checked is a solid ACCENT_HI pill with dark text, NavButton:checked a 14% tint + rail — three treatments for "this one is selected".
- evidence: season_tabs pixel samples (png/season_tabs.png): hover fill #0a0c14, checked fill #1b1935, both border ACCENT_LINE; png/genre_chips.png vs png/season_tabs.png.
- fix: reserve the accent border for selection: `QPushButton#SeasonTab:hover { color: {TEXT_HI}; background: {WHITE_HOVER}; border-color: transparent; }` and same for `QPushButton#GenreChip:hover { background: {RAISED}; border-color: {BORDER_STRONG}; }`. Pick ONE selected-chip look for SeasonTab + GenreChip (suggest the GenreChip solid ACCENT_HI/APP_BG treatment for both, since tabs are a primary choice), and note it in DESIGN.md.
- impact: low-medium / risk low

## S13 TV Guide now-line is painted over the on-air programme's title and time
- files: iptv_player/ui/epg_guide.py@389-431 (blocks + text) then @434-451 (now glow 8px + 2px LIVE line drawn last)
- problem: the red line and its 8px glow are drawn after the text, so whenever "now" falls in the first half of the on-air block (most of the time) it strikes through the very title the user is reading.
- evidence: png5/guide_full.png: every on-air cell reads "Show 1 | -0", "15:30 | 16:00" with the line through the glyphs, all rows.
- fix: draw the glow + line right after the gridlines (before the row loop): the on-air fill is translucent (ACCENT a=46) so the line stays visible under the block while the title/time are painted on top; keep the ruler dot/halo where it is. Alternatively clip the line out of each on-air block's text band (rect.x()+11 .. text width).
- impact: low-medium (Guide is a primary screen; the on-air title is the most-read text on it) / risk low

## S14 Channel rows: name jumps 9px when the EPG answer is empty; rows look ragged
- files: iptv_player/ui/main_window.py@341-354 (_ChannelDelegate._layout: reserve only when program is None or truthy)
- problem: None (EPG not known yet) reserves the programme line (name top-aligned, blank line under it); "" (no programme) re-centres the name. Many provider channels have no EPG, so as lazy EPG answers stream in the names visibly drop 9px, and the list ends up mixing top-aligned and centred names.
- evidence: measure.py: name rect top EPG unknown=11.5, EPG ''=20.5, EPG text=11.5 -> 9.0px jump; png/channel_rows.png first two cells.
- fix: always reserve the second line and paint a quiet fallback in TEXT_FAINT when program == "" (e.g. the channel's category via clean_name(stream.category), or "No programme info") — i.e. `reserve = True`, and `text = program or fallback`; tooltip logic unchanged.
- impact: low-medium (visible flicker while scrolling the 15k list) / risk low

## S15 Title-bar caption glyphs are soft at 100% scale and min/max don't respond to hover
- files: iptv_player/ui/icons.py@634-651 (_win_icon: AA strokes at fractional coords, width 1.3), titlebar.py@25-26 + @89-91 (_WinButton min/max created without hover_color), @111-113 (set_maximized swaps icon without a hover variant)
- problem: at DPR 1.0 the maximize square has NO fully opaque pixel (edge alphas 196/136 spread over 2px) and minimize is a 2px band at 66% alpha — the glyphs look grey and blurry next to crisp text. Hovering min/max only tints the background; the glyph stays WIN_BTN #6b7180 (close swaps to white).
- evidence (glyphs.py): max row @1.0x [0,0,196,136,0,0,0,0,136,196,0,0]; min col @1.0x [...,168,168,...]; @1.25x 4/6 edge px partial; png/titlebar_buttons.png hover cells.
- fix: render axis-aligned glyphs pixel-snapped: work in device pixels (`p.scale(1/dpr,1/dpr)` or `pen.setCosmetic(True)`), pen width `max(1, round(dpr))`, coordinates `round(v*dpr) + 0.5*(pen%2)`, Antialiasing off for min/max/restore (keep AA for the close X). Pass `hover_color=theme.TEXT_HI` for WinMin/WinMax and keep it in set_maximized (`set_kind_icon(win_icon(kind, WIN_BTN), win_icon(kind, TEXT_HI))`).
- impact: low (always-visible chrome; reads "unfinished" at 100% scaling) / risk low

## S16 Small controls with no hover/press feedback at all
- files: theme.py@1047-1051 (OsdVolumeBtn hover/pressed forced transparent), @1056-1073 (QSlider handles: no :hover/:pressed), @731-736 + @1554 (AccentSwatch: no :hover), home_page.py@2658-2668 (_ToggleSwitch: paints only on/off)
- problem: the volume glyph (also the mute toggle), the volume/seek slider thumbs, the accent swatches and the pill toggles look identical idle vs hover (and the checked swatch's focus ring is identical to checked).
- evidence: png/osd_buttons.png (mute idle==hover==pressed), png/osd_slider.png (vol idle==hover), png/swatch.png (idle==hover), png/toggle.png (off==off+hover); states3.py census: checked AccentSwatch focus changed_px=0.
- fix: `QPushButton#OsdVolumeBtn:hover { background: rgba(255,255,255,26); border-radius: 13px; }` + `:pressed { background: {ACCENT_PRESS}; }`; `QSlider::handle:horizontal:hover { background: {WHITE}; border: 3px solid {ACCENT_LINE}; margin: -6px 0; width: 14px; border-radius: 10px; }` (keep the groove; size growth stays inside the 26px slider height) and the same for #SeekSlider + `:pressed` with ACCENT; `QPushButton#AccentSwatch:hover { border: 2px solid {BORDER_STRONG}; }` and for checked focus `border: 2px solid {ACCENT_HI}`; _ToggleSwitch hover per S10.
- impact: low (OSD is used constantly but via keyboard/mouse-wheel too) / risk low (OSD QSS is scoped; repaint happens only on hover, not per video frame)
