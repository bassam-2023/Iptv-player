# Phase 7: Home and Guide

Written 2026-11-06. Every page of the app is now ported: Home, Live TV, Favorites, Search, Settings and the
TV Guide. No frozen copy of a Python page remains; `ui/scaffold`, `assets/tree.json` and its exporter are
gone. Python is still the version that ships.

Everything below was measured hidden and muted, on the local stand-in or a local file, with the C++ and
Python numbers of each row from the same bench round. Nothing here has been on a screen or on your account.

## What came before it: the bugs you saw on screen

Trying the Checkpoint 2 build on your account showed three bugs, and comparing every screen with the Python
app showed they're Python's too. Both builds got the same fix (c848c6d on `cpp-port`, and 6ac03ea on
`live-only` for the Python app you use every day, local only):

- **"Pick a channel to start watching" after a restart, with nothing playing.** Startup reopens the last
  category and looks for the last channel in it. If you'd browsed another category while it played, it
  decided the channel was gone and stopped it. Now it's gone only if the list is the channel's own category
  or all channels. `cpp/tests/compat/resume_checks.py` runs both builds through it, and fails on the old code.
- **Double-clicking the title bar didn't maximize.** The press started Windows' move loop, which swallowed
  the second click. The drag now starts once the pointer moves, as on a native title bar.
- **A new category's list opened scrolled down**, at the previous list's position. It starts at the top now.

The rest of what you saw was the frozen Home, Favorites, Search, Settings and Guide pages, which this phase
replaces. The brown tint round a maximized window is your wallpaper, not the app.

## Results against the gates

| Check | Python | C++ | Gate | |
|---|---|---|---|---|
| Window appears | 0.87 s, 0.87 s | 0.64 s, 0.64 s | 0.75 s or less | met |
| First video frame | 1.59 s, 1.59 s | 1.14 s, 1.14 s | 1.45 s or less | met |
| Pictures of every state `motion_shots.py` takes (51) | reference | 50 identical, 1 within noise | identical | met |
| Every scroll scene, 3 rounds | see below | no worse in any round | no worse | met |
| Every animation, 3 rounds | see below | no worse in any round | no worse | met |
| Channel list, 3 rounds | 358.4 to 359.0 FPS | 359.5 to 359.7 FPS, 0 drops | 355 FPS | met |
| Moved pixels equal a full repaint, list and grid | pass | pass | pass | met |
| Package, stock LGPL libmpv | 264.9 MB | 139.1 MB | 150 MB or less | met |

Startup got faster than at Checkpoint 2 (0.64 s and 1.14 s, against 0.64 s and 1.17 s): the real pages cost
less to build than rebuilding the frozen copies from their export did.

The one picture that isn't identical is the Favorites grid scrolled: 6 to 36 pixels on tile corners, 1 level
out of 255, varying from run to run. Two Python runs differ from each other in the same state the same way (12
pixels, 1 level), so it's the noise floor, not the port.

### Scrolling, frames per second, 3 rounds

| Scene | Python | C++ |
|---|---|---|
| Home (the page scrolls 101 px at 1920x1040) | 210.2 to 211.2 | 209.8 to 210.4 |
| A carousel, Shift and wheel | 359.3 to 359.5 | 359.2 to 359.4 |
| Favorites | 327.5 to 330.0 | 331.2 to 331.6 |
| Search results | 359.0 to 359.1 | 359.0 to 359.1 |
| The Guide, rows seen for the first time | 326.3 to 332.2 | 358.1 |
| The Guide, back over the same rows | 349.7 to 357.2 | 358.1 to 358.2 |

The Guide is where the port gains: Python stalls for up to 261 ms while programme answers land as it scrolls,
and the port's longest gap is 9 ms. The Home row is the one a hair under Python's, by at most 1.4 FPS, inside the
gate's 2% and within the spread of either build's own runs.

### Animations, share of the frames a perfect display would show, 3 rounds

| Animation | Python | C++ |
|---|---|---|
| The sidebar folding, on Home | 98.1 to 98.7% | 98.5 to 98.9% |
| ... on the Guide | 97.7 to 98.3% | 98.2 to 98.5% |
| ... on Settings | 96.7 to 98.7% | 98.2 to 98.7% |
| ... over the category grid | 96.5 to 98.5% | 99.0% |
| ... beside playing video | 30.3 to 30.5% | 36.5 to 37.5% |
| The active-entry pill | 99.8 to 100% | 100% |
| The logo fade | 101.4 to 101.5% | 101.5% |
| The page cross-fade | 101.9 to 102.5% | 102.1% |
| A nav click, frames a run (no ideal) | 52.8 to 54.8 | 56.4 to 57.2 |

Folding beside video is slow in both: the page can't be stood in for by a picture there, as the video would
freeze in it, so it reflows at every step.

## Checks that pass on the final code

- `iptv_tests`: 11 test objects, the new Home page tests included (search ranking, caps and filters, the
  keyboard cursor, the decoder pill, the account card, the hero's lines, the Favorites grid, the Guide's
  lazy requests).
- `app_shots.py` (51 states), `scroll_gate.py 3 --app --pages`, `resume_checks.py`, `shell_checks.py`,
  `signin_flows.py`, `widget_shots.py`, `two_way.py`, `iptv_bench check`, and `player_checks.py` watchdog,
  gpu, survives, zap and osd.
- AddressSanitizer, nothing found: every photographed state, the full scroll bench (every scene above, with
  real video) and the unit tests. It doesn't instrument libmpv or the GPU driver.

## Bugs these checks found, all fixed

- The decoder pill said "–" and "Decoding on the CPU" before anything played, instead of "Idle": a
  comparison with a non-ASCII dash written as a Latin-1 string. Found by the pictures.
- The scroll bench wrote to a finished block's flag when playback restarted later. Found by
  AddressSanitizer; in the bench, not the app.

## What's left

Phases 8 and 9 port no lines:

- **Phase 8, size and startup:** a custom LGPL libmpv with only the codecs the app uses (stock libmpv is about
  73% of the package), then the startup experiments the plan lists.
- **Phase 9, beta and switch:** you use it as your everyday app, then it replaces Python in the installer.

Still waiting on you, as at Checkpoint 2: where the public update feed lives and turning on Windows Sandbox
(an update installing, and the upgrade from 2.0.0), pushing `cpp-port` (CI), the licence and code signing.

Trying it is the same as at Checkpoint 2: close the Python app, then run
`cpp\dist\IPTVPlayer\IPTVPlayer.exe --real-provider`. Don't run the installer: it has the Python app's AppId.

The numbers: `phase-7/`.
