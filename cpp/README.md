# IPTV Player (C++)

The app: Qt 6.11.1 Widgets and libmpv, Windows only. It replaced the Python app of versions up to 2.x
(git tag `python-final`), file for file, and reads the same `%APPDATA%\IPTVPlayer` folder. How it got
here, with the plan and its gates, is in [docs/cpp-port](../docs/cpp-port/PLAN.md).

Started normally, it is the normal app: it signs in to your provider and plays sound as your settings
say. A hidden run (`IPTV_PERF_HIDDEN=1`, which every script here sets) is a test: it refuses any host but
127.0.0.1 and localhost and is always muted, whatever its arguments. `iptv_tests` and `iptv_bench` refuse the
same hosts on their own, because only the app's `main()` allows a real provider. An account allows one
connection, so no test reaches one. `--real-provider` is still accepted and does nothing. To try a build,
use the portable `dist\IPTVPlayer\IPTVPlayer.exe`: [docs/cpp-port/beta-checklist.md](../docs/cpp-port/beta-checklist.md)
says how.

| Target | What |
|---|---|
| `iptv_core` | config, provider client, background work, logging, crash handling |
| `iptv_player` | libmpv, the controller, the watchdog, the GL widget |
| `iptv_ui` | the windows and every page |
| `IPTVPlayer` | the exe |
| `iptv_tests`, `iptv_bench` | never shipped |

## Commands

Needs Visual Studio 2022 and `pip install py7zr`. Nothing here is a system install: `cpp/deps` holds Qt
6.11.1, libmpv and Inno Setup, each checked against a pinned SHA-256. libmpv comes in two builds from
`third_party/libmpv`: our own small one in `deps/libmpv`, which benches, tests and the package use, and the
stock one in `deps/libmpv-stock`, the fallback. A bench loads another with `IPTV_LIBMPV=<path to the DLL>`.

```bash
python tools/fetch_deps.py
```

```bash
build.bat
```

Tests are hidden and never show a window:

```bash
build\iptv_tests.exe
```

## The checks

Each of these runs hidden and muted against `tests/compat/local_provider.py`, a stand-in panel on 127.0.0.1.
Many compare with **references** in `tests/reference/`, recorded from the Python app before it was removed
and each checked against it at the time, so the checks keep their teeth without it:

| Check | Compares with |
|---|---|
| `app_shots.py` | `reference/app_shots`: the real window in 44 states, pixel by pixel, in the Ambient look (recorded from this app, not the Python one). Identical, except up to 2 levels out of 255 in `favorites_scrolled`, `home_scrolled` and `rail_moved_then_page_scrolled`, which can differ that much between two runs of the same code |
| `widget_shots.py` | `reference/widget_shots`: 22 widget scenes in the Ambient look (recorded from this app), within 2 levels |
| `signin_flows.py` | `reference/signin_flows`: 39 startup scenarios, every dialog state, the files left and what the window was told |
| `two_way.py build\iptv_tests.exe` | `reference/two_way`: the files the Python app wrote and read, byte for byte, and its client's reading of odd panel answers. `--real-profile` adds a read-only pass over a copy of your real profile, with no network |
| `player_checks.py watchdog` | `reference/watchdog.json`: the watchdog's signals and message in 7 failure modes |
| `player_checks.py zap` | limits from the Python app's Phase 9 numbers (`reference/zap_python_phase9.json`) |
| `scroll_gate.py 3 --app --pages` | 355 FPS and 0 drops for the channel list, 345 for the category grid; every other scene a floor from `reference/scroll_python.json` |
| `tools/exe_startup.py --gate` | window in 0.75 s, first frame in 1.45 s |

Profile folders the checks start from are committed too (`reference/local_profile.json` and the like):
`tests/compat/profile_files.py` writes them, protecting each password afresh with DPAPI for whoever runs
the check. The fixtures in `tests/fixtures/` and the tables `src/ui/theme_qss_template.inc`,
`svg_icons_table.inc` and `casefold_table.inc` were generated from the Python app; they are now
maintained by hand, and the tests hold the C++ code to them.

```bash
python tests\compat\two_way.py build\iptv_tests.exe --real-profile
python tests\compat\signin_flows.py
python tests\compat\widget_shots.py
python tests\compat\app_shots.py
python tests\compat\resume_checks.py
python tests\compat\shell_checks.py
```

`iptv_bench compare REF NEW` is the pixel comparison the picture checks use.

The player on real streams, against the stand-in and a local 4K file:

```bash
python tests\compat\player_checks.py watchdog
python tests\compat\player_checks.py gpu
python tests\compat\player_checks.py survives
python tests\compat\player_checks.py zap
python tests\compat\player_checks.py osd
python tests\compat\player_checks.py soak 30
```

Scrolling, alone on the PC (it refuses to run beside another bench):

```bash
python tests\compat\scroll_gate.py 3 --app --pages
```

**Test media** is never committed. `local_provider.py` makes the 1080p stream with `ffmpeg` from PATH on
first use. The 4K HEVC file `test4k_pq.ts` (gpu, osd and the codec checks) can't be made here: put it in
`tests/media/`, or point `IPTV_MEDIA_DIR` at a folder that has it. The old location, `tools/perf/media/`
at the repo root (or in the main checkout, from a worktree), is still searched.

Our libmpv against the stock one, every kept codec and format on local test streams
(`tools/libmpv/fetch_media_tool.py` first). Rebuilding the small libmpv is in
[third_party/libmpv](third_party/libmpv/README.md). What a provider sees from each DLL is
`request_checks.py`:

```bash
python tests\compat\decode_checks.py
python tests\compat\request_checks.py --control
```

AddressSanitizer build of the tests:

```bash
build.bat asan
```

Package and installer:

```bash
python tools/package.py
```

The same with the stock libmpv, if a channel won't play with the small one:

```bash
python tools/package.py --stock-libmpv
```

```bash
deps\innosetup\tools\ISCC.exe installer.iss
```

Startup timing, against the gates:

```bash
python tools\exe_startup.py dist\IPTVPlayer\IPTVPlayer.exe out.json --runs 10 --gate
```

Close the app first: a run shares its single-instance key, and a hidden run then exits quietly with
numbers far too low.

Two startup speed-ups are on by default and can be turned off for the beta, if one causes trouble:
`IPTV_EARLY_WINDOW=0` stops the window showing before the sign-in answers, and `IPTV_GL_PRELOAD=0` stops
the OpenGL driver loading on a side thread while Qt starts.

## Licences

Qt and libmpv must stay replaceable by the user: Qt is linked dynamically and libmpv is loaded at
runtime. The libmpv we ship is our own build, so `notices/THIRD_PARTY_NOTICES.txt` names everything linked
into it with its licence (mpv, FFmpeg, libplacebo, FriBidi and libiconv under the LGPL 2.1 or later;
libass, FreeType, HarfBuzz, zlib, nv-codec-headers, and the GCC and mingw-w64 runtimes under their own),
and says where the exact sources and build scripts are: `tools/libmpv` and the URLs it pins. Each licence
text is in `notices/`, taken from the source tree or MSYS2's package. `notices/` ships as `licenses\` in the
package and the install folder, and the installer adds a "Licenses" shortcut to the Start menu that opens it.
There is no page for them in the app. Whether the app must show a notice itself is part of the licence
review.
