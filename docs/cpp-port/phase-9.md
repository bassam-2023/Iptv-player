# Phase 9: the beta, ready for you

Written 2026-11-12. The port is finished as far as it can go without you. Every page is C++, the package is
54.8 MB against Python's 264.9 MB, and the window appears in half a second. What's left is using it, and
five decisions that are yours. Python is still the version that ships.

Nothing here has been on a screen, on your account or on GitHub. `cpp-port` is local only.

## What changed for the beta

- **A normal start is the normal app.** Started by you, it signs in to your playlist and plays sound as your
  settings say; `--real-provider` is no longer needed and does nothing. A hidden test run always refuses any
  server but the stand-in on this PC and is always muted, whatever it's started with, and the test programs
  never allow a real server at all. `shell_checks.py` checks both sides.
- **Licences.** The installer adds a Start-menu shortcut to the `licenses` folder. There's no page for them
  in the app, because the port adds no screen Python lacks; whether one is needed is part of the licence
  review.
- **Your checklist.** [beta-checklist.md](beta-checklist.md): 55 things only a screen, speakers and your real
  account can show, how to run the beta, how to go back to Python, and what to do if a channel won't play.

## The final build against the gates

Same rounds, local stand-in, hidden and muted.

| Check | Python | C++ | Gate | |
|---|---|---|---|---|
| Window appears | 0.90 s, 0.88 s | 0.49 s, 0.50 s | 0.75 s or less | met |
| First video frame | 1.62 s, 1.60 s | 1.02 s, 1.03 s | 1.45 s or less | met |
| Package on disk | 264.9 MB | 54.8 MB, 52 files | 150 MB or less | met |
| Installer | | 17.5 MB | | |
| Channel switch | 628 ms, 631 ms | 567 ms, 567 ms, none failed | no worse | met |
| Channel list scrolling, 3 rounds | | 359.4 to 359.6 FPS, 0 drops | 355 FPS | met |
| The Guide, rows seen for the first time | 338.7 to 339.7 FPS | 357.9 to 358.1 FPS | no worse | met |
| Every other scroll and animation, 3 rounds | reference | no worse in any round | no worse | met |
| 4K HEVC playback | | 0 dropped, delayed or mistimed | same | met |
| Overlay repaints over video | 0 | 0 | 0 | met |
| Pictures of all 51 states | reference | 50 identical, 1 within noise | identical | met |
| Sign-in, 39 cases | reference | 39 the same | the same | met |

Also passing: the unit tests, the two-way file tests on a copy of your profile (1 playlist, 3 favorites, 12
history rows, the real one untouched), the resume, shell, widget, request and codec checks, and
AddressSanitizer on the tests, the sign-in cases and every photographed state, with nothing found.

## What only you can do

In the order I'd do them.

1. **Use it.** Close Python, start `cpp\dist\IPTVPlayer\IPTVPlayer.exe`, and go through
   [beta-checklist.md](beta-checklist.md). Smoothness on the 360 Hz screen, sound and your real channels
   have never been checked by anything but you.
2. **Decide where the public update feed lives.** The updater still points at the private repo, which
   answers 404, so installed copies never see an update. I'd create a public, releases-only repo.
3. **Turn on Windows Sandbox**, if you want the installer tested before it touches your PC: the upgrade from
   2.0.0 in place, and an update installing from the feed. The scripts are in `cpp/tools/`.
4. **Say whether to push `cpp-port`.** CI has never run, because it needs the push.
5. **The licence and code signing.** Replace the MIT `LICENSE` with your terms and get legal advice on it and
   on the LGPL notices in `cpp/notices/`, which now cover our own libmpv build. Unsigned installers get a
   SmartScreen warning.

After you've used it daily without a blocking bug (the plan suggests two weeks): publish 3.0.0, run the
installer, and move Python to an archive branch.

## Known and not fixed

- **A channel with AAC-in-LATM audio plays without sound**, in Python too. One of the app's own mpv options
  causes it. Fixing it changes how every channel opens, so it needs a test on real channels first.
- **On HLS the small libmpv opens a connection for each segment**, one after another. Python's reuses some.
  Your provider serves `.ts`; this only touches the HLS fallback.
- **Not run on AMD or Intel graphics**, on an HTTPS provider, or with DVB subtitles. See
  [phase-8.md](phase-8.md).

The numbers: `phase-9/`.
