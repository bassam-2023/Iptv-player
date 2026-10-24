# Speed + smoothness + polish pass — status and remaining work

Last updated 2026-10-24. Everything here is **uncommitted** on branch `ui-video-design`. It sits on top of
the earlier uncommitted video-design restyle (base commit `00eb2f3`). The whole tree compiles, and the
offscreen harness reports **0 slot exceptions** and only the 2 known harmless Qt warnings.

Work was split by file so the pieces stay independent. Each section below names the files it owns.
Detailed per-item specs are in the other files in this folder:

| File | What |
|---|---|
| `findings-visual-screens.md` | Visual audit V1–V14, with measurements |
| `findings-visual-states.md` | Component-state audit S1–S16 (hover, focus, disabled, pressed …) |
| `notes-foundation-apis.md` | New shared APIs (`motion.py`, `widgets.py`, `add_shadow`, `LiveDot`, tokens) plus requests left for other files |
| `notes-home.md`, `notes-movies-series.md` | Notes from the Home and Movies/Series work, including DESIGN.md additions not yet written |
| `../../tools/perf/` | Test harnesses and before/after numbers (see "How to verify") |

---

## Results so far

Real GPU (RTX 4070 SUPER, local 4K HEVC Main10 PQ 50 fps test stream, `tools/perf/gpu_bench.py`):

| Metric during 4K playback | Before | Now |
|---|---|---|
| GUI thread blocked inside mpv `render()` | 840 ms of every second | 31 ms/s |
| GUI event-loop slots/s (4 ms probe, max 250) | 57 | ~210–250 |
| Window compositions/s with the OSD visible (video = 50) | 113 | 71 |
| LIVE-dot repaints over the video | 62/s, repainting the whole ancestor chain | 16/s, small rect only |
| Dropped / delayed / mistimed frames | 0 / 0 / 0 | 0 / 0 / 0 |

Offscreen harness (`tools/perf/perf_harness.py`; 15k live channels, 6k movies, 2.5k series). "Before" is
`tools/perf/baseline_before.json`; "now" is `tools/perf/current_offscreen.json`:

| Path | Before | Now |
|---|---|---|
| Movies page open | 423–497 ms | 255 ms (112 ms with images disabled, was 247) |
| Series page open | 508–604 ms | 251 ms (89 ms with images disabled, was 211) |
| Worst stall while scrolling the poster grid | 480–561 ms | 75 ms (34 ms with images disabled) |
| Live TV "All channels" (15k) | 56 ms | 35 ms |
| Home revisit with unchanged data | 60–85 ms (40 tiles rebuilt) | 0.4–3 ms (0 rebuilt) |
| Home paint with logos | 14 ms | 6.7 ms |
| Featured-banner stripe texture (first paint / every resize) | ~340 ms | ~1 ms |

`series_detail_open_ms` reads higher now (~160 ms vs ~100 ms). This is a harness artifact: Movies opens
faster, so more poster downloads are still queued when that step runs. Once the queue drains, old and new
code both measure ~80 ms (see `notes-movies-series.md`).

---

## DONE (verified offscreen; real GPU where noted)

**Render path** (`player/gl_widget.py`): `paintGL` passes `block_for_target_time=False`. Verified on the
real GPU: frame pacing unchanged (swap-interval stdev 0.5 → 0.8 ms) and 0 drops.

**Text** (`ui/textfmt.py`): `clean_name` ASCII fast path. Identical output on 200k random strings, about
2× faster.

**Foundation** (`theme.py`, `icons.py`, `poster_art.py`, `titlebar.py`, `dialogs.py`, new `motion.py`, new
`widgets.py`, `DESIGN.md`):
- `LiveDot` paints its own alpha on a 20 fps timer that runs only while visible. No `QGraphicsOpacityEffect`.
- `add_shadow` is now a cached, pre-blurred sibling "underlay" widget instead of `QGraphicsDropShadowEffect`.
  Live graphics effects in the window went from 11 to 1.
- The app-wide focus-ring event filter is cheaper (dict dispatch).
- QSS fixes S1, S2, S5, S7, S8, S11, S12, S16 and V10. New tokens `PAGE_GUTTER` / `PAGE_TOP` / `GLASS` /
  `GLASS_HOVER`, and new objectNames `#RowPaddle` / `#TileMeta` / `#EmptyAction`.
- Disabled icons dim instead of brightening (S4).
- Crisp title-bar glyphs, and min/max change colour on hover (S15).
- Poster art: clip fix (V3/S3), 91 palettes instead of 21 (V14), cached.
- `motion.py`: smooth wheel scroll, animated scroll bar, cross-fade, fade-in.
- `widgets.py`: `EmptyState` and carousel paddles with an edge fade.

**Home** (`home_page.py`), H1–H12 all done:
- One page keyline (V1/V2).
- Logo-toned tiles with a light plate behind dark logos and cached art (V4).
- Hero tone taken from the logo, one logo, mono "HH:MM – HH:MM · N min left" line (V5).
- Shelves: no scrollbars, paddles + edge fade, a vertical wheel over a shelf now scrolls the page (V6).
- In-tile meta line and even shelf pitch (V8).
- Settings and Search capped at 960 px; duplicate "Account info" entry removed (V11).
- `EmptyState` everywhere (V13).
- Tab order and focus fixed; `_ToggleSwitch` is keyboard-operable (S10).
- Smooth scrolling and page cross-fades, never over the Live/video page.
- Unchanged rows are not rebuilt; tiles are reused.

**Movies / Series** (`vod_page.py`), P1–P11 all done:
- `PosterTile` is one self-painting widget.
- Chunked, diff-aware grid builds (24 tiles or 12 ms per event-loop turn).
- Stripe texture is a cached seamless tile.
- `PAGE_GUTTER` everywhere.
- Rails: paddles, horizontal-only wheel.
- Typography: synopsis 125 %, episode plot 120 %, separate season count.
- Skeleton count sized to the viewport; `EmptyState` for empty and error states.
- Fixed library scrollbar gutter and fixed-width search box.
- Keyboard focus on posters and episode rows.
- Smooth scrolling; posters fade in when their art arrives.

**Main window / network** (`main_window.py`, `xtream/client.py`, new `ui/image_cache.py`):
- M1: `requests` proxy/env lookup memoised per host. It was reading the registry on every request.
  0 mismatches across 1,152 equivalence checks.
- M2: disk cache of downscaled logos and posters (`%LOCALAPPDATA%\IPTVPlayer\cache\img`, about 200 MB cap,
  14-day refresh, trimmed in the background). Code is in; **its verification is still open (see below)**.
- M3: the "Trending" shelf no longer duplicates Favorites and is labelled honestly. The hero EPG answer is
  reused for 60 s instead of re-fetched on every Home visit. Hero programme times are passed through.
- M4: long category names elide in `#BrowserCatBtn`.
- M5: channel rows always reserve the programme line (no 9 px jump as EPG arrives); empty EPG shows the
  category name in a faint colour.

---

## REMAINING WORK (in suggested order)

### 1. Main window / image pipeline / TV Guide — files: `ui/main_window.py`, `ui/epg_guide.py`, `ui/workers.py`, `ui/image_cache.py`, `xtream/client.py`
- [ ] **M2 verify the disk image cache.** Run the offscreen harness twice against the SAME `LOCALAPPDATA`
      temp dir; the stock harness creates a fresh temp dir each run, so add an env override. The second run
      must serve logos and posters from disk (count hits via `image_cache` stats) and show them sooner.
      Also check:
      - The GUI thread never touches the disk.
      - Corrupt files are deleted and refetched.
      - Trim runs once, in the background.
      - Nothing is written under the real `%APPDATA%` / `%LOCALAPPDATA%` during tests.
- [ ] **M6 TV Guide now-line** (V7/S13), in `epg_guide.py`. The `_over(base, top, alpha)` helper is already
      added but not used yet. To do:
      - Paint the now-line glow and line BEFORE the row loop, and keep the ruler dot on top.
      - Make the programme-card fills opaque by pre-blending onto APP_BG with `_over`, so the line no longer
        strikes through on-air titles.
      - Make the elapsed tint a bit stronger.
      - Use `theme.PAGE_GUTTER` page margins.
      - `NoFocus` on the guide's layout-only scroll areas.
      - `motion.install_smooth_scroll` on its vertical scroll.
      - Check that the guide's `grab()` paint cost doesn't regress (baseline ~12 ms).
- [ ] **M7** `workers.py`: keep the image pool bounded (6). If thread creation shows in profiles, lengthen
      `setExpiryTimeout`. `clear_image_queue` must still work.
- [ ] **M8 (optional)**: any remaining O(n) Python in `_populate_channels` / `_apply_channel_filter`.
- [ ] Requests from other notes:
      - `theme.add_shadow(self._notice, blur=30, y=10, alpha=140, radius=12)`.
      - Live-filter "No matches" → `widgets.EmptyState`.
      - Give detail-page art priority over queued grid posters in the image pool (`notes-movies-series.md`).
- [ ] Full harness run plus screenshots: Live TV with a very long category name, Guide, Home.

### 2. Player overlays — file: `ui/video_container.py` (NOT started)
- [ ] **O1 overlay repaint budget.** The real-GPU numbers are in `tools/perf/gpu_current.json`:
      `osd_paint_events_per_s` with the OSD up shows a QPushButton ~11/s, `#VideoBadge` 8.4/s and
      `_WindowGrip` 8.4/s, beyond the expected 50/s video and 16/s LiveDot. Target ≤ ~70 compositions/s
      for 50 fps video, ideally less.
      - Update only on real value changes, with small dirty rects and ≤ 4–10 Hz where the visual allows.
      - Stop timers while the OSD or overlay is hidden; nothing should animate while hidden.
      - Do not touch `gl_widget.py`.
- [ ] Pass real corner radii to `add_shadow`: OsdBar `radius=20`, NowPlayingCard `radius=14`, StatusPanel
      `radius=14`, ReconnectOverlay `radius=16`. Never put a `QGraphicsEffect` back on an overlay.
- [ ] **O2 (optional)** ~140 ms OSD / now-playing fade. Only do it with painted alpha during the transition
      (no effects) and with no extra steady-state repaints; otherwise skip.
- [ ] **O3 = V9:** remove duplicated chrome.
      - Hide the OSD title and resolution tiers while the now-playing card and VideoBadges already show
        them.
      - VOD now-playing card: poster cover-cropped into a ~30×44 rounded slot, plus a second line
        ("Movie · 1993 · 1h 40m" / "S1 · E3 · title").
      - Rounded clip on live logos.
- [ ] **O4:** hover feedback for any custom-painted OSD control not covered by the new QSS.
- [ ] Verify with `gpu_bench.py` (Windows PC only) and the offscreen harness. Check that the PiP,
      fullscreen, `_place_osd` and `set_live_mode` paths still work.

### 3. Small leftovers in files nobody owned
- [ ] `login.py`:
      - `add_shadow` radii: LoginCard 20, SplashCard 18.
      - `btn_ok`: `radius=12, color=theme.ACCENT` (violet glow).
      - Check the `#LoginCard ... HeroResume:disabled` box size (see `notes-foundation-apis.md`).
- [ ] `theme.py` dead QSS cleanup:
      - `#TileCaption`.
      - `#RowScroll QScrollBar:horizontal`, now that every rail hides its bar.
      - Legacy `QFrame#EmptyState` strip.
      - `#PosterName[hot="true"]`.
      - Add a `PAGE_MEASURE = 960` token and use it in `home_page._MEASURE`.
- [ ] `DESIGN.md`: add the notes listed in `notes-home.md` and `notes-movies-series.md`:
      - self-painting PosterTile, PosterHoverGlow, tile/episode states
      - toggle-switch focus
      - rails and paddles
      - single-column measure
      - art fade-in
      - stripe texture angle

### 4. Audit items deliberately not done (optional, higher risk)
- [ ] **V12** channel identity: Search rows and the Guide channel column still show call-sign blocks instead
      of the real logo. Needs visible-rows-only logo fetches through the existing image pool.
- [ ] **Startup**, about 0.8 s of imports before the window. `requests` alone is ~310 ms, including
      `charset_normalizer` ~117 ms. `MainWindow()` takes ~200 ms because every page (Movies, Series,
      Guide, Settings…) is built eagerly. Options: import the main window on a background thread while
      startup auth runs, or build secondary pages lazily (keep the `set_*` calls buffered). Medium risk.
- [ ] mpv options (zap speed, `video-sync`, etc.) were measured and deliberately left alone. Local zap is
      already ~100–120 ms to first frame, mostly NVDEC init, and real-provider behaviour can't be tested
      without using the account's single connection.

### 5. Must be checked on the Windows PC (cannot be done in a cloud session)
- [ ] `tools/perf/gpu_bench.py` before and after the player work. It needs Windows, the NVIDIA GPU,
      `libmpv-2.dll` in the repo root and the test media (see `tools/perf/README.md`).
- [ ] The real app with the real profile. Mind the account's ONE-connection limit: close every other player
      first. Check:
  - mouse wheel over Home shelves scrolls the page; tilt-wheel and Shift+wheel glide the shelf
  - tooltips are rounded and translucent with no black corners
  - shadows under the OSD and now-playing card look right over real video, with no flicker on
    fullscreen ↔ PiP
  - shadows at 150 % Windows scaling (the blur now scales with DPR)
  - page cross-fades feel right and never happen over video
  - dark channel logos get the light plate on tiles; the hero colour matches the logo
  - every existing title's generated poster art changed once (new palette variety). This is expected.
- [ ] Startup and first-frame time with the real provider.

---

## How to verify (offscreen; works in a cloud session)
```
pip install PySide6 requests
python tools/perf/perf_harness.py out.json --shots shots/      # compare with tools/perf/current_offscreen.json
python tools/perf/prof_gui.py prof.json                          # images disabled + cProfile dumps (prof_*.txt)
```
- `perf_harness.py` boots the real MainWindow offscreen. mpv is stubbed with MagicMock, and a fake provider
  serves logos and posters from a local HTTP server. It never touches the network or the user's data.
- It must report `"slot_exceptions": 0`. That counts exceptions escaping Qt slots, which PySide otherwise
  swallows.
- Offscreen renders use the bundled fonts. Arabic and emoji show as boxes offscreen; that is not a bug.
- Known: the harness process sometimes segfaults at exit, after writing its JSON. This happens with the
  old code too.

## Rules that bit before (keep them)
- Never `QGraphicsEffect` on anything that updates often or overlaps the video.
- After `layout.takeAt(i)` + `setParent(None)`, `item.widget()` returns None; capture it once.
- A slot that calls back into a public method re-emitting the same signal = silent fatal recursion. Keep
  `HomePage.show_live()` (no signal) and `_go_live()` (emits) separate.
- Never hand-roll `WM_NCHITTEST`; use `startSystemMove` / `startSystemResize`.
- `faulthandler` `all_threads` must stay False on Windows (libmpv LuaJIT SEH exceptions).
- Repo rule: no AI or co-author trailers in commit messages. Never commit `.claude/`,
  `claude agent assistant(do not push gh)/`, `shots_dup.png`, `libmpv-2.dll` or anything with credentials.
