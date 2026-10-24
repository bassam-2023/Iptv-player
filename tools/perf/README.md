# Performance harnesses

Development-only tools (not part of the app or the installer).

| Script | Runs where | What it measures |
|---|---|---|
| `perf_harness.py out.json [--shots DIR]` | anywhere with PySide6 (offscreen) | Real `MainWindow` with mpv stubbed and a fake provider: 15k live channels, 6k movies, 2.5k series, logos and posters from a local HTTP server. Times hot paths and `grab()` paint costs. Also reports the image pipeline (disk-cache stats, per-phase art latency, GUI-thread disk I/O, trim calls, pool threads), the player overlays with the OSD up (per-widget paint rates, overlay-only window syncs, window syncs under a simulated 50 fps video, and `osd_video50_overlay_repaints_inside_frames_per_s` — overlay repaints issued while a video frame is pending, target 0), files written to the real profile (must be 0), `slot_exceptions` and `qt_warnings`. With `--shots`, also the movie / episode / live / PiP / fullscreen player, a long category name and a filter with no match. |
| `image_cache_check.py` | anywhere with PySide6 | Edge cases of `ui/image_cache.py` the harness can't reach (JPEG/PNG choice, original bytes kept, expiry, corrupt files, `.tmp` cleanup, size-bounded trim). Exits 1 on a failed check. |
| `prof_gui.py out.json` | anywhere with PySide6 (offscreen) | Same, with images disabled, plus cProfile dumps `prof_*.txt` of the main paths (clean GUI-thread profiles). |
| `gpu_bench.py out.json [--secs 12] [--shot f.png]` | Windows PC with the GPU and `libmpv-2.dll` in the repo root | Real `MainWindow` + libmpv playing a local 4K test stream from a throttled local HTTP server (fake provider, never the real account). Reports first-frame / zap latency, dropped / delayed / mistimed frames, `frameSwapped` intervals, paintGL ms/s, GUI event-loop lag (idle / scrolling / OSD visible) and per-widget paint rates with the OSD up. Runs ~40 s with the window hidden (opacity 0, click-through, no taskbar button) and muted; `--visible` shows it. `osd_full_area_repaints_per_s` (OSD up) must stay 0: a raster repaint of the whole video area, which happens when an overlay repaint lands inside a video frame's repaint. `osd_busy_full_area_repaints_per_s` (OSD up while the channel list scrolls) is ~14–17/s and comes from Qt itself (list repaints coinciding with video frames), whatever the overlays do; compare it between runs, it is not a gate. `window_hidden` is true only if no window of the app gained focus, no other app window became visible and the native window alpha is 0. `--size WxH` sets the window size. The app's update check is stubbed out. |

All of them point `APPDATA` / `LOCALAPPDATA` (Windows) and `XDG_CONFIG_HOME` / `XDG_STATE_HOME` (Linux)
at a fresh temp dir, so the real profile is never read or written. On first run,
`config.migrate_legacy_data()` may copy old dev files from `iptv_player/` into that temp dir; delete
`%TEMP%\iptv_perf_*` / `iptv_gpu_*` afterwards.

`perf_harness.py` environment options:

| Variable | Effect |
|---|---|
| `IPTV_PERF_DATA_DIR=<dir>` | Reuse `<dir>` instead of a fresh temp dir (refused if it is a real profile location). The image server keeps its port across runs, so a second run starts with the first run's disk image cache (`img_cache_hits`, `art_*_from_disk`). |
| `IPTV_PERF_CORRUPT=N` | Before booting, overwrite the cached files of N row logos with garbage; `img_corrupt_refetched_ok` must equal `img_corrupt_planted`. |

```
set IPTV_PERF_DATA_DIR=%TEMP%\iptv_perf_warm
python tools/perf/perf_harness.py cold.json
python tools/perf/perf_harness.py warm.json
set IPTV_PERF_CORRUPT=5
python tools/perf/perf_harness.py corrupt.json
set IPTV_PERF_CORRUPT=
```

Test media for `gpu_bench.py` (ffmpeg with NVENC). The output path `tools/perf/media/` is gitignored; set
`IPTV_TEST_MEDIA` to use another file.
```
ffmpeg -f lavfi -i "testsrc2=size=3840x2160:rate=50,format=p010le" -f lavfi -i "sine=frequency=440:sample_rate=48000" -t 40 -c:v hevc_nvenc -preset p4 -profile:v main10 -b:v 25M -g 50 -c:a aac -b:a 128k -f mpegts tmp.ts
ffmpeg -i tmp.ts -c copy -bsf:v hevc_metadata=colour_primaries=9:transfer_characteristics=16:matrix_coefficients=9 -f mpegts tools/perf/media/test4k_pq.ts
```

Reference results:

| File | Contents |
|---|---|
| `baseline_before.json` | offscreen, before the pass |
| `offscreen_pass1.json` | offscreen, Windows dev PC, end of the first pass (older harness — no image/OSD metrics) |
| `current_offscreen.json` | offscreen, Windows dev PC, after the second pass + the `_FrameSync` fix (2026-10-24) |
| `gpu_after_render_fix.json` | GPU, after the render fix only |
| `gpu_current.json` | GPU, after the second pass + the `_FrameSync` fix (2026-10-24, hidden + muted) |
| `cloud_pass2.json` | offscreen, median of 3 runs of the current harness on a Linux cloud box: before vs after the second pass (compare the two columns only) |
