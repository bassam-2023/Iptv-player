# Checkpoint 2: first build you can use every day

Written 2026-11-06, at the end of Phase 6. The plan stops here for you: use the build for real, on screen, and
decide whether to continue or change course. Python is still the shipping version.

Everything below was measured hidden and muted, on the local stand-in or a local file. The C++ build has never
been on a screen or on the real provider: only you can judge it there.

## What's real in this build, and what's a picture

| Part | State |
|---|---|
| Startup, sign-in, profile dialogs, error screens, single-instance guard | ported |
| Live TV: category grid, channel list, now/next and EPG lines, logos, filter | ported |
| Video, OSD, now-playing card, network banner, fullscreen, PiP, hotkeys | ported |
| Favorites, history, backup feeds, HLS fallback, stream format | ported |
| Sidebar, its pill and fold motion, page fades | ported |
| Updater and update dialog | ported, but the feed is still the private repo, which answers 404 |
| Home dashboard, Favorites page, Search, Settings, Guide | **static copies** of Python's pages until Phase 7: they look right and do nothing |
| Switching profile on screen | the switch itself is ported and tested, but its menus are on the Home page, so not reachable yet |

## How to try it

1. Close the Python app. They share the single-instance guard, so the C++ build would only say it's already
   running, and the account allows one connection anyway.
2. Run the portable build, not the installer:

   ```
   cpp\dist\IPTVPlayer\IPTVPlayer.exe --real-provider
   ```

   **Don't run the installer.** It has the Python app's AppId, so it would replace your Python install.
3. Without `--real-provider` the build refuses any host but the local stand-in and is always muted: that's
   what every test runs. With it, it signs in to your active profile and plays sound as your settings say.

It reads and writes the same files as Python: profiles, settings, favorites, history and resume points.
`two_way.py` checks that a C++ load-and-save leaves Python's view of them unchanged, unknown settings included,
so going back to Python is just closing this and opening that. Its log is in the same place as Python's.

What's worth your eyes on the 360 Hz monitor: scrolling the channel list and the category grid, the sidebar
fold and page fades, the OSD over playing video, channel switching, fullscreen and PiP. And whether anything
behaves differently from Python on your account: its sign-in, its EPG, its logos and its backup feeds.

## Results against the gates

The C++ and Python numbers in each row are from the same bench round. The timing rows are from the final round,
on the final code.

| Check | Python | C++ | Gate | |
|---|---|---|---|---|
| Window appears | 0.88 s, 0.87 s | 0.64 s, 0.64 s | 0.75 s or less | met |
| First video frame | 1.61 s, 1.60 s | 1.17 s, 1.18 s | 1.45 s or less | met |
| Channel list scrolling, video beside it, 3 rounds | 358.8 to 359.3 FPS, 0 drops | 359.3 to 359.7 FPS, 0 drops | 355 FPS, 0 video drops | met |
| Category grid scrolling, 3 rounds | 349.3 to 350.9 FPS | 350.9 FPS each time | 345 FPS | met |
| Moved pixels equal a full repaint, list and grid | pass | pass | pass | met |
| Overlay repaints of the whole video under the OSD | 0 per s | 0 per s | 0 | met |
| Same, with the list scrolling under it | 17.7 per s | 0.3 per s | compare | better |
| Channel switch, stand-in, first frame | 564 ms, 513 ms | 555 ms, 510 ms | no worse | met |
| 4K HEVC on nvdec | | 0 dropped, delayed or mistimed | 0 | met |
| Live TV golden screenshots: categories, channels, scrolled | reference | identical | identical | met |
| Shared widgets, 19 scenes, text included | reference | pixel-identical | identical | met |
| Stylesheet, all 5 accents | reference | identical | identical | met |
| Sign-in, 39 scenarios: first run, wrong password, inactive, connection limit, unreachable | reference | identical | identical | met |
| Memory, 2 hours, 239 switches on the real window | | 799 MB at the start; 786 MB, then 790 MB, averaged over the last two thirds | flat | met |
| GDI and USER objects over those 2 hours | | flat | flat | met |
| Package, stock LGPL libmpv | 264.9 MB | 138.9 MB (57.1 MB zipped, installer 41.5 MB) | 150 MB or less | met |

**Scrolling isn't the frame-rate number alone.** Both builds drop video frames while the category grid covers the
video (220 to 244 frames a run), and both show a gap of 41 to 61 ms when the grid hits its end. Those are
Python's behaviour, kept. Phase 4's bench showed one 20 ms stall on the first scrolled frame; on the real
window the first frame takes 1.3 to 2.0 ms.

**The busy OSD row is a Python cost the port doesn't have.** Python repaints every overlay on the video about 18
times a second while the list scrolls under the OSD. Python is feature-frozen, so it stays.

Memory and handles: the soak's handles grow about 1.9 per channel load, as Phase 3 found in both builds with
either libmpv. Phase 8's custom libmpv is the place to look again.

AddressSanitizer found nothing on the real window either, scrolling beside real video, nor on the full test suite.
It doesn't instrument libmpv or the GPU driver.

The files' numbers: `checkpoint-2/`.

## Bugs these checks found, all fixed

- The category grid's tile cache read a tile through an iterator after evicting it: a crash the real-window
  scroll bench hit.
- Python's own `scroll_check.py` could never fail: it repainted a viewport its opaque child covers, so it
  compared a picture with itself. Fixed in the Python tooling; the app passes the honest version.
- Python's case folding differs from Qt's ("ß" becomes "ss"), and it seeds poster art and search. The port
  uses a table generated from Python's.
- The host check didn't split a URL the way Python's `urlsplit` does, brackets and empty hosts included.
- The stand-in's 5-request backlog delayed a logo by half a second now and then, so a photograph missed it. Its
  new data sets get a bigger backlog; the app was right.

## Pace

| | Python lines | C++ lines | C++ per Python line |
|---|---|---|---|
| Phase 4: shell and shared UI | 5,499 | 4,636 | 0.84 |
| Phase 5: sign-in and updates | 1,325 | 1,948 | 1.47 |
| Phase 6: Live TV, with the sidebar shell | 6,554 | 8,187 | 1.25 |
| Phases 2 to 6 | 16,839 | 19,465 | 1.16 |

Phase 4's C++ count is from its commit; Phases 5 and 6 count their files as they stand now.

Phase 4 took about 1.8 hours and Phase 5 about 50 minutes of working time. Phase 6 ran across your usage-limit
pause and a 2-hour soak, so I can't give it a clean figure; it was the slowest per line, because each window
measurement needed its own stand-in data and a matching Python run.

**4,551 Python lines remain**, all in Phase 7: the Home page and the Guide, which hold 10 of the app's 25
`paintEvent`s. Then Phase 8 (custom libmpv, startup work) and Phase 9 (beta and switch) port no lines. My
estimate for Phase 7 is 4 to 7 hours of working time, a judgment and not a measurement: it's the most painting
and motion of any phase, and every frame of it must match Python's and hold the frame rate.

## Not done, and why

| What | Blocked on |
|---|---|
| Use on screen and on your account | You: that's this checkpoint |
| An update installing from the new public feed (Phase 5's finish line) | Where the feed lives, and Windows Sandbox |
| Installer upgrade from 2.0.0 (Phase 1's finish line) | Windows Sandbox. The test script is ready |
| CI has never run | Pushing `cpp-port`. The workflow only starts by hand, so a push alone spends no runner minutes |
| Licence and code signing | Your decisions from Phase 0 |
| The browser-style User-Agent on the real provider | Your first `--real-provider` run. Python's never took effect, so it sends `python-requests` |
| Profile switching, licence notices and settings on screen | Phase 7's pages |

## Risks that remain

1. **What only a screen shows.** Everything here ran in a window clipped to one pixel. Frame pacing on a real
   360 Hz display, the compositor, and how motion feels are untested by me.
2. **The real provider.** Its timing, its EPG and its odd answers are only known through the stand-in I built from
   measurements.
3. **Phase 7's painting.** The Home page and the Guide are the densest custom painting in the app.

## Recommendation

Use it on screen for a few days of normal watching, then continue to Phase 7 unless something feels off. Every
gate that can be checked without you is met on the final code, startup is about a quarter faster to the window
and 0.4 s faster to the first frame, and the package is about half the size. Python keeps shipping meanwhile, so
stopping here loses little.
