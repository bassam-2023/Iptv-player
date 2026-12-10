"""The custom libmpv (deps/libmpv-build/out) against the stock one (deps/libmpv-stock), stream by stream, hidden
and muted. Test streams are made from synthetic sources with deps/msys-tools' ffmpeg.exe
(tools/libmpv/fetch_media_tool.py), cached in build/decode_media, and served from 127.0.0.1 over HTTP and,
for a few, HTTPS with a throwaway self-signed certificate. No real provider, no visible window.

    python tests/compat/decode_checks.py [--quick] [--case TEXT]

--quick runs only nvdec; --case TEXT only the cases whose name contains TEXT. moov-first MP4/MOV only:
the file server here doesn't answer range requests. Writes build/decode_checks/results.json. Exits 1 on a failed check.
"""
import ctypes
import datetime
import http.server
import json
import os
import shutil
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
BENCH = os.environ.get("IPTV_BENCH_EXE") or os.path.join(CPP, "build", "iptv_bench.exe")
QT_BIN = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64", "bin")
STOCK = os.path.join(CPP, "deps", "libmpv-stock", "libmpv-2.dll")
CUSTOM = os.environ.get("IPTV_CUSTOM_LIBMPV") or os.path.join(CPP, "deps", "libmpv-build", "out", "libmpv-2.dll")
FFBIN = os.path.join(CPP, "deps", "msys-tools", "ucrt64", "bin")
FFMPEG = os.path.join(FFBIN, "ffmpeg.exe")
MEDIA = os.path.join(CPP, "build", "decode_media")
OUT = os.path.join(CPP, "build", "decode_checks")
BUILD_SH = os.path.join(CPP, "tools", "libmpv", "build.sh")
SECS = 4  # playing time per run; every stream is at least 10 s, so the reads happen before the end
ctypes.windll.kernel32.SetErrorMode(3)
FAILED = []
ROOTS = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + (f"  ({detail})" if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)


def temp_root():
    root = tempfile.mkdtemp(prefix="iptv_port_decode_")
    ROOTS.append(root)
    return root


def bench_env(root, dll):
    return dict(os.environ, APPDATA=root, LOCALAPPDATA=root, IPTV_PERF_HIDDEN="1", IPTV_LIBMPV=dll,
                PATH=QT_BIN + os.pathsep + os.environ["PATH"])


def perf_media(name):
    """The shared test media (the stand-in's 1080p stream and the 4K file), wherever local_provider.media_path finds it."""
    sys.path.insert(0, HERE)
    from local_provider import media_dirs, media_path

    return media_path(name) or os.path.join(media_dirs()[0], name)


# ------------------------------------------------------------------------ test streams --- #
V720 = ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=10"]
V360 = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=10"]
V1080I = ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=25:duration=10"]
TONE = ["-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=10"]
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-g", "50"]
X265 = ["-c:v", "libx265", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-g", "50", "-x265-params", "log-level=error"]
AAC = ["-c:a", "aac", "-b:a", "128k"]
HLS = ["-f", "hls", "-hls_time", "2", "-hls_list_size", "0", "-hls_playlist_type", "vod"]

SRT = """1
00:00:00,500 --> 00:00:04,000
First caption

2
00:00:04,500 --> 00:00:09,000
Second caption
"""


def _odd(byte):
    return byte | (0x80 if bin(byte).count("1") % 2 == 0 else 0)


def scc_text():
    """A Scenarist (EIA-608) file with two pop-on captions, for the eia_608 track in a QuickTime file."""
    def pairs(codes):
        return " ".join(f"{_odd(a):02x}{_odd(b):02x}" for a, b in codes)

    def caption(text):
        chars = [ord(c) for c in text] + ([0] if len(text) % 2 else [])
        body = [(chars[i], chars[i + 1]) for i in range(0, len(chars), 2)]
        ctl = lambda a, b: [(a, b), (a, b)]  # control codes are sent twice
        # resume caption loading, erase the hidden memory, row 15 column 0, the text, end of caption
        return pairs(ctl(0x14, 0x20) + ctl(0x14, 0x2E) + ctl(0x14, 0x70) + body + ctl(0x14, 0x2F))

    return ("Scenarist_SCC V1.0\n\n00:00:00:12\t" + caption("FIRST CAPTION") + "\n\n00:00:04:12\t" + caption("SECOND CAPTION") + "\n")


def ffmpeg(args, cwd):
    env = dict(os.environ, PATH=FFBIN + os.pathsep + os.environ["PATH"])
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y"] + args, cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg " + " ".join(args) + "\n" + r.stderr[-2000:])


def has_encoder(name):
    env = dict(os.environ, PATH=FFBIN + os.pathsep + os.environ["PATH"])
    out = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], env=env, capture_output=True, text=True).stdout
    return any(line.split()[1:2] == [name] for line in out.splitlines() if len(line.split()) > 1)


def make(name, args, entry=None):
    """Makes MEDIA/name (a file, or a folder for HLS) once; returns the path to serve, relative to MEDIA."""
    target = os.path.join(MEDIA, name)
    if entry:  # a folder with a playlist
        if not os.path.exists(os.path.join(target, entry)):
            shutil.rmtree(target, ignore_errors=True)
            os.makedirs(target)
            args(target)
        return name + "/" + entry
    if not os.path.exists(target):
        ffmpeg(args + [name + ".part"], MEDIA)
        os.replace(os.path.join(MEDIA, name + ".part"), target)
    return name


def make_media():
    """The matrix: (case, path under MEDIA, scheme, video case?)."""
    os.makedirs(MEDIA, exist_ok=True)
    ts = ["-f", "mpegts"]
    cases = []

    def add(case, path, scheme="http", video=False, mpv_set=""):
        cases.append({"case": case, "path": path, "scheme": scheme, "video": video, "set": mpv_set})

    add("h264 progressive", make("h264_720p.ts", V720 + TONE + X264 + AAC + ts), video=True)
    add("h264 interlaced 1080i50", make("h264_1080i.ts", V1080I + TONE + X264 + ["-flags", "+ildct+ilme", "-x264-params", "interlaced=1:tff=1",
                                                                                 "-field_order", "tt"] + AAC + ts), video=True)
    add("h264 1080p file (test media)", "perf/test1080_h264.ts")
    add("hevc 8-bit", make("hevc8.ts", V720 + TONE + X265 + AAC + ts))
    add("hevc main10 4K (test media)", "perf/test4k_pq.ts", video=True)
    add("mpeg2 interlaced", make("mpeg2_1080i.ts", V1080I + TONE + ["-c:v", "mpeg2video", "-b:v", "8M", "-flags", "+ildct+ilme",
                                                                   "-field_order", "tt", "-c:a", "mp2", "-b:a", "192k"] + ts), video=True)
    small = V360 + TONE + X264
    add("audio aac-lc", make("aac.ts", small + AAC + ts))
    add("audio aac latm", make("aac_latm.ts", small + AAC + ["-mpegts_flags", "+latm"] + ts))
    add("audio ac-3", make("ac3.ts", small + ["-c:a", "ac3", "-b:a", "192k"] + ts))
    add("audio e-ac-3", make("eac3.ts", small + ["-c:a", "eac3", "-b:a", "192k"] + ts))
    add("audio mp2", make("mp2.ts", small + ["-c:a", "mp2", "-b:a", "192k"] + ts))
    add("audio mp3", make("mp3.ts", small + ["-c:a", "libmp3lame", "-b:a", "128k"] + ts))

    def hls_ts(d):
        ffmpeg(V720 + TONE + X264 + AAC + HLS + ["-hls_segment_filename", os.path.join(d, "seg%03d.ts"), os.path.join(d, "index.m3u8")], d)

    def hls_fmp4(d):
        ffmpeg(V720 + TONE + X265 + ["-tag:v", "hvc1"] + AAC + HLS + ["-hls_segment_type", "fmp4", "-hls_fmp4_init_filename", "init.mp4",
                                                                     "-hls_segment_filename", os.path.join(d, "seg%03d.m4s"), os.path.join(d, "index.m3u8")], d)

    def hls_aes(d):
        with open(os.path.join(d, "enc.key"), "wb") as f:
            f.write(bytes(range(16)))
        with open(os.path.join(d, "keyinfo.txt"), "w") as f:
            f.write("enc.key\n" + os.path.join(d, "enc.key") + "\n" + "00112233445566778899aabbccddeeff\n")
        ffmpeg(V720 + TONE + X264 + AAC + HLS + ["-hls_key_info_file", os.path.join(d, "keyinfo.txt"),
                                                 "-hls_segment_filename", os.path.join(d, "seg%03d.ts"), os.path.join(d, "index.m3u8")], d)

    def hls_vtt(d):
        with open(os.path.join(d, "subs.srt"), "w") as f:
            f.write(SRT)
        ffmpeg(V720 + TONE + ["-i", os.path.join(d, "subs.srt"), "-map", "0:v", "-map", "1:a", "-map", "2:s"] + X264 + AAC
               + ["-c:s", "webvtt"] + HLS + ["-var_stream_map", "v:0,a:0,s:0,sgroup:subs", "-master_pl_name", "master.m3u8",
                                            "-hls_segment_filename", os.path.join(d, "v%v_%03d.ts"), os.path.join(d, "v%v.m3u8")], d)

    add("hls ts segments", make("hls_ts", hls_ts, "index.m3u8"))
    add("hls fmp4 segments (hevc)", make("hls_fmp4", hls_fmp4, "index.m3u8"))
    add("hls aes-128", make("hls_aes", hls_aes, "index.m3u8"))
    try:
        add("hls webvtt subtitles", make("hls_vtt", hls_vtt, "master.m3u8"))
    except RuntimeError as error:
        print("no WebVTT-in-HLS case: ffmpeg couldn't make one:", str(error).splitlines()[-1])
    add("matroska", make("h264.mkv", small + AAC + ["-f", "matroska"]))
    add("flv", make("h264.flv", small + AAC + ["-f", "flv"]))
    add("mpeg-ps", make("mpeg2.mpg", V360 + TONE + ["-c:v", "mpeg2video", "-b:v", "3M", "-c:a", "mp2", "-f", "vob"]))
    add("mp4", make("h264.mp4", small + AAC + ["-movflags", "+faststart", "-f", "mp4"]))
    with open(os.path.join(MEDIA, "subs.srt"), "w") as f:
        f.write(SRT)
    with open(os.path.join(MEDIA, "subs.scc"), "w") as f:
        f.write(scc_text())
    maps = ["-map", "0:v", "-map", "1:a", "-map", "2:s"]
    subs = V360 + TONE + ["-i", "subs.srt"] + maps + X264 + AAC
    # sid=1 before the load, as a user's subtitle choice would: switched on later, a track in the same file
    # shows nothing for cues the demuxer has already read past.
    add("subrip in matroska", make("subrip.mkv", subs + ["-c:s", "srt", "-f", "matroska"]), mpv_set="sid=1")
    add("ass in matroska", make("ass.mkv", subs + ["-c:s", "ass", "-f", "matroska"]), mpv_set="sid=1")
    add("mov_text in mp4", make("movtext_fs.mp4", subs + ["-c:s", "mov_text", "-movflags", "+faststart", "-f", "mp4"]), mpv_set="sid=1")
    try:
        add("eia-608 in quicktime", make("eia608_fs.mov", V360 + TONE + ["-f", "scc", "-i", "subs.scc"] + maps + X264 + AAC + [
                                                                     "-c:s", "copy", "-movflags", "+faststart", "-f", "mov"]), mpv_set="sid=1")
    except RuntimeError as error:
        print("no EIA-608 case: ffmpeg couldn't make one:", str(error).splitlines()[-1])
    # mpv verifies certificates by default (tls-verify=yes), and the custom DLL's Schannel trusts only the
    # Windows store, which this must not change. So the HTTPS cases run with tls-verify=no; the app's own
    # setting is checked separately: both builds must refuse this self-signed certificate.
    add("https h264 ts (tls-verify=no)", "h264_720p.ts", "https", mpv_set="tls-verify=no")
    add("https hls aes-128 (tls-verify=no)", "hls_aes/index.m3u8", "https", mpv_set="tls-verify=no")
    return cases


def make_unsupported():
    if has_encoder("libvpx-vp9") and has_encoder("libopus"):
        return "vp9 + opus in matroska", make("vp9_opus.mkv", V360 + TONE + ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-b:v", "1M",
                                                                         "-c:a", "libopus", "-f", "matroska"])
    return "ffv1 + flac in matroska", make("ffv1_flac.mkv", V360 + TONE + ["-c:v", "ffv1", "-c:a", "flac", "-f", "matroska"])


# ----------------------------------------------------------------------------- servers --- #
class _Files(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=MEDIA, **kw)

    def translate_path(self, path):
        if path.startswith("/perf/"):
            return perf_media(path[len("/perf/"):].split("?")[0])
        return super().translate_path(path)

    def log_message(self, *_a):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionError, OSError, ssl.SSLError):
            pass


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def self_signed(folder):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    import ipaddress

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = os.path.join(folder, "cert.pem"), os.path.join(folder, "key.pem")
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cert_path, key_path


def start_servers():
    http_srv = _Server(("127.0.0.1", 0), _Files)
    https_srv = _Server(("127.0.0.1", 0), _Files)
    cert, key = self_signed(temp_root())
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    https_srv.socket = context.wrap_socket(https_srv.socket, server_side=True)
    for srv in (http_srv, https_srv):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    return http_srv, https_srv


# ----------------------------------------------------------------------------- runs --- #
def bench(args, dll, timeout, mpv_set=""):
    """Runs iptv_bench; returns (exit code or 'timeout', json or None)."""
    out = os.path.join(temp_root(), "out.json")
    root = os.path.dirname(out)
    try:
        r = subprocess.run([BENCH] + args + [out], env=dict(bench_env(root, dll), IPTV_DECODE_SET=mpv_set), cwd=CPP, timeout=timeout,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        code = r.returncode
    except subprocess.TimeoutExpired:  # subprocess.run has already killed it
        code = "timeout"
    data = json.load(open(out, encoding="utf-8")) if os.path.exists(out) else None
    return code, data


def decode(url, hwdec, dll, mpv_set=""):
    code, r = bench(["decode", url, hwdec, str(SECS)], dll, 90, mpv_set)
    r = r or {}
    r["exit"] = code
    return r


def played(r):
    """Video moved on screen, and the audio was decoded (every test stream has audio)."""
    return (bool(r.get("started")) and r.get("time_advanced_s", 0) > 1.0 and r.get("swaps", 0) > 0
            and bool(r.get("audio_codec")))


def audio_track(r):
    return next((t["codec"] for t in r.get("tracks", []) if t["type"] == "audio" and t["selected"]), "")


def sub_tracks(r):
    return sorted(t["codec"] for t in r.get("tracks", []) if t["type"] == "sub")


FIELDS = ("hwdec_current", "video_format", "audio_codec", "width", "height")


def compare(stock, custom):
    if not played(stock):
        return "stock fails too", []
    diffs = []
    if not played(custom):
        diffs.append(("played", f"started={stock.get('started')} t+{stock.get('time_advanced_s', 0):.1f}s swaps={stock.get('swaps')}",
                      f"started={custom.get('started')} t+{custom.get('time_advanced_s', 0):.1f}s swaps={custom.get('swaps')} "
                      f"exit={custom.get('exit')} error={custom.get('last_error', '')!r}"))
    for field in FIELDS:
        if stock.get(field) != custom.get(field):
            diffs.append((field, stock.get(field), custom.get(field)))
    if audio_track(stock) != audio_track(custom):
        diffs.append(("audio track", audio_track(stock), audio_track(custom)))
    if sub_tracks(stock) != sub_tracks(custom):
        diffs.append(("subtitle tracks", sub_tracks(stock), sub_tracks(custom)))
    if stock.get("sub_texts", []) != custom.get("sub_texts", []):
        diffs.append(("subtitle text", stock.get("sub_texts"), custom.get("sub_texts")))
    return ("match" if not diffs else "DIFFERS"), diffs


FFBUILD = os.path.join(CPP, "deps", "libmpv-build", "ffmpeg")
# build.sh's configure lists, and the list FFmpeg's build wrote for each (configure skips unknown names).
KINDS = {"decoder": "libavcodec/codec_list.c", "demuxer": "libavformat/demuxer_list.c", "protocol": "libavformat/protocol_list.c",
         "parser": "libavcodec/parser_list.c", "bsf": "libavcodec/bsf_list.c", "hwaccel": None}
# Sub decoders: mpv's decoder-list holds only audio and video, so these are checked by playing a track.
SUB_DECODERS = {"ccaption", "dvbsub", "webvtt", "subrip", "srt", "movtext", "ass", "ssa"}
LAVF_NAME = {"mpegps": "mpeg"}  # demuxers whose lavf name isn't their configure name


def kept_by_build_sh():
    text = open(BUILD_SH, encoding="utf-8").read()
    kept = {}
    for kind in KINDS:
        marker = f"--enable-{kind}="
        start = text.index(marker) + len(marker)
        kept[kind] = text[start:].split()[0].split(",")
    return kept


def built(kind):
    if kind == "hwaccel":
        names = set()
        for line in open(os.path.join(FFBUILD, "config_components.h"), encoding="utf-8"):
            parts = line.split()
            if len(parts) == 3 and parts[1].endswith("_HWACCEL") and parts[2] == "1":
                names.add(parts[1][len("CONFIG_"):-len("_HWACCEL")].lower())
        return names
    suffix = {"decoder": "_decoder", "demuxer": "_demuxer", "protocol": "_protocol", "parser": "_parser", "bsf": "_bsf"}[kind]
    names = set()
    for line in open(os.path.join(FFBUILD, KINDS[kind]), encoding="utf-8"):
        line = line.strip()
        if line.startswith("&ff_") and line.rstrip(",").endswith(suffix):
            names.add(line[len("&ff_"):].rstrip(",")[:-len(suffix)])
    return names


def split_list(value):
    return {v for v in (value or "").split(",") if v}


def mpvinfo_checks(results):
    info = {}
    for label, dll in (("stock", STOCK), ("custom", CUSTOM)):
        code, data = bench(["mpvinfo"], dll, 60)
        check(f"mpvinfo on {label}", code == 0 and data is not None, f"exit {code}")
        info[label] = data or {}
    stock, custom = info["stock"], info["custom"]
    results["mpvinfo"] = {k: {f: v.get(f) for f in ("mpv-version", "ffmpeg-version", "libass-version", "hwdec-interop")} for k, v in info.items()}
    lists = {"decoders": lambda d: set(d.get("decoders", [])), "demuxers": lambda d: split_list(d.get("demuxer-lavf-list")),
             "protocols": lambda d: split_list(d.get("protocol-list"))}
    results["stock_has_ours_lacks"] = {k: sorted(f(stock) - f(custom)) for k, f in lists.items()}
    results["ours_has_stock_lacks"] = {k: sorted(f(custom) - f(stock)) for k, f in lists.items()}
    results["custom_lists"] = {k: sorted(f(custom)) for k, f in lists.items()}
    for k in lists:
        print(f"stock has {len(lists[k](stock))} {k}, ours {len(lists[k](custom))}; ours lacks {len(results['stock_has_ours_lacks'][k])}"
              f", has {len(results['ours_has_stock_lacks'][k])} stock lacks")
    check("same mpv version", stock.get("mpv-version") == custom.get("mpv-version"), f"{stock.get('mpv-version')} / {custom.get('mpv-version')}")
    check("same FFmpeg version", stock.get("ffmpeg-version") == custom.get("ffmpeg-version"),
          f"{stock.get('ffmpeg-version')} / {custom.get('ffmpeg-version')}")
    # 1. Every name build.sh asks for made it into FFmpeg's build.
    kept = kept_by_build_sh()
    missing = {kind: [n for n in want if n not in built(kind)] for kind, want in kept.items()}
    results["build_sh_not_built"] = missing
    for kind, gone in missing.items():
        check(f"every {kind} build.sh keeps was built", not gone, ", ".join(gone) or f"{len(kept[kind])} kept")
    # 2. ...and mpv in the custom DLL sees them.
    av = [n for n in built("decoder") if n not in SUB_DECODERS]
    gone = [n for n in av if n not in lists["decoders"](custom)]
    check("mpv lists every audio/video decoder built", not gone, ", ".join(gone) or f"{len(av)}")
    demux = [LAVF_NAME.get(n, n) for n in built("demuxer")]
    gone = [n for n in demux if n not in lists["demuxers"](custom)]
    check("mpv lists every demuxer built", not gone, ", ".join(gone) or f"{len(demux)}")
    for name in ("http", "https", "file"):
        check(f"mpv lists protocol {name}", name in lists["protocols"](custom))
    for name in ("eia_608 (ccaption)", "dvbsub"):
        decoder = name.split("(")[-1].rstrip(")") if "(" in name else name
        check(f"custom FFmpeg has the {name} decoder", decoder in built("decoder"))


def main():
    quick = "--quick" in sys.argv
    only = sys.argv[sys.argv.index("--case") + 1] if "--case" in sys.argv else ""
    if not os.path.exists(FFMPEG):
        print("no ffmpeg.exe: run tools/libmpv/fetch_media_tool.py")
        return 2
    for dll in (STOCK, CUSTOM, BENCH):
        if not os.path.exists(dll):
            print("missing", dll)
            return 2
    os.makedirs(OUT, exist_ok=True)
    cases = make_media()
    unsupported_name, unsupported_path = make_unsupported()
    http_srv, https_srv = start_servers()
    base = {"http": f"http://127.0.0.1:{http_srv.server_address[1]}/", "https": f"https://127.0.0.1:{https_srv.server_address[1]}/"}
    results = {"secs_per_run": SECS, "stock": STOCK, "custom": CUSTOM, "runs": []}
    # The app's own hwdec values: config default "auto" (config.h, Python config.py), and "nvdec", which
    # buildMpvOptions uses for an empty value and for "auto-copy". The Settings page has no hwdec control.
    app_values = ["nvdec", "auto", "auto-copy"]
    extra = ["nvdec-copy", "d3d11va", "d3d11va-copy", "dxva2", "dxva2-copy", "no"]
    try:
        mpvinfo_checks(results)
        print(f"\n{'case':34} {'hwdec':13} {'result':16} stock -> custom")
        for case in [c for c in cases if only.lower() in c["case"].lower()]:
            hwdecs = app_values[:2] + (app_values[2:] + extra if case["video"] else [])
            if quick:
                hwdecs = ["nvdec"]
            url = base[case["scheme"]] + case["path"]
            for hwdec in hwdecs:
                stock = decode(url, hwdec, STOCK, case["set"])
                custom = decode(url, hwdec, CUSTOM, case["set"])
                status, diffs = compare(stock, custom)
                results["runs"].append({"case": case["case"], "hwdec": hwdec, "url_path": case["path"], "scheme": case["scheme"],
                                        "status": status, "diffs": diffs, "stock": stock, "custom": custom})
                summary = f"{stock.get('hwdec_current', '')}/{stock.get('video_format', '')}/{stock.get('audio_codec', '')}"
                if stock.get("sub_texts"):
                    summary += f"  subs {sub_tracks(stock)}: {stock['sub_texts']}"
                elif sub_tracks(stock):
                    summary += f"  subs {sub_tracks(stock)}: no text from either build"
                if diffs:
                    summary += "  " + "; ".join(f"{f}: {a} -> {b}" for f, a, b in diffs)
                print(f"{case['case'][:34]:34} {hwdec:13} {status:16} {summary}", flush=True)
                if status == "DIFFERS":
                    FAILED.append(f"{case['case']} / {hwdec}")
        # The app's own TLS setting (verify) against a self-signed certificate: both builds must refuse it.
        refused = {}
        for label, dll in (("stock", STOCK), ("custom", CUSTOM)):
            r = decode(base["https"] + "h264_720p.ts", "nvdec", dll)
            refused[label] = {"exit": r["exit"], "started": r.get("started"), "last_error": r.get("last_error")}
            check(f"{label} refuses a self-signed certificate with the app's settings", r["exit"] == 0 and not r.get("started"),
                  repr(r.get("last_error")))
        results["tls_verify_self_signed"] = refused
        # Something the custom DLL deliberately can't decode: it must end normally, with a message.
        t0 = time.perf_counter()
        r = decode(base["http"] + unsupported_path, "nvdec", CUSTOM)
        took = time.perf_counter() - t0
        results["unsupported"] = {"case": unsupported_name, "seconds": round(took, 1), **r}
        print(f"\nunsupported ({unsupported_name}): exit {r['exit']} in {took:.1f}s, started={r.get('started')}, "
              f"tracks={[(t['type'], t['codec']) for t in r.get('tracks', [])]}, last_error={r.get('last_error')!r}")
        check("unsupported stream: exits normally", r["exit"] == 0)
        check("unsupported stream: doesn't play", not played(r))
        check("unsupported stream: says why", bool(r.get("last_error")))
    finally:
        http_srv.shutdown()
        https_srv.shutdown()
        with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1)
    counts = {}
    for run in results["runs"]:
        counts[run["status"]] = counts.get(run["status"], 0) + 1
    print("\nruns:", ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))
    for root in ROOTS:
        shutil.rmtree(root, ignore_errors=True)
    print("ALL OK" if not FAILED else f"FAILED: {len(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
