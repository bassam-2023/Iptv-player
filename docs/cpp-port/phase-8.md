# Phase 8: Size and startup

Written 2026-11-11. The app now ships its own small libmpv, shows its window before the sign-in answers, and
loads the graphics driver while Qt starts. Python is still the version that ships.

Everything below was measured hidden and muted, on the local stand-in or local test files, with the numbers
of each comparison from the same bench round. Nothing here has been on a screen or on your account.

## Results against the gates

| Check | Python | C++ before | C++ now | Gate | |
|---|---|---|---|---|---|
| Window appears | 0.88 s, 1.06 s | 0.64 s | 0.49 s, 0.52 s | 0.75 s or less | met |
| First video frame | 1.62 s, 1.79 s | 1.14 s | 1.04 s, 1.06 s | 1.45 s or less | met |
| Package on disk | 264.9 MB | 139.1 MB | 54.8 MB | 150 MB or less | met |
| Package zipped | 104.1 MB | 57.2 MB | 21.7 MB | | |
| Installer | | 43.7 MB | 17.5 MB | | |
| 4K HEVC playback | | 0 dropped | 0 dropped, delayed or mistimed | same | met |
| Channel list, 3 rounds | 358.6 FPS | 359.5 to 359.7 | 359.6 FPS, 0 drops | 355 FPS | met |
| Every scroll scene and animation, 3 rounds | reference | no worse | no worse | no worse | met |
| Pictures of all 51 states | reference | 50 identical | 50 identical, 1 within noise | identical | met |
| Memory in a 20-minute soak | | flat | flat, 712.8 to 713.9 MB | flat | met |

"C++ before" is Phase 7. Python's two startup numbers are the two rounds; its second was noisy (0.92 to
1.18 s). Phase 7 gave the installer as 41.6 MB, which was in MiB: it was 43.7 MB.

## The small libmpv

`libmpv-2.dll` went from 102.1 MB to 17.8 MB. It is the same mpv (858e0e5087) and FFmpeg (5048d707a) as
the stock build, compiled LGPL with only what the app uses.

| | Kept | Why |
|---|---|---|
| Video | H.264, HEVC, MPEG-2 | Your log since September: 110 H.264 and 52 HEVC loads. MPEG-2 for older broadcast channels |
| Audio | AAC, MP3, AC-3, E-AC-3, MP2 | Your log: AAC on every load but one MP3. The rest are broadcast audio |
| Subtitles | EIA-608 captions, DVB, WebVTT, SubRip, ASS, mov_text | Your log shows EIA-608 on two streams |
| Formats | MPEG-TS, HLS, MP4, Matroska, FLV, MPEG-PS | TS and HLS are what the provider serves |
| Network | HTTP, and HTTPS through Windows' own TLS | |
| Hardware decoding | nvdec, D3D11VA, DXVA2 | Every load in your log used nvdec. The others are for AMD and Intel |

Dropped: Vulkan, Direct3D 11 output and its shader compilers, Lua and JavaScript scripts, Blu-ray, DVD,
archives, colour management, every encoder, and 502 of the stock build's 514 decoders (VP9, AV1, MPEG-4
part 2, VC-1, Opus, FLAC and others). A stream in a dropped codec ends in "The stream contained no playable
audio or video."

**How it was checked.** `cpp/tests/compat/decode_checks.py` makes 28 test streams and plays each on both
DLLs across the hardware-decode settings: 78 runs match, 2 fail the same way on both, 0 differ. It covers
H.264 progressive and interlaced, HEVC 8-bit and 10-bit 4K, MPEG-2, the five audio codecs, HLS with TS
segments, with MP4 segments and encrypted, HTTPS, and five subtitle formats.

**The fallback.** The stock DLL stays in the repo. `python tools/package.py --stock-libmpv` builds a package
with it, for the day a channel won't play on the small one.

**Where it comes from.** `cpp/tools/libmpv/` holds the pinned sources, a portable toolchain and the build.
`cpp/notices/` names every library now inside the DLL, with its licence text. That list gets legal review
with the rest of the licence work.

Startup didn't change with the DLL's size: the two load within 7 ms of each other.

## Startup

Each change was measured on and off inside the same round, on the packaged app.

| Change | Window | First frame | |
|---|---|---|---|
| Show the window before the sign-in answers | 646 to 534 ms | 102 ms sooner | kept |
| Load the graphics driver while Qt starts | 534 to 480 ms | 55 ms sooner | kept |
| Build hidden pages on first use | | | rejected: those pages cost 13.6 ms together |

**The window before the sign-in answer.** The window shows as soon as it's built, with the "Connecting"
splash above it, and the last channel waits for the answer. The gain grows with a slower server: 259 ms at
350 ms, 516 ms at 600 ms. If the sign-in fails, the window hides before the dialog appears, so it's never
usable behind one. `signin_flows.py` checks that on every outcome: 39 of 39, the same end states as Python.
One side effect: on a wrong password, the first category's channel list may be asked for with the bad login
before the dialog. No stream is asked for.

Both changes have a switch for the beta, on by default: `IPTV_EARLY_WINDOW=0` and `IPTV_GL_PRELOAD=0`.

Where the time went before these two changes, in ms: Qt, config and theme 41; the window's construction 96;
waiting for the sign-in answer 110; the first show 357, of which 279 was the graphics driver setting up the
first context; then the stand-in's own 450 ms before the first byte of video. The two changes take the wait
and about 80 ms of the driver's time out of the path to the window.

## Bugs these checks found

- **libmpv started yt-dlp after every failed load.** A libmpv with Lua runs a built-in script that starts
  `yt-dlp.exe` when a load fails, if one is installed, and yt-dlp then requests the stream itself: about
  1.9 s more per failed load, and a second connection on an account that allows one. Your log shows it 14
  times. Fixed in both builds (9905748 on `cpp-port`; a3f88ec on `live-only` for the Python app you use).
  `request_checks.py` proves it: a failed load with two retries is exactly three requests on every DLL, and
  six or seven with the fix taken out.
- **A channel with AAC-in-LATM audio plays without sound, in both builds and in Python.** One of the app's
  own mpv options (`demuxer-lavf-probe-info=nostreams`) causes it; the stock DLL plays it with the option at
  its default. Not fixed: it changes how every channel opens, so it needs its own test on real channels.

## One failure that wasn't the app

The channel-switch bench failed once: a switch showed no frame for 25 s. It didn't happen again in 1,308
further switches across three builds, including under full CPU load. Windows' event log has one entry in
that minute: the Windows Audio service hung and was restarted. mpv waits for audio before it shows the
first frame, so that is the likely cause, though it can't be proven after the fact. The bench now keeps its
logs, so the next one can be.

That bench's speed limit was also tighter than its own noise. A switch takes about 505 ms or about 567 ms,
and anything else on the PC moves a whole round to the slower one. The limit was Python's time plus 5%; it
is now plus 5% and 60 ms. The old limit failed 4 of 10 rounds where nothing was wrong.

## What a provider sees

All three DLLs send the same User-Agent, Accept, Range and Icy-MetaData headers, and all follow a redirect
to another host.

| | Python's DLL | Stock DLL | Small DLL |
|---|---|---|---|
| HTTP client | FFmpeg | libcurl | FFmpeg |
| Connection header | close | none | close |
| Accept-Encoding | none | deflate, gzip, br, zstd | none |
| HLS, 5 segments | 7 requests on 4 connections | 6 on 2 | 6 on 6 |

On a live `.ts` stream the small DLL's request is the same as today's Python app's, header for header. On
HLS it opens a connection for each segment, one after another.

## Not verified

- A real provider, and anything on screen.
- AMD and Intel graphics: the graphics-driver preload and the D3D11VA and DXVA2 paths ran only on this PC's
  NVIDIA card, where D3D11VA and DXVA2 fall back to software in both DLLs.
- DVB subtitles (no test stream could be made), and EIA-608 captions carried inside H.264 as broadcast
  sends them (tested as a separate track).
- An HTTPS provider. The small DLL trusts what Windows trusts; the stock one used its own certificate list.
  Your provider is plain HTTP.

## What's left

Phase 9, the beta and the switch. Still waiting on you: where the public update feed lives, turning on
Windows Sandbox (an update installing, and the upgrade from 2.0.0), pushing `cpp-port`, the licence and code
signing.

The numbers: `phase-8/`.
