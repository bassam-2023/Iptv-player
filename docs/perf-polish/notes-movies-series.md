# Movies / Series notes (requests for other files + DESIGN.md notes)

## DESIGN.md (owner: lead / Foundation) — notes to add
- **Poster tiles are self-painting** (`vod_page.PosterTile`, objectName `PosterTile`): art + hover/focus
  chrome + name + year·genre caption in ONE widget. The caption keeps the `#PosterName` / `#PosterMeta`
  QSS look — the tile reads both fonts (and line heights) from two polished probe labels, so those two
  rules must stay in the sheet. `#PosterName[hot="true"]` is no longer used (the painted name switches to
  ACCENT_HI itself); it can be deleted or kept as documentation.
- **Tile hover glow**: one shared, mouse-transparent anchor per tile host (objectName `PosterHoverGlow`)
  carrying a `theme.add_shadow(blur=30, y=0, alpha=95, radius=12, color=ACCENT)` underlay, moved under the
  hot tile. No `add_glow` / QGraphicsEffect on tiles any more. (The old per-card drop-shadow effect was
  clipped by the tile's own bounds to the strip under the art; the glow now shows on all four sides, as
  the code comment always intended.)
- **Tile states**: hover = 2px ACCENT ring + ACCENT wash + play disc + name ACCENT_HI; keyboard focus
  (theme.focus_visible) = same with a 2px ACCENT_HI ring; pressed = APP_BG wash. Enter/Space activates.
- **Episode rows**: TabFocus; Enter/Space plays; focus = 1px ACCENT_HI ring painted over the QSS card;
  pressed = ACCENT wash (alpha 26) + ring. Optional: the same could live in QSS as
  `#EpisodeRow[focusVisible="true"] { border-color: ACCENT_HI }` — the painted version needs nothing.
- **Art arrival**: poster/backdrop/thumb art cross-fades (180 ms, motion.fade_in) from what was on screen
  (the generative stand-in) — only when something of that title was already painted; cached art on open
  and art for off-screen/pooled tiles shows instantly (no animation object).
- **Library page**: vertical scrollbar always on (a QScrollBar subclass that paints nothing while there
  is nothing to scroll) so the header/chips never shift by its width; search box fixed 220px.
- **Rails** (genre chips, season tabs, cast, More like this): no scrollbar, `widgets.attach_row_paddles`
  + horizontal `motion.install_smooth_scroll`; they consume only horizontal wheel input (tilt, touchpad,
  Shift+wheel); a plain vertical wheel scrolls the page. Rails and page scrollers are `NoFocus`.
- **Spacing**: Movies/Series banner + library section and both detail pages use `theme.PAGE_GUTTER`
  (library was 36). Genre chip strip is 40px tall (was 48 incl. its scrollbar). Synopsis rich-text
  line-height 125% (was 160), episode plot 120% (was 150). Season count = mono number + "seasons" word.
- **Stripe texture**: `_diagonal_stripe` is a cached seamless texture (~29.7deg instead of exactly 30deg).

## Harness (lead)
- `movies_genre_switch_median_ms` measures nothing: `w._load_movies_category(cid)` answers are dropped by
  `MediaLibrary.set_items(..., category=cid)` because the user never clicked that chip (`_requested_cat`
  stays None). Use `lib._choose_category(cid)` to exercise the real path.
- With images enabled, per-step wall times on Movies (scroll/resize/detail open) are dominated by GIL
  contention from the image pipeline threads (requests + `QImage.loadFromData` in workers + the harness's
  own HTTP server threads): a profiled 80 ms scroll step had ~17 ms of GUI-thread work. A faster page open
  leaves more poster fetches in flight during the next scenario, so e.g. `series_detail_open_ms` reads
  ~190 ms in the stock harness but 80 ms (old and new alike) once the backlog is drained (pump(2500)).
- The harness process segfaults intermittently at exit (after the JSON is written) with BOTH the old and
  the new vod_page (seen 1 in ~4 runs each) — a teardown race, not tied to this pass.

## main_window.py (Live/shell agent) — optional
- Poster fetches for the Movies/Series grid queue FIFO behind each other; a detail page's own poster waits
  behind every grid poster requested before it. If cheap, give detail-page art (or the most recent request)
  priority in the image pool.
