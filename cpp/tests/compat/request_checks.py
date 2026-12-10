"""What a provider sees from each libmpv, hidden and muted, on 127.0.0.1 only: the request line and headers that
the stock LGPL DLL and our small LGPL DLL send for a live .ts URL, an HLS playlist and its segments, and a 302
redirect from one local port to another (Xtream panels redirect live URLs to another host), which both must
follow and play. Also a failed load: one request per load, and never yt-dlp (mpv's ytdl_hook runs it after a
failed load unless the app sets ytdl=no).

    python tests/compat/request_checks.py [--control]

Both DLLs run in the app's player code (iptv_bench watchdog). --control adds one run of the stock DLL with
ytdl=yes set after start (iptv_bench decode), which the app never does, to show the failed-load check can see
yt-dlp; it needs yt-dlp on PATH. (The small DLL has no Lua, so it can't run yt-dlp at all.) Writes
build/request_checks/results.json. Exits 1 on a failed check.
"""
import ctypes
import http.server
import json
import os
import shutil
import socketserver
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
SMALL = os.path.join(CPP, "deps", "libmpv", "libmpv-2.dll")
HLS_DIR = os.path.join(CPP, "build", "decode_media", "hls_ts")
OUT = os.path.join(CPP, "build", "request_checks")
sys.path.insert(0, HERE)
ctypes.windll.kernel32.SetErrorMode(3)
FAILED = []
ROOTS = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + (f"  ({detail})" if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)


def temp_root():
    root = tempfile.mkdtemp(prefix="iptv_port_requests_")
    ROOTS.append(root)
    return root


# ----------------------------------------------------------------------------- servers --- #
class _Log(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    lock = threading.Lock()
    rows = []
    ts = b""
    other = ""  # the redirect's target base, http://127.0.0.1:PORT

    def _record(self):
        with _Log.lock:
            _Log.rows.append({"t": time.time(), "port": self.server.server_address[1], "client_port": self.client_address[1], "line": self.requestline,
                              "headers": [[k, v] for k, v in self.headers.items()]})

    def do_GET(self):  # noqa: N802
        self._record()
        path = self.path.split("?")[0]
        name = path.rsplit("/", 1)[-1]
        try:
            if path == "/live/u/p/404.ts":
                self.send_error(404)
            elif path == "/live/u/p/3.ts":  # the panel's redirect to the host that streams
                self.send_response(302)
                self.send_header("Location", f"{_Log.other}/live/u/p/1.ts?token=abc")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif path == "/live/u/p/1.ts":
                self._live()
            elif name.endswith(".m3u8") or (path.startswith("/live/u/p/seg") and name.endswith(".ts")):
                file = os.path.join(HLS_DIR, "index.m3u8" if name.endswith(".m3u8") else name)
                body = open(file, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl" if name.endswith(".m3u8") else "video/mp2t")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_error(404)
        except (ConnectionError, OSError):
            pass

    def _live(self):
        """A live channel as the stand-in serves one: no length, a 2 s burst, then real time, until the player hangs up."""
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        data, rate = _Log.ts, len(_Log.ts) / 20
        t0, sent, chunk = time.perf_counter(), 0, 188 * 350
        while sent < 60 * rate:
            pos = sent % len(data)
            self.wfile.write(data[pos:pos + chunk])
            sent += min(chunk, len(data) - pos)
            ahead = (sent - rate * 2) / rate - (time.perf_counter() - t0)
            if ahead > 0:
                time.sleep(ahead)

    def log_message(self, *_a):
        pass


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


# ----------------------------------------------------------------------------- runs --- #
class YtdlWatch:
    """Polls for yt-dlp.exe processes while a run lasts: a run of about 2 s can't slip between 100 ms looks."""

    def __init__(self):
        self.seen = set()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._poll, daemon=True)

    def _poll(self):
        while not self._stop.is_set():
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq yt-dlp.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                                 creationflags=0x08000000).stdout
            for line in out.splitlines():
                parts = [p.strip('"') for p in line.split('","')]
                if len(parts) > 1 and parts[0].lower().startswith("yt-dlp"):
                    self.seen.add(parts[1])
            time.sleep(0.1)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_a):
        self._stop.set()
        self._thread.join()


def run(dll_label, url, secs, attempts, control=False):
    """One load (and the watchdog's reloads, up to ATTEMPTS) on one DLL. Returns (result, requests, mpv log lines, yt-dlp pids).
    control: iptv_bench decode with ytdl=yes set after start, which the app never does."""
    root = temp_root()
    out = os.path.join(root, "out.json")
    # QT_FORCE_STDERR_LOGGING: the bench's mpv log lines (lcMpv) come back on stderr.
    env = dict(os.environ, APPDATA=root, LOCALAPPDATA=root, IPTV_PERF_HIDDEN="1", QT_FORCE_STDERR_LOGGING="1",
               PATH=QT_BIN + os.pathsep + os.environ["PATH"])
    log_path = os.path.join(root, "mpv.log")
    if control:
        env.update(IPTV_LIBMPV=STOCK if dll_label == "stock" else SMALL, IPTV_DECODE_SET="ytdl=yes")
        args = [BENCH, "decode", url, "nvdec", "2", out]
    else:
        env["IPTV_LIBMPV"] = STOCK if dll_label == "stock" else SMALL
        args = [BENCH, "watchdog", url, str(secs), str(attempts), out]
    with _Log.lock:
        _Log.rows.clear()
    with YtdlWatch() as watch:
        r = subprocess.run(args, env=env, cwd=CPP, timeout=secs + 60, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    time.sleep(0.3)
    with _Log.lock:
        rows = list(_Log.rows)
    result = json.load(open(out, encoding="utf-8")) if os.path.exists(out) else {"events": []}
    lines = open(log_path, encoding="utf-8", errors="replace").read().splitlines() if os.path.exists(log_path) else []
    lines += r.stderr.decode("utf-8", "replace").splitlines()
    return result, rows, lines, sorted(watch.seen)


LABELS = {"stock": "stock LGPL DLL", "small": "small LGPL DLL"}


def show(rows):
    for row in rows:
        print(f"      :{row['port']} {row['line']}")
        for k, v in row["headers"]:
            print(f"          {k}: {v}")


def main():
    for path in (STOCK, SMALL, BENCH, os.path.join(HLS_DIR, "index.m3u8")):
        if not os.path.exists(path):
            print("missing", path, "(decode_checks.py makes the HLS stream)")
            return 2
    from local_provider import ensure_media

    _Log.ts = open(ensure_media(), "rb").read()
    first, second = _Server(("127.0.0.1", 0), _Log), _Server(("127.0.0.1", 0), _Log)
    _Log.other = f"http://127.0.0.1:{second.server_address[1]}"
    for srv in (first, second):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{first.server_address[1]}"
    print(f"yt-dlp on PATH: {shutil.which('yt-dlp') or 'no'}", flush=True)
    os.makedirs(OUT, exist_ok=True)
    results = {"servers": [first.server_address[1], second.server_address[1]], "runs": []}
    cases = [("live .ts", "/live/u/p/1.ts", 6, 1), ("hls playlist and segments", "/live/u/p/2.m3u8", 7, 1),
             ("302 to another port", "/live/u/p/3.ts", 6, 1), ("failed load (404), 2 attempts", "/live/u/p/404.ts", 12, 2)]
    try:
        for case, path, secs, attempts in cases:
            print(f"\n== {case}", flush=True)
            for label in ("stock", "small"):
                result, rows, lines, ytdl = run(label, base + path, secs, attempts)
                events = [e["event"] for e in result.get("events", [])]
                ytdl_lines = [line for line in lines if "[ytdl_hook]" in line]
                results["runs"].append({"case": case, "dll": label, "events": events, "last_error": result.get("last_error"),
                                        "requests": rows, "ytdl_lines": ytdl_lines, "ytdl_pids": ytdl})
                connections = len({(r["port"], r["client_port"]) for r in rows})
                refused = [line for line in lines if "no use for option" in line]
                print(f"  {LABELS[label]}: events {events}, {len(rows)} requests on {connections} connections, yt-dlp processes {ytdl or 'none'}, "
                      f"mpv log lines {len(lines)}, of them ytdl {len(ytdl_lines)}" + (f"; {refused[0].strip()}" if refused else ""), flush=True)
                show(rows)
                if case.startswith("failed"):
                    loads = 1 + sum(1 for e in events if e.startswith("reconnecting"))
                    check(f"{case}, {LABELS[label]}: one request per load", len(rows) == loads, f"{len(rows)} requests, {loads} loads")
                    check(f"{case}, {LABELS[label]}: no yt-dlp", not ytdl and not ytdl_lines, f"{ytdl} {ytdl_lines[:3]}")
                else:
                    check(f"{case}, {LABELS[label]}: plays", "started" in events, str(events))
                if case.startswith("302"):
                    ports = [r["port"] for r in rows]
                    check(f"{case}, {LABELS[label]}: followed to the second port", second.server_address[1] in ports, str(ports))
        if "--control" in sys.argv:
            print("\n== control: the stock LGPL DLL with ytdl=yes set after start (iptv_bench decode), failed load", flush=True)
            result, rows, lines, ytdl = run("stock", base + "/live/u/p/404.ts", 20, 1, control=True)
            ytdl_lines = [line for line in lines if "[ytdl_hook]" in line]
            uas = sorted({dict(r["headers"]).get("User-Agent", "") for r in rows})
            results["control_stock"] = {"requests": rows, "ytdl_lines": ytdl_lines, "ytdl_pids": ytdl}
            print(f"  {len(rows)} requests, user agents {uas}, yt-dlp processes {ytdl or 'none'}, ytdl log lines {len(ytdl_lines)}", flush=True)
            for line in ytdl_lines[:4]:
                print("      " + line)
            check("control: the stock DLL runs yt-dlp when ytdl is on", bool(ytdl))
    finally:
        first.shutdown()
        second.shutdown()
        with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1)
    for root in ROOTS:
        shutil.rmtree(root, ignore_errors=True)
    print("ALL OK" if not FAILED else f"FAILED: {len(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
