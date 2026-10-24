# Performance harnesses

Development-only tools (not part of the app or the installer).

| Script | Runs where | What it measures |
|---|---|---|
| `perf_harness.py out.json [--shots DIR]` | anywhere with PySide6 (offscreen) | Real `MainWindow` with mpv stubbed and a fake provider: 15k live channels, 6k movies, 2.5k series, logos and posters from a local HTTP server. Times hot paths and `grab()` paint costs. Reports `slot_exceptions` and `qt_warnings`. |
| `prof_gui.py out.json` | anywhere with PySide6 (offscreen) | Same, with images disabled, plus cProfile dumps `prof_*.txt` of the main paths (clean GUI-thread profiles). |
| `gpu_bench.py out.json [--secs 12] [--shot f.png]` | Windows PC with the GPU and `libmpv-2.dll` in the repo root | Real `MainWindow` + libmpv playing a local 4K test stream from a throttled local HTTP server (fake provider, never the real account). Reports first-frame / zap latency, dropped / delayed / mistimed frames, `frameSwapped` intervals, paintGL ms/s, GUI event-loop lag (idle / scrolling / OSD visible) and per-widget paint rates with the OSD up. Opens a visible window for ~40 s. |

All three point `APPDATA` / `LOCALAPPDATA` at a fresh temp dir, so the real profile is never read or
written. On first run, `config.migrate_legacy_data()` may copy old dev files from `iptv_player/` into that
temp dir; delete `%TEMP%\iptv_perf_*` / `iptv_gpu_*` afterwards.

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
| `current_offscreen.json` | offscreen, current tree |
| `gpu_after_render_fix.json` | GPU, after the render fix only |
| `gpu_current.json` | GPU, after the shared theme fixes (LiveDot + shadow underlay) |
