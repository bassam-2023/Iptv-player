# Checkpoint 1: pace and stability

Written 2026-11-05, at the end of Phase 3. The plan stops here for a decision: continue, or stop with
Python still shipping and little lost.

Everything below was measured hidden and muted, on the local stand-in or a local file. The C++ build
has never played on the real provider and has never been on a screen.

## Results against the gates

The C++ and Python numbers are from the same bench round.

| Check | Python | C++ so far | Gate | |
|---|---|---|---|---|
| Window appears | 0.87 s, 0.89 s | 0.65 s, 0.65 s | 0.75 s or less | met |
| First video frame | 1.60 s, 1.63 s | 1.19 s, 1.20 s | 1.45 s or less | met |
| Package, stock LGPL libmpv | 264.9 MB | 137.8 MB | 150 MB or less | met |
| Channel switch, stand-in | 554 ms, 564 ms | 512 ms, 516 ms | no worse | met |
| 4K HEVC on nvdec | 0 dropped, delayed or mistimed | 0 dropped, delayed or mistimed | same | met |
| Watchdog, 69 scripted scenarios | reference | identical, tick by tick | matches | met |
| Watchdog, 7 failure modes on real streams | reference | same signals, same reason shown | matches | met |
| Memory, 30 min, 60 switches | not measured | 794 MB to 797 MB | flat | met |

**These flatter the port.** It's still the scaffold, with no custom painting, delegates, overlays, EPG or
frame clock. Those add to the window time, and each has its own gate later, so the startup lead will shrink.
Scrolling, `scroll_check`, overlay repaints and the golden screenshots can't be checked until Phases 4 to 7.

The file's numbers: `checkpoint-1/`.

## Why the first frame is about 400 ms ahead

About 200 ms of it was there in the test app: less startup work. The other 200 ms came from Phase 3, when
the GUI thread stopped waiting for mpv. libmpv's video output waits for the render thread, and a blocking
property read there likely held that up. This cause fits the numbers, but I haven't proven it directly.

If you stop the port, the same change could speed up Python, at the cost of reworking its property reads.

## Pace

| | Python lines | C++ lines | C++ per Python line |
|---|---|---|---|
| Phase 2: core | 2,053 | 3,037 | 1.48 |
| Phase 3: player | 1,408 | 1,657 | 1.18 |
| Together | 3,461 | 4,694 | 1.36 |

That's below the plan's estimate of 1.5 to 2 times. Tests and benches added another 3,206 lines.

Phases 1 to 3 took about 1.5 hours of working time, not counting the 37 minutes spent waiting on soaks.
That's about 40 Python lines a minute, including verification.

**18,300 Python lines remain.** At the same pace that would be about 8 hours, but I don't expect to hold
that pace: this stretch was logic I could check automatically against Python. What's left is painting and
motion, which must match screenshots and hold 355 FPS or more, and every failure there needs its own
investigation. My estimate is 2 to 3 times slower, so **15 to 25 hours of working time**, plus your time on
screen at Checkpoint 2 and in the beta. That range is a judgment and not a measurement. Phase 4 will give the
first measured UI pace.

## Stability

- **Memory bugs:** AddressSanitizer reported none, on the full test suite and on real video through rapid
  switches, window rebuilds, minimizing and a lost GL context. Those runs are short, and libmpv itself isn't
  instrumented.
- **Bugs found by these checks, all fixed:**
  - Chained `QString::arg` corrupted stream URLs for passwords with `%2`-style escapes.
  - "Started" fired up to 50 ms before the first frame.
  - WinHTTP ignored environment proxies, and took up to 90 s to time out waiting for headers.
- **Handles grow by about 1.7 per load, in Python too:** C++ with either libmpv build and Python all match, so
  it isn't the port's code, and the likely source is libmpv or the GPU driver. A thousand channel switches
  cost about 2,000 handles. Look again when Phase 8 builds a custom libmpv.
- **Soak length:** 30 minutes isn't the long soak a player deserves. A multi-hour run belongs before Checkpoint 2.

## Not done, and why

| What | Blocked on |
|---|---|
| CI has never run | Pushing `cpp-port`, and knowing your Windows runner minutes. The workflow only starts by hand, so a push alone spends none. |
| Installer upgrade from 2.0.0 (Phase 1's finish line) | Windows Sandbox. The test script is ready. The installer only has been compiled. |
| Update feed, licence, code signing | Your three decisions from Phase 0 |
| Real-provider test | Your OK. It would also check the new User-Agent: Python's never took effect, so it really sends `python-requests`, and the port sends the browser-style one it meant to. |
| System proxy path | Testing it means changing Windows settings. Environment proxies are tested. |
| Licence notices shown in the app | The Settings page, in Phase 7. They ship in the installer already. |

## Risks that remain

1. **Smoothness.** Nothing here tests the 360 Hz work. Porting the frame clock and `FastList` in Phase 4 is the
   first real evidence, and that phase's gate (355 FPS on a test list) comes early on purpose.
2. **Pixel matching.** Text rendering between PySide6's Qt and the port's Qt 6.11.1 hasn't been compared yet.
3. **The real provider.** All of this is on a stand-in, whose delays and behaviour I wrote from measurements.

## Recommendation

Continue to Phase 4. Every gate that can be checked so far is met, the goal (small, fast to start, harder to
recover) is on track, and Phase 4 tests the biggest remaining risk early, at about a third of the remaining
cost of finding out late. Python keeps shipping meanwhile, so stopping at Phase 4's gate would lose little.
