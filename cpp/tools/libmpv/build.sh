#!/usr/bin/env bash
# Builds the app's own LGPL libmpv-2.dll: only the codecs, formats and video paths the app uses.
# Runs in MSYS2's UCRT64 shell from cpp/ (tools/libmpv/build_libmpv.py starts it). Everything stays in
# deps/libmpv-build; the result is deps/libmpv-build/out/libmpv-2.dll.
#
# What's in, and why (docs/cpp-port/phase-8.md has the evidence):
#   video   H.264 and HEVC (every stream in the user's logs), MPEG-2 (older broadcast channels)
#   audio   AAC (every stream but one), MP3 (one), AC-3, E-AC-3 and MP2 (broadcast audio)
#   subs    EIA-608 captions (the logs show them), DVB bitmaps, WebVTT (HLS), SubRip, mov_text
#   formats MPEG-TS and HLS over HTTP and HTTPS (Windows' own TLS), plus MP4, Matroska, FLV, MPEG-PS
#   decode  nvdec, D3D11VA and DXVA2, the hardware paths mpv can use with the app's OpenGL video
# What's out: Vulkan, Direct3D 11 output and the shader compilers it needs, Lua and JavaScript scripts,
# Blu-ray, DVD, CD, archives, VapourSynth, colour management, every encoder and muxer.
set -euo pipefail

CPP="$(pwd)"
SRC="$CPP/deps/libmpv-src"
WORK="$CPP/deps/libmpv-build"
PREFIX="$WORK/prefix"
OUT="$WORK/out"
JOBS="$(nproc)"

export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig"
export CFLAGS="-O2 -ffunction-sections -fdata-sections"
export CXXFLAGS="$CFLAGS"

mkdir -p "$WORK" "$PREFIX" "$OUT"

static_meson() {  # name, extra options...
    local name="$1"; shift
    if [ -f "$WORK/$name.done" ]; then return; fi
    rm -rf "$WORK/$name"
    meson setup "$WORK/$name" "$SRC/$name" --prefix="$PREFIX" --libdir=lib --buildtype=release \
        --default-library=static --wrap-mode=nodownload "$@"
    meson install -C "$WORK/$name"
    touch "$WORK/$name.done"
}

# NVIDIA's decode headers (header only; the driver is loaded at run time).
if [ ! -f "$WORK/nv-codec-headers.done" ]; then
    make -C "$SRC/nv-codec-headers" PREFIX="$PREFIX" install
    touch "$WORK/nv-codec-headers.done"
fi

static_meson freetype -Dbrotli=disabled -Dbzip2=disabled -Dharfbuzz=disabled -Dpng=disabled -Dzlib=internal \
    -Dtests=disabled -Dmmap=enabled
static_meson fribidi -Ddocs=false -Dbin=false -Dtests=false
static_meson harfbuzz -Dfreetype=enabled -Dglib=disabled -Dgobject=disabled -Dcairo=disabled -Dchafa=disabled \
    -Dpng=disabled -Dzlib=disabled -Dicu=disabled -Dgraphite=disabled -Dgraphite2=disabled -Dfontations=disabled \
    -Dgdi=disabled -Ddirectwrite=disabled -Dharfrust=disabled -Dkbts=disabled -Dwasm=disabled -Draster=disabled \
    -Dvector=disabled -Dgpu=disabled -Dgpu_demo=disabled -Dsubset=disabled -Dtests=disabled -Dintrospection=disabled \
    -Ddocs=disabled -Ddoc_tests=false -Dutilities=disabled -Dbenchmark=disabled
static_meson libass -Dfontconfig=disabled -Ddirectwrite=enabled -Dcoretext=disabled -Dasm=enabled \
    -Dlibunibreak=disabled -Dtest=disabled -Dcompare=disabled -Dprofile=disabled -Dfuzz=disabled -Dcheckasm=disabled
static_meson libplacebo -Dvulkan=disabled -Dopengl=enabled -Dd3d11=disabled -Dglslang=disabled -Dshaderc=disabled \
    -Dlcms=disabled -Dlibdovi=disabled -Ddemos=false -Dtests=false -Dbench=false -Dfuzz=false -Dunwind=disabled \
    -Dxxhash=disabled

# configure skips a name it doesn't know with only a warning, so the names must be FFmpeg's own: the
# mov_text decoder is "movtext", and FFmpeg 8 has no "hls" protocol (the hls demuxer does HLS).
# tests/compat/decode_checks.py checks every name here against the lists the build produced.
if [ ! -f "$WORK/ffmpeg.done" ]; then
    # The tarball has no .git, so say which commit it is, as the stock DLL does (ffbuild/version.sh).
    echo "N-128416-g5048d707a" > "$SRC/ffmpeg/FF_VERSION"
    rm -rf "$WORK/ffmpeg"; mkdir -p "$WORK/ffmpeg"; cd "$WORK/ffmpeg"
    "$SRC/ffmpeg/configure" --prefix="$PREFIX" --target-os=mingw32 --arch=x86_64 \
        --enable-static --disable-shared --pkg-config-flags=--static \
        --extra-cflags="$CFLAGS" \
        --disable-programs --disable-doc --disable-debug --disable-autodetect --disable-everything \
        --disable-avdevice --enable-avcodec --enable-avformat --enable-avfilter --enable-swresample --enable-swscale \
        --enable-w32threads --enable-zlib --enable-network --enable-schannel \
        --enable-ffnvcodec --enable-cuda --enable-nvdec --enable-d3d11va --enable-dxva2 \
        --enable-protocol=file,pipe,data,http,https,httpproxy,tcp,tls,crypto \
        --enable-demuxer=mpegts,hls,mov,matroska,flv,mpegps,mpegvideo,h264,hevc,aac,loas,ac3,eac3,mp3,webvtt,srt \
        --enable-decoder=h264,hevc,mpeg1video,mpeg2video,aac,aac_latm,ac3,eac3,mp2,mp2float,mp3,mp3float,ccaption,dvbsub,webvtt,subrip,srt,movtext,ass,ssa \
        --enable-parser=h264,hevc,mpegvideo,mpegaudio,aac,aac_latm,ac3,dvbsub \
        --enable-bsf=extract_extradata,h264_mp4toannexb,hevc_mp4toannexb,aac_adtstoasc,null \
        --enable-hwaccel=h264_nvdec,hevc_nvdec,mpeg2_nvdec,h264_d3d11va,h264_d3d11va2,hevc_d3d11va,hevc_d3d11va2,mpeg2_d3d11va,mpeg2_d3d11va2,h264_dxva2,hevc_dxva2,mpeg2_dxva2 \
        --enable-filter=buffer,buffersink,abuffer,abuffersink,format,aformat,null,anull,scale,aresample,yadif,bwdif,hflip,vflip,transpose
    make -j"$JOBS"
    make install
    cd "$CPP"
    touch "$WORK/ffmpeg.done"
fi

# The tarball has no .git, so say which commit it is, as the stock DLL does.
echo "0.41.0-1446-g858e0e508" > "$SRC/mpv/MPV_VERSION"

# patches/mpv-d3d-hwaccel-without-d3d11.patch fills a gap upstream: d3d-hwaccel always compiles
# video/filter/vf_d3d11vpp.c, which calls two functions from video/out/gpu/d3d11_helpers.c, but meson.build
# compiles that file only with d3d11, ANGLE or Vulkan, all off here, so the DLL wouldn't link. The same block
# runs the 'dxgi-debug-d3d11' check; without it HAVE_DXGI_DEBUG_D3D11 is never defined, d3d11_helpers.h
# defines the GUID itself, and that clashes with MSYS2's d3d11sdklayers.h. The patch adds the file and the
# check when d3d-hwaccel is on and nothing else did. Applied once: a tree that has it already is left alone,
# and one it doesn't apply to stops the build.
PATCH="$CPP/tools/libmpv/patches/mpv-d3d-hwaccel-without-d3d11.patch"
if patch -d "$SRC/mpv" -p1 -R --dry-run --fuzz=0 -f -s < "$PATCH" > /dev/null 2>&1; then
    echo "mpv patch already applied: $(basename "$PATCH")"
elif patch -d "$SRC/mpv" -p1 --dry-run --fuzz=0 -f -s < "$PATCH"; then
    patch -d "$SRC/mpv" -p1 --fuzz=0 -f --no-backup-if-mismatch < "$PATCH"
else
    echo "mpv patch does not apply: $PATCH" >&2
    exit 1
fi

# -l:libstdc++.a: libplacebo has a little C++ (std::to_chars/from_chars in convert.cc) but its .pc doesn't say
# so, and mpv links with the C driver. The static archive keeps libstdc++-6.dll out of the imports, and
# -l:libwinpthread.a does the same for libwinpthread-1.dll, which static libstdc++ would otherwise pull in.
# The link runs inside --start-group, so where they sit on the line doesn't matter.
#
# -Map: the linker's map of the DLL, kept beside it, says which library each byte came from.
# --strip-all: -Dstrip=true strips only at `meson install`, and the DLL is copied from the build folder,
# so without it the DLL carried its whole symbol table (88,000 symbols, 5.5 MB) that nothing reads.
MPVB="$(cygpath -m "$WORK/mpv")"
rm -rf "$WORK/mpv"
meson setup "$WORK/mpv" "$SRC/mpv" --prefix="$PREFIX" --libdir=lib --buildtype=release --wrap-mode=nodownload \
    --default-library=shared -Dprefer_static=true -Dstrip=true \
    -Dc_args="$CFLAGS" \
    -Dc_link_args="-static-libgcc -Wl,--gc-sections -l:libstdc++.a -l:libwinpthread.a -Wl,--strip-all -Wl,-Map=$MPVB/libmpv-2.map" \
    -Dgpl=false -Dcplayer=false -Dlibmpv=true -Dbuild-date=false -Dtests=false -Dfuzzers=false \
    -Dlua=disabled -Djavascript=disabled -Dcplugins=disabled -Dlibarchive=disabled -Dlibbluray=disabled \
    -Ddvdnav=disabled -Dcdda=disabled -Ddvbin=disabled -Ddvda=disabled -Diconv=disabled -Djpeg=disabled \
    -Dlcms2=disabled -Dlibavdevice=disabled -Dlibcurl=disabled -Drubberband=disabled -Dsubrandr=disabled \
    -Duchardet=disabled -Dvapoursynth=disabled -Dzimg=disabled -Dzlib=enabled -Dsdl2-gamepad=disabled \
    -Dwasapi=enabled -Damf=disabled -Dd3d11=disabled -Ddirect3d=disabled -Dshaderc=disabled -Dspirv-cross=disabled \
    -Dvulkan=disabled -Degl=disabled -Degl-angle=disabled -Degl-angle-lib=disabled -Degl-angle-win32=disabled \
    -Dgl=enabled -Dgl-win32=enabled -Dgl-dxinterop=enabled -Dgl-dxinterop-d3d9=enabled -Dplain-gl=enabled \
    -Dcuda-hwaccel=enabled -Dcuda-interop=enabled -Dd3d-hwaccel=enabled -Dd3d9-hwaccel=enabled \
    -Dsixel=disabled -Dcaca=disabled -Dwin32-smtc=disabled -Dmanpage-build=disabled -Dhtml-build=disabled \
    -Dpdf-build=disabled
meson compile -C "$WORK/mpv"
cp "$WORK/mpv/libmpv-2.dll" "$OUT/libmpv-2.dll"
objdump -p "$OUT/libmpv-2.dll" | grep "DLL Name" | sort -u
ls -l "$OUT/libmpv-2.dll"
