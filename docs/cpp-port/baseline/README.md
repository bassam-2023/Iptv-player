# Port baseline

What the C++ port is measured against. Recorded 2026-11-05 on the 360 Hz dev PC (7800X3D, RTX 4070
SUPER), hidden and muted, against the local stand-in or a local file. Nothing here used the real
provider. The Python package was built with PyInstaller from `636bbe7`. Later commits up to the
`port-baseline` tag change only tools and docs, not the app.

Compare builds only within one bench round: a busy PC has slowed every build by about 30%. These
numbers are the reference for "no worse", and the startup gates are re-checked against a fresh Python
run in the same round.

## Results

| Check | Python | Gate for the port | File |
|---|---|---|---|
| Window appears | 894 ms, 888 ms (two rounds of 10) | 0.75 s or less | `results/startup_python_*.json` |
| First video frame | 1623 ms, 1615 ms | 1.45 s or less | same |
| Package on disk | 264.9 MB, 104.1 MB zipped | 150 MB or less | |
| Channel switch, stand-in | 538 ms first frame, 532 ms moving (median of 12), 0 failed, 0 stalls | no worse | `results/live_zap_local.json` |
| Channel list scrolling | 358.6 FPS warm, 357.5 cold, 0 mpv drops | 355 FPS or more, 0 drops | `results/scroll_bench.json` |
| Category grid scrolling | 349.2 FPS | 345 FPS or more | same |
| `scroll_check` | ALL OK | ALL OK | `results/scroll_check.txt` |
| 4K HEVC Main10 PQ on nvdec | 0 dropped, 0 delayed, 0 mistimed, 0.55 ms `paintGL` | same | `results/gpu_bench.json` |
| `osd_full_area_repaints_per_s` | 0 | 0 | same |
| Golden screenshots | 51 states | no unexplained differences | `golden/` |

The C++ test, in the same round: window 658 ms and 674 ms, first frame 1373 ms and 1389 ms, package
139.1 MB (`results/startup_cpp_test_*.json`). Before the motion merge, an earlier round measured Python
at 858 and 1587 ms and the unchanged C++ test at 643 and 1358 ms. This round runs about 20 ms slower on
the C++ test too, so the merge added about 10 ms at most.

`results/scroll_bench.json` also holds Home, rails, Favorites, Search, Guide and every animation.
`results/scroll_bench_busy_thread.json` is the same with one busy Python thread, and
`results/scroll_bench_short_window.json` is Home in a 1920x640 window, where it has room to scroll.

## What these numbers don't cover

- **Channel switching on the real provider** isn't re-measured: the account allows one connection, so
  that needs an OK. The last real figure is about 1.0 s, from 2026-11-02. The stand-in's delays are
  fixed, so its number shows what the app adds and not what a real channel takes.
- **Memory in a soak** has no baseline yet. Phase 3 adds one on the stand-in.

## Golden screenshots

`golden/` is `tools/perf/motion_shots.py`: the window's whole backing store in 51 states, on a frozen
clock, with no video. Compare with `motion_shots.py --compare`.

Two runs of the same tree differ slightly in 2 of the 51 states
(`results/motion_shots_stable.txt`), so that much is noise and not a regression:
`favorites_scrolled` by 12 pixels and `rail_moved_then_page_scrolled` by 10 pixels, at most 2 levels
out of 255 in any channel.

## Qt version

Qt 6.11.1, the version PySide6 ships, so these screenshots stay valid for the port. `aqt` 3.3.0 can't
read 6.11's package list, because Qt moved it to one folder per compiler. The official packages
download directly from
`download.qt.io/online/qtsdkrepository/windows_x86/desktop/qt6_6111/qt6_6111_msvc2022_64`, build
`6.11.1-0-202605090529`:

| Package | SHA-256 |
|---|---|
| qtbase | `7f97edc3937fec7383eb865e010ed5128155bf9c80a563abca450860f3e9bef5` |
| qtsvg | `1d75ccf1f1a8fc78612c2c78bc2448f8f68949096d38ff9afe21980e0cb3d9b5` |
| qtimageformats | `8ba70600a3343fa0f1101fd304be32a58c3fe85fc6c6b316115e9d03a1be560a` |

The C++ test builds and links against them. Text rendering between PySide6's Qt and this build hasn't
been compared yet, because no ported page exists to compare. The first one is the real test.

The Python package bundles the GPL `libmpv-2.dll`, SHA-256
`5c876d79e070529128331591b48f87846fb30557f19c11280df9c6ee9b6dbafa`.

## Rebuilding this

```bash
python -m PyInstaller --noconfirm --clean --workpath perf_out/port_baseline/work --distpath perf_out/port_baseline/dist build/iptv_player.spec
```

```bash
python tools/perf/exe_startup.py perf_out/port_baseline/dist/IPTVPlayer/IPTVPlayer.exe out.json --local --runs 10
```

```bash
python tools/perf/live_zap.py out.json --local --modes current --rounds 3 --dwell 5
```

```bash
python tools/perf/scroll_bench.py out.json
```

```bash
python tools/perf/gpu_bench.py out.json
```

```bash
python tools/perf/scroll_check.py
```

```bash
python tools/perf/motion_shots.py shots_dir
```

`gpu_bench` needs `tools/perf/media/test4k_pq.ts`, which `tools/perf/README.md` shows how to make.

`exe_startup` starts the real exe with the app's real single-instance key, so close the app first or
its "already running" dialog appears on screen.
