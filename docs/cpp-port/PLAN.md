# C++ port plan

Written 2026-11-05. Phase 0 is done: see [baseline/README.md](baseline/README.md), which holds the numbers
every gate compares against.

## Goal

Ship the IPTV player as a small, fast-starting Windows app whose code is hard to recover.

These are not goals, because C++ won't change them:

- faster channel switching (mostly buffering and the provider)
- higher scroll rates (already about 359 FPS on the 360 Hz screen)

## What the test showed

Measured with `tools/perf/exe_startup.py --local`. The test app is in `Desktop/iptv-cpp-spike`.

| | Python | C++ test |
|---|---|---|
| Package on disk | 264.9 MB | 139.1 MB (libmpv is 102.1 MB of it) |
| Package zipped | 104.1 MB | 57.2 MB |
| Window appears | 0.86 s | 0.64 s |
| First video frame | 1.59 s | 1.36 s |
| Code recovery | 32 app modules recovered with the standard library alone | No function names; text in the code stays readable |

The test leaves out custom painting, category tiles, EPG, the watchdog and menus, so a full port
will land somewhat behind these C++ numbers. That is why the gates below are looser.

## Decisions

These are my recommendations. Tell me if you want any of them changed.

| Decision | Why |
|---|---|
| Keep Qt Widgets, not Qt Quick | Keeps the stylesheet, the design and every measured fix. Qt Quick might repaint faster, but it means redoing the design and re-learning those fixes. It can be evaluated after the switch. |
| Port file by file, with the same names (`ui/home_page.py` to `ui/home_page.{h,cpp}`) | Makes behaviour easy to compare and bug fixes easy to mirror. No redesign during the port. |
| No mixed Python and C++ app | It adds a second toolchain and still ships Python, so the code stays recoverable until the very end. |
| Keep the app runnable at every step | The test's exported widget tree is the scaffold. Each ported page replaces its part of the scaffold. |
| Keep the same user data | Same `%APPDATA%\IPTVPlayer` files and formats, DPAPI included, so people keep their profiles, favorites and history. |
| Same installer identity | Same Inno Setup `AppId` and `IPTVPlayer.exe` name, so the C++ version upgrades in place. It ships as 3.0.0. |
| Load libmpv at runtime, link Qt dynamically | LGPL requires that users can replace these libraries. |
| Code lives in `cpp/` on a `cpp-port` branch | The benches and docs are already in this repo, and fixes are easier to mirror. |
| Live TV only, Windows only | Movies and Series stay removed. DPAPI, DWM and the frame clock are Windows code. |
| Freeze Python features during the port | Python gets fixes only, and each fix is mirrored in C++. New features would have to be built twice. |

## Phases

Sizes are the current Python lines, before the motion commit adds a few hundred more. I expect C++
to run 1.5 to 2 times longer, which is an estimate. I'm giving no dates because I have no measured
pace yet; checkpoint 1 provides one.

| # | Phase | Python modules | Lines |
|---|---|---|---|
| 0 | Prepare | none | none |
| 1 | Project and release pipeline | new | none |
| 2 | Core | `config`, `xtream/*`, `image_cache`, `workers`, `textfmt`, `perf_trace` | 2,053 |
| 3 | Player | `controller`, `watchdog`, `gl_widget` | 1,420 |
| | **Checkpoint 1: pace and stability** | | |
| 4 | Shell and shared UI | `main`, `theme`, `motion`, `widgets`, `titlebar`, `menus`, `dialogs`, `icons`, `svg_icons`, `poster_art` | 5,499 |
| 5 | Sign-in and updates | `login`, `update_dialog`, `updater` | 1,325 |
| 6 | Live TV | `live_browser`, `video_container`, most of `main_window` | 6,554 |
| | **Checkpoint 2: first build you can use every day** | | |
| 7 | Home and Guide | `home_page`, `epg_guide` | 4,551 |
| 8 | Size and startup | custom libmpv, startup work | none |
| 9 | Beta and switch | none | none |

`iptv_player/tools/` (220 lines of developer probes) stays in Python.

### Phase 0: Prepare

No C++ yet. The first four steps need your OK.

1. Confirm your uncommitted delete-playlist edits are finished, then commit them to `live-only`.
2. Merge the motion commit `5efd9df` into `live-only`. This tree is the port's starting point.
3. Push `live-only` as a backup. Its commits exist only on this PC today. Keep
   `claude agent assistant(do not push gh)/` and `shots_dup.png` out of the commit.
4. Settle distribution:
   - **Update feed:** the updater reads releases from `bassam-2023/Iptv-player`, which is now
     private, so an anonymous check gets HTTP 404. The updater treats that as "no releases yet", so
     installed copies silently never see an update. I'd create a public, releases-only repo that
     holds no source. Anyone on 2.0.0 needs one manual install to reach it.
   - **Licence:** replace the MIT `LICENSE` with your own terms, and get legal advice on this and
     on the LGPL duties. Code that was public under MIT while the repo was public may already be
     copied and stays MIT for those copies, so C++ protects new work only.
   - **Signing:** decide whether to buy a code-signing certificate. Unsigned downloads trigger
     Windows SmartScreen warnings.
5. Tag the result `port-baseline` and record baselines on it: startup, `live_zap`, `scroll_bench`,
   `scroll_check`, `gpu_bench`, motion benches, package size.
6. Take golden screenshots of every page and state with `motion_shots.py`. Use the same Qt version
   as the port (see Phase 1), or text rendering may differ and fail the comparison.

**Done when:** the tag is pushed and the baseline numbers and screenshots are stored with it.

### Phase 1: Project and release pipeline

- CMake targets: `iptv_core`, `iptv_player`, `iptv_ui`, the `IPTVPlayer` exe, plus `iptv_tests` and
  `iptv_bench`, which never ship. Start from the test app's build setup.
- Pin Qt 6.11.1, the version PySide6 ships, so the golden screenshots are valid as they stand. `aqt`
  3.3.0 can't read 6.11's package list because Qt moved it to one folder per compiler, so fetch the
  official packages directly and check their SHA-256 (hashes in `baseline/README.md`). The test app
  builds on it.
- Pin libmpv by SHA-256 and keep our own copy of the DLL. A 2024 copy of the zhongfly README says
  it keeps builds for only 30 days.
- CI: build, test, package and installer, plus an AddressSanitizer test build, with warnings as
  errors. Check the cost first: Windows runners on private repos use up GitHub's included minutes
  quickly, and I haven't checked your plan's allowance.
- Logging with the same files and credential redaction as Python.
- Crash handling writes a minidump from an unhandled-exception filter only, never a vectored
  handler: LuaJIT's benign `0xE24C4A02` exceptions must not count as crashes.
- Licence notices for Qt, mpv and FFmpeg, shown in the app and shipped in the installer.
- Installer: add the new plugin folders to `[InstallDelete]`, keep removing `_internal`.

**Done when:** in Windows Sandbox, a CI-built installer upgrades Python 2.0.0 in place, keeps the
profile folder intact and uninstalls cleanly.

### Phase 2: Core

Port config and JSON stores, the Xtream client, the image cache and background workers.

- Test both directions: C++ reads files Python wrote, and Python reads files C++ wrote.
- Measure JSON parsing on a 15,000-channel list off the GUI thread before choosing a parser.
- Test the client against `local_provider.py`, covering every error class and system proxy settings.
- Test that no username or password appears in any log or error message.

**Done when:** tests pass under AddressSanitizer, and a copy of your real profile loads correctly,
favorites and history included. Test profiles missed exactly this once.

### Phase 3: Player

Port the controller, the watchdog and the GL widget.

- Replace synchronous mpv property reads on the GUI thread with observed or async ones. They caused
  about 200 ms stalls during reloads in Python.
- Add stand-in provider modes for drops, stalls, looping replays, EOF and HTTP 403, 404 and 509,
  then compare the watchdog's state changes with Python's.

**Done when:** `gpu_bench`'s 4K HEVC test shows 0 dropped, delayed or mistimed frames, the watchdog
matches Python in every failure mode, and memory stays flat in a long soak on the stand-in. A soak
on your real provider happens only with your OK, since the account allows one connection.

### Checkpoint 1

Compare time spent with lines ported, which gives the first honest estimate for the rest. Review
any memory bugs found. **Decide:** continue, or stop with Python still shipping and little lost.

### Phase 4: Shell and shared UI

Port startup, splash, single-instance guard, stylesheet generation, the frame clock, `SmoothScroll`,
`FastList`, shared widgets, icons and dialogs. Unported pages stay on the scaffold.

- Port the frame clock using a high-resolution waitable timer on its own thread.
- Port `scroll_bench`, `scroll_check` and `motion_shots` into `iptv_bench`, keeping their JSON keys
  so results compare directly.

**Done when:** startup meets its gate on the scaffold and a test list scrolls at 355 FPS or better.

### Phase 5: Sign-in and updates

Port the profile dialogs, error screens, updater and update dialog.

- Keep the updater's safety rules: trusted hosts only, size and SHA-256 checks, private temp folder.

**Done when:** first run, wrong password, inactive account, connection limit and unreachable provider
all behave as in Python, and an update installs from the new public feed in Windows Sandbox.

### Phase 6: Live TV

Port the category grid, channel list and delegates, video overlays and OSD, fullscreen, PiP,
hotkeys, favorites, history, backup feeds, HLS fallback and profile switching.

**Done when:** every gate below passes for these pages and they match the golden screenshots.

### Checkpoint 2

You use this build for real, on screen. Only you can judge smoothness on your 360 Hz monitor.
**Decide:** continue, or change course. Python is still the shipping version.

### Phase 7: Home and Guide

Port the hero, rails, search, settings, EPG guide and their motion. `home_page` and `epg_guide` hold
10 of the app's 25 `paintEvent`s, the most of any phase.

**Done when:** the whole app passes every gate and no scaffold remains.

### Phase 8: Size and startup

- Build a custom LGPL libmpv with only the codecs and features the app uses. This is the biggest
  size saving left, because stock libmpv is about 73% of the test package. Decide the codec list
  from real streams, since a missing codec means a channel that won't play.
- Try showing the window before the sign-in answer arrives (the test waited about 100 ms).
- Re-test the GL driver preload, whose results were inconclusive (61 ms and then 10 ms).
- Try building hidden pages on first use.

**Done when:** the new numbers are recorded and decode tests still pass.

### Phase 9: Beta and switch

1. Publish 3.0.0 as a beta on the public feed, with Python 2.x still available as the way back.
2. Run a full manual checklist from `DESIGN.md` and `docs/perf-polish/TODO.md`.
3. Switch only when you've used it daily without a blocking bug. I'd suggest two weeks.
4. Move Python to an archive branch once 3.0.0 is the default.

## Gates

Python and test numbers are from this PC. Every gate is checked hidden and muted against the
stand-in, except the real-provider and on-screen checks.

| Check | Python now | Gate for the port |
|---|---|---|
| Window appears | 0.86 s | 0.75 s or less |
| First video frame | 1.59 s | 1.45 s or less |
| Package, stock LGPL libmpv | 264.9 MB | 150 MB or less |
| Channel switch (`live_zap`) | about 1.0 s on the real provider | no worse |
| Channel list scrolling | 359 FPS | 355 FPS or more, 0 mpv drops |
| Category grid scrolling | 351 FPS | 345 FPS or more |
| `scroll_check` | ALL OK | ALL OK |
| 4K HEVC playback | 0 dropped, delayed or mistimed | same |
| `osd_full_area_repaints_per_s` | 0 | 0 |
| Golden screenshots | reference | no unexplained differences |
| Memory in a soak | not measured yet | flat |

## Behaviour that must survive

Each of these cost real debugging. Each gets a test or bench check where possible.

**Player**

- `paintGL` renders with `block_for_target_time=0`, or the UI runs at the video's rate.
- A minimized window still renders after each mpv update, or mpv stalls.
- The render context is freed on the GL context's `aboutToBeDestroyed`, and PiP re-creates it.
- Nothing plays before the first show, because there is no render context yet.
- Never set `reconnect_streamed`: it causes the "plays old content, then loops" bug.
- `cache-pause-initial=no` gives the fast channel start; never use `hwdec=auto-copy`.
- Watchdog: forward-only progress, replay detection, buffering awareness, backoff of 1 to 16 s.
- Ignore late events from the file a new load just replaced, using the playlist entry id.
- Overlay repaints run on `frameSwapped`, not in the frame's own repaint, which keeps full-area
  repaints at 0.

**Smoothness**

- `QTimer` ticks about 15 ms apart while mpv runs, which is why the frame clock exists.
- GL swaps aren't vsync-limited on your PC, so the app must pace its own frames.
- `FastList` needs an opaque viewport, repaints only dirty rows and replaces the scroll bar.
- Any visible widget stacked over a moved widget or its ancestors stops Qt moving its pixels. Grips
  hide during glides, and the grid keeps its 6 px margin.
- Don't paint from the clock or the paint clip in a pixel-moved view (the Guide paints one `_now` per
  tick).
- Page fade and sidebar fold use pictures, because a page repaint doesn't fit in one 360 Hz frame.
- `repaint()` is deferred in a window with a `QOpenGLWidget`. Benches must use `update()` plus
  `sendPostedEvents`.

**Data and security**

- DPAPI prefix and entropy stay the same, and undecryptable passwords are kept rather than erased.
- Writes stay atomic, and corrupt files are backed up with a notice to the user.
- Credentials are never logged and never appear in an error message.
- Favorites and history are keyed by profile nickname, and a rename moves them.
- The single-instance guard stays, because the account allows one connection.

## Risks

| Risk | What it would cost | Mitigation |
|---|---|---|
| Memory bugs that Python couldn't have | Crashes in long sessions | Qt parent ownership, AddressSanitizer in CI, soak tests, minidumps |
| A measured fix gets lost | Regressions you'd notice on 360 Hz | The list above, gates, golden screenshots, porting file by file |
| Python and C++ drift apart | Fixes missing from one side | Feature freeze, and a mirror checklist in each Python fix |
| The port runs long | Two codebases for months | Two checkpoints, with Python shipping until the switch |
| Custom libmpv lacks a needed codec | A channel won't play | Keep Phase 8 separate, test against real streams, keep the stock DLL as the fallback |
| LGPL or licence mistakes | Legal exposure when distributing | Dynamic linking, shipped notices, legal advice before the first release |
| Upgrade damages user data | Lost profiles | Two-way file tests, Sandbox upgrade tests, tests on a profile copy |

## Test rules

- Test runs stay hidden and muted, and never put a dialog on your screen.
- Tests use the local stand-in. The real provider is used only with your OK.
- Before handing over any build, also run it on a copy of your real profile.
- Compare builds only within the same bench round, because a busy PC slows every build.
- Check for leftover processes before trusting a bench, because the single-instance guard makes
  later runs exit early.

## What only you can do

- Phase 0: confirm your edits are finished, approve the pushes, and choose the feed, licence and
  signing.
- Phase 1: turn on Windows Sandbox for the installer tests. It's an optional Windows feature, and
  changing it is your call.
- Give me the OK for any real-provider test.
- Checkpoints 1 and 2: decide whether to continue.
- Use the on-screen builds at Checkpoint 2 and in the beta.
