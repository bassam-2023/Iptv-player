# Speed + smoothness + polish pass — status and remaining work

Last updated 2026-10-24. Everything is **committed** on branch `ui-video-design`:

- `74ba5bc`: first pass (its notes are in the other files in this folder).
- `6477ad6`, `08c31a4`, `7eb5130`, `89f4466` + the commit with this file: second pass. That covers the
  main window and image pipeline, the player overlays, the leftovers, V12 logos and these docs.

The whole tree compiles. The offscreen harness reports **0 slot exceptions** and only the known harmless
offscreen warning "This plugin does not support propagateSizeHints()". The PiP and fullscreen steps
added to the harness raise it 3 times instead of once.

**What is left needs the Windows PC** (GPU, libmpv, the real profile); see "Remaining work". All the
offscreen and cloud-checkable items are done.

| File | What |
|---|---|
| `findings-visual-screens.md` | Visual audit V1–V14, with measurements |
| `findings-visual-states.md` | Component-state audit S1–S16 (hover, focus, disabled, pressed …) |
| `notes-foundation-apis.md` | Shared APIs from the first pass (`motion.py`, `widgets.py`, `add_shadow`, `LiveDot`, tokens) and requests for other files (all handled now) |
| `notes-home.md`, `notes-movies-series.md` | Notes from the first pass's Home and Movies/Series work (their DESIGN.md additions are written now) |
| `../../tools/perf/` | Test harnesses and before/after numbers (see "How to verify") |

---

## Results

### Real GPU (first pass)

RTX 4070 SUPER, local 4K HEVC Main10 PQ 50 fps test stream, `tools/perf/gpu_bench.py`:

| Metric during 4K playback | Before | After pass 1 |
|---|---|---|
| GUI thread blocked inside mpv `render()` | 840 ms of every second | 31 ms/s |
| GUI event-loop slots/s (4 ms probe, max 250) | 57 | ~210–250 |
| Window compositions/s with the OSD visible (video = 50) | 113 | 71 (pass 2 targets ~50; **not yet measured on the GPU**) |
| LIVE-dot repaints over the video | 62/s, repainting the whole ancestor chain | 16/s, small rect only (pass 2: folded into video frames) |
| Dropped / delayed / mistimed frames | 0 / 0 / 0 | 0 / 0 / 0 |

### Offscreen (first pass)

`tools/perf/perf_harness.py`; 15k live channels, 6k movies, 2.5k series. "Before" is
`baseline_before.json`; "after" is `current_offscreen.json`. Both are from the Windows PC.

| Path | Before | After pass 1 |
|---|---|---|
| Movies page open | 423–497 ms | 255 ms (112 ms with images disabled, was 247) |
| Series page open | 508–604 ms | 251 ms (89 ms with images disabled, was 211) |
| Worst stall while scrolling the poster grid | 480–561 ms | 75 ms (34 ms with images disabled) |
| Live TV "All channels" (15k) | 56 ms | 35 ms |
| Home revisit with unchanged data | 60–85 ms (40 tiles rebuilt) | 0.4–3 ms (0 rebuilt) |
| Home paint with logos | 14 ms | 6.7 ms |
| Featured-banner stripe texture (first paint / every resize) | ~340 ms | ~1 ms |

### Offscreen (second pass)

Same harness and machine for both columns: a 4-core Linux cloud box, about 1.5–2× slower than the PC.
Each figure is the median of 3 runs, from `tools/perf/cloud_pass2.json`. Rows not listed are within
noise of each other.

| Path | Before (`74ba5bc`) | After pass 2 |
|---|---|---|
| Live TV "All channels" (15k) | 41.5 ms | 19.8 ms (`clean_name` 7× faster: 19.4 → 2.7 ms per 15k names, identical output) |
| Live filter applied / cleared (12k rows) | 16 / 20 ms | 9 / 9 ms (microbenchmark; harness `live_filter_apply_ms` 25.0 → 20.8) |
| TV Guide paint | 20.2 ms | 17.2 ms (mid-slot microbenchmark 15.3 → 11.6 ms) |
| Window syncs/s, OSD up, simulated 50 fps video | 70.2 (GPU measured 70.8 compositions/s) | **50.0**: overlay repaints ride the frames |
| Overlay repaints/s with the OSD up and no video (paused) | 226 paints, 20.3 syncs | 202 paints, 18.3 syncs (the LIVE dot's 40 ms fallback path) |
| OSD repeats the channel name beside the card | yes | no (also no WxH beside the 4K badge) |
| Image art latency, cold → warm disk cache | Live 51 ms, Movies 32 ms, detail 28 ms (median) | warm run: 2 ms, 6 ms, 3 ms; 307 images served from disk |

---

## DONE in the second pass (verified offscreen; the GPU items still need the PC)

### 1. Main window, image pipeline, TV Guide

- **M2 disk image cache — verified.** `IPTV_PERF_DATA_DIR` reuses one data dir, and the image server
  port, across harness runs.
  - Run 1: 346 writes. Run 2: 307 disk hits; its misses were URLs run 1 never fetched. Run 3: every
    phase served from disk.
  - GUI-thread disk I/O: 0.
  - `IPTV_PERF_CORRUPT=5`: 5 corrupt files detected, deleted and fetched again (5 server requests).
  - Trim: runs once, off the GUI thread, and a second `schedule_trim()` is a no-op.
  - Real profile: 0 files written.
  - `tools/perf/image_cache_check.py` covers the rest: JPEG/PNG choice, original bytes kept, expiry,
    `.tmp` cleanup, and trim to its goal, oldest first.
  - **Harness bug fixed:** on Linux the harnesses used to write `~/.config/IPTVPlayer`. They now point
    the XDG dirs at the temp dir too. (On Windows APPDATA was already redirected.)
- **M6 TV Guide.**
  - The now-line and glow paint before the rows; the ruler dot stays on top.
  - Card fills are opaque, pre-blended with `_over` (hovered rows get their own set), so the line only
    shows in the gutters.
  - The elapsed tint is stronger (alpha 64, pre-blended).
  - Margins use `PAGE_GUTTER` / `PAGE_TOP`, and all three scroll areas are `NoFocus`.
  - Smooth wheel scrolling: a wheel over the channel column is handed to the grid, so one controller
    drives both panes and mixed wheeling accumulates.
  - Paint cost did not regress (see table).
- **M7.** The image pool stays at 6 threads. 6 threads served a whole harness run, so there is no churn
  and `setExpiryTimeout` is unchanged. `clear_image_queue` still drops all queued jobs, promoted ones
  included.
- **Detail-art priority.**
  - `run_async(…, priority=)` returns the job, and `workers.promote(job, prio)` moves a still-queued
    job up.
  - Detail backdrop, poster and episode stills, plus the now-playing card, ask with priority 1. A URL
    the grid already queued is promoted too.
  - Test: with 60 grid jobs queued, a new priority request ran as soon as a worker freed (7th of 61).
    A promoted grid URL ran in the same next wave and reached both waiters.
- **M8.**
  - `clean_name`'s ASCII path has no regex or `translate`: 0 mismatches against the old function on
    300k random strings.
  - The channel filter toggles only the rows that change, via `setRowHidden` (no Python item wrapper
    per row).
- **Requests.**
  - `_notice` shadow: already in place.
  - Live filter "No matches": now the shared `widgets.EmptyState`, as are the loading, empty and error
    states. The dead `#ChannelState*` QSS is gone.
- **Screenshots** (`--shots`): Live TV with a very long category name (elides), the no-match state,
  Guide, Home.

### 2. Player overlays (`video_container.py`)

- **O1.**
  - `_FrameSync` runs deferred overlay repaints at the start of the window's next repaint, which is the
    next video frame. They are painted in that composition; when there are no frames, they run after
    40 ms on their own.
  - It is used by the now-playing LIVE dot (`theme.LiveDot(schedule=…)`) and the 1 s stats readouts.
  - The stats timer now runs only while the OSD is up, and refreshes the moment it shows.
  - `gl_widget.py` is untouched.
- **Shadow radii:** OsdBar 20, NowPlayingCard 14, StatusPanel 14, ReconnectOverlay 16.
- **O3 = V9.**
  - The OSD leaves out the channel name while the card shows it, and the WxH readout while the
    quality badge shows the tier (`OsdBar.set_shown_elsewhere`).
  - VOD card: a 30×44 cover-cropped, rounded poster and one second line ("Movie · 1993 · 1h 40m" /
    "S2 · E5 · Title" under the series name).
  - Live logos: the shared rounded logo tile.
- **O4.** Every OSD `QPushButton` and slider already had QSS hover. The one custom-painted control, the
  PiP resize grip, now brightens on hover and while dragging.
- **O2 skipped (optional).** A ~140 ms fade without a `QGraphicsEffect` needs per-frame snapshots of
  the OSD, card, gear and their shadow underlays painted over the GL video. That risks flicker and
  z-order bugs (PiP and fullscreen restacks) that can't be checked without the GPU, and it adds
  repaints during every show/hide. Not worth it.
- PiP, fullscreen, `_place_osd` and `set_live_mode` were exercised by the harness: movie, episode, live
  → PiP → back → fullscreen → back, with screenshots and 0 exceptions.

### 3. Leftovers

- **`login.py`:** shadow radii LoginCard 20 and SplashCard 18; `btn_ok` uses radius 12 with the
  `ACCENT` glow. The disabled `#HeroResume` box is 236×48, the same as enabled.
- **`theme.py`:**
  - Removed `#TileCaption` (×2), the `#RowScroll` horizontal-scrollbar rules and `#PosterName[hot]`.
  - Also removed `#LibraryEmpty` / `#LibraryEmptyBtn`, which have been unused since VOD moved to
    `EmptyState`.
  - New token `PAGE_MEASURE = 960`, used by Settings and Search.
- **`DESIGN.md`:** every note from `notes-home.md` and `notes-movies-series.md`, plus this pass's APIs.
  Also corrected stale text: the OSD's VOD mode, the Guide's carets (they page by an hour) and
  `#EpgNowBtn`.

### 4. Audit items

- **V12 done.**
  - `icons.logo_tile()` is the one small-logo look: a rounded `RAISED` tile, with a light plate under
    dark logos. It is used by Live rows, Search rows, the Guide's channel column and the now-playing
    card.
  - Search rows and the Guide column show real logos. They share the Live list's LRU and fetch path,
    and only ask for rows on screen: Search after layout and on scroll, the Guide with its EPG
    request.
  - The harness now has one near-black fake logo, and the screenshots show it on the plate in the
    Guide, Search and Live.

### Harness fixes found on the way

These change the meaning of some older metrics:

- **Search:** the step looked for a field that doesn't exist, so it never typed. It now types into
  `_search_input`, so `search_keystroke_max_ms` exists again.
- **Settings:** the step called a `HomePage` attribute that doesn't exist, so it measured and grabbed
  the Guide. It now clicks the sidebar's Settings button and waits out the cross-fade.

---

## REMAINING WORK

### A. Must be checked on the Windows PC (can't be done in a cloud session)

- [ ] **`tools/perf/gpu_bench.py` after the overlay pass.** It needs Windows, the NVIDIA GPU,
      `libmpv-2.dll` in the repo root and the test media (see `tools/perf/README.md`).
  - Expected: `osd_swaps_per_s` ≈ 50, down from 70.8, with 0 dropped / delayed / mistimed frames.
  - In `gpu_current.json`, a few widgets also repainted ~2.8×/s with the OSD up: a `QPushButton` (11.2/s
    over four OSD buttons), `#VideoBadge` 8.4/s and `_WindowGrip` 8.4/s. The offscreen harness doesn't
    reproduce them; it shows only the LiveDot chain and a 1/s badge. Check `osd_paint_events_per_s`. If
    they persist, find what triggers them: mouse hover over the bar or Windows-style animations are
    the suspects.
  - Save the result as `gpu_current.json`.
- [ ] **The real app with the real profile.** Mind the account's ONE-connection limit: close every
      other player first. Check:
  - mouse wheel over Home shelves scrolls the page; tilt-wheel and Shift+wheel glide the shelf
  - tooltips are rounded and translucent with no black corners
  - shadows under the OSD and now-playing card look right over real video, with no flicker on
    fullscreen ↔ PiP
  - shadows at 150 % Windows scaling (the blur scales with DPR)
  - page cross-fades feel right and never happen over video
  - dark channel logos get the light plate: Home tiles, Live list, Search, Guide, now-playing card
  - every existing title's generated poster art changed once (new palette variety). This is expected.
  - **new:** the LIVE dot still pulses smoothly over playing video (it now repaints with the frames)
    and while paused (40 ms fallback)
  - **new:** the OSD shows no channel name while the now-playing card is up, and no WxH beside the 4K
    badge; on a narrow window, where the card hides, the name comes back
  - **new:** VOD card: poster slot + "Movie · year · runtime" / "S · E · title"
  - **new:** Guide: the now-line shows between rows and never over titles; real logos in the channel
    column; the wheel over the channel column glides
  - **new:** Search rows show real logos as they scroll into view
  - **new:** the second launch shows logos/posters noticeably sooner (disk cache in
    `%LOCALAPPDATA%\IPTVPlayer\cache\img`, ~200 MB cap)
  - **new:** opening a movie's detail page while the grid is still loading shows its poster and
    backdrop first
- [ ] Startup and first-frame time with the real provider.

### B. Optional, deliberately not done (higher risk)

- [ ] **Startup:** about 0.8 s of imports before the window. `requests` alone is ~310 ms, including
      `charset_normalizer` ~117 ms. `MainWindow()` takes ~200 ms because every page (Movies, Series,
      Guide, Settings…) is built eagerly. Options: import the main window on a background thread
      while startup auth runs, or build secondary pages lazily (keep the `set_*` calls buffered).
      Medium risk.
- [ ] **mpv options** (zap speed, `video-sync`, etc.) were measured and deliberately left alone. Local
      zap is already ~100–120 ms to first frame, mostly NVDEC init, and real-provider behaviour can't
      be tested without using the account's single connection.
- [ ] **O2 OSD fade:** skipped, see above.

---

## How to verify (offscreen; works in a cloud session)
```
pip install PySide6 requests
python tools/perf/perf_harness.py out.json --shots shots/      # compare with tools/perf/cloud_pass2.json
python tools/perf/prof_gui.py prof.json                          # images disabled + cProfile dumps (prof_*.txt)
python tools/perf/image_cache_check.py                           # disk-cache edge cases
```
- `perf_harness.py` boots the real MainWindow offscreen. mpv is stubbed with MagicMock, and a fake provider
  serves logos and posters from a local HTTP server. It never touches the network or the user's data.
  - Warm-cache and corrupt-file runs: see `IPTV_PERF_DATA_DIR` / `IPTV_PERF_CORRUPT` in
    `tools/perf/README.md`.
- It must report `"slot_exceptions": 0` (exceptions escaping Qt slots, which PySide otherwise swallows)
  and `"real_profile_files_written": 0`.
- Player overlays: `osd_video50_window_syncs_per_s` should stay ≈ 50. Anything above that is an overlay
  composing on its own over the video.
- A Linux box needs `libegl1` (and the usual Qt runtime libraries) for PySide6 offscreen.
- Offscreen renders use the bundled fonts. Arabic and emoji show as boxes offscreen; that is not a bug.
- Known: the harness process sometimes segfaults at exit, after writing its JSON. This happens with the
  old code too.

## Rules that bit before (keep them)
- Never `QGraphicsEffect` on anything that updates often or overlaps the video.
- Anything that animates or ticks over the video repaints through the player's `_FrameSync`, so it rides
  the video frames.
- After `layout.takeAt(i)` + `setParent(None)`, `item.widget()` returns None; capture it once.
- A slot that calls back into a public method re-emitting the same signal = silent fatal recursion. Keep
  `HomePage.show_live()` (no signal) and `_go_live()` (emits) separate.
- Never hand-roll `WM_NCHITTEST`; use `startSystemMove` / `startSystemResize`.
- `faulthandler` `all_threads` must stay False on Windows (libmpv LuaJIT SEH exceptions).
- Harness steps that look up widgets with `getattr(..., None)` fail silently. Check that a step actually
  ran (its metric exists, and its screenshot shows the right page).
- Repo rule: no AI or co-author trailers in commit messages. Never commit `.claude/`,
  `claude agent assistant(do not push gh)/`, `shots_dup.png`, `libmpv-2.dll` or anything with credentials.
