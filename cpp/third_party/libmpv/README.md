# libmpv

Two builds of `libmpv-2.dll`, each zipped alone. `tools/fetch_deps.py` checks both archives and DLLs by
SHA-256 and extracts them.

| Archive | What | Extracted to | `libmpv-2.dll` SHA-256 |
|---|---|---|---|
| `libmpv-2-small-858e0e5087-1.zip` | Our own LGPL build, 17.8 MB. **The one the package ships**, and what benches and tests load by default. | `deps/libmpv` | `a86be4e30ba5192107ca7342944dd2426eda53bb9ee03d8b92c1f659dc7def37` |
| `libmpv-2-lgpl-20261104-git-858e0e5087.zip` | The stock LGPL build, 102.1 MB. The fallback: `python tools/package.py --stock-libmpv` ships it instead. | `deps/libmpv-stock` | `d1b28a7ee8080537bb95ccf9ff63594faa8960e29a178c0c8c11ace67d1b3d64` |

If a channel plays with the stock DLL and not the small one, that's a codec or format the small one left
out: package with `--stock-libmpv` meanwhile, and add it to `tools/libmpv/build.sh`.

## The small build

Built by `tools/libmpv` from these sources, every one pinned in `tools/libmpv/fetch_sources.py`:

| Source | Version | Pinned by |
|---|---|---|
| mpv | commit `858e0e50872b163a6fdf7a5477cd6d282d4d5f6f` (0.41.0-1446), the stock DLL's | archive SHA-256 `1b83a899...9036` |
| FFmpeg | commit `5048d707a3d57aaf91579116dbe64585a9715cd8` (N-128416), the stock DLL's | archive SHA-256 `210c3404...8d7f` |
| libplacebo | tag `v7.387.0`, the stock DLL's | commit `275f7dea27924cdd34ab2e6c20e448b6bc4fab65` |
| libass | 0.17.5 | archive SHA-256 `2dca25c0...4acc` |
| HarfBuzz | 15.0.0 | archive SHA-256 `968536e9...44df` |
| FriBidi | 1.0.17 | archive SHA-256 `6949dcde...ada2` |
| FreeType | 2.14.3 | archive SHA-256 `36bc4f1c...85f5` |
| nv-codec-headers | 13.1.15.0 | archive SHA-256 `52532cea...1ad0` |

The compiler and the static zlib, libiconv, GCC and mingw-w64 runtimes come from MSYS2's UCRT64 packages
(`tools/libmpv/fetch_toolchain.py`), whose versions follow MSYS2 and aren't pinned. The DLL above used GCC
16.2.0, mingw-w64 14.0.0.r598, zlib 1.3.2 and libiconv 1.19.1. mpv's build file gets one patch,
`tools/libmpv/patches/mpv-d3d-hwaccel-without-d3d11.patch`; no source file is changed.

What it keeps: H.264, HEVC and MPEG-2 video; AAC, MP3, AC-3, E-AC-3 and MP2 audio; EIA-608, DVB, WebVTT,
SubRip, mov_text and ASS subtitles; MPEG-TS, HLS, MP4, Matroska, FLV and MPEG-PS over HTTP and HTTPS
(Windows' own TLS); nvdec, D3D11VA and DXVA2 decoding into the app's OpenGL video. What it drops: Vulkan,
Direct3D 11 output, Lua and JavaScript, discs, archives, VapourSynth, colour management, every encoder and
muxer. `build.sh` has the exact lists and why. `tests/compat/decode_checks.py` plays every kept format on
both DLLs and compares them.

Rebuild it (about ten minutes; nothing is a system install, everything lands in `cpp/deps`):

```bash
python tools/libmpv/fetch_toolchain.py
```

```bash
python tools/libmpv/build_libmpv.py
```

```bash
python tests/compat/decode_checks.py
```

The result is `deps/libmpv-build/out/libmpv-2.dll`, with the linker's map in `deps/libmpv-build/mpv`.
A rebuild won't be byte-identical to the DLL here, as MSYS2's packages move on; zip it into a new
`libmpv-2-small-<mpv commit>-<n>.zip` and pin its hashes in `fetch_deps.py`.

## The stock build

Built by [zhongfly/mpv-winbuild](https://github.com/zhongfly/mpv-winbuild) with `-Dgpl=false`:
`mpv-dev-lgpl-x86_64-20261104-git-858e0e5087.7z`, mpv commit `858e0e5087`. Repacked as a zip of only the
DLL, because that project keeps builds for a limited time and the original archive needs a 7-Zip binary
to read. Its upstream README, in a 2024 copy, doesn't guarantee that every incompatible package was removed
from the LGPL build, so it gets legal review with the rest of the licence work.

The headers for both are in `third_party/mpv`.
