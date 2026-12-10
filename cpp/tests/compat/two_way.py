"""The C++ core's files and provider client against tests/reference/two_way, with temp APPDATA folders.

    python tests/compat/two_way.py <path/to/iptv_tests.exe> [--real-profile]

- C++ reads the files the earlier Python app wrote, DPAPI passwords included, as that app read them.
- A C++ load-and-save of them writes exactly the files the Python app read back unchanged, unknown settings included.
- C++ writes exactly the files the Python app read as intended, and their passwords open with the app's DPAPI.
- The C++ client reads the same panel answers, odd ones included, as the Python client did.
- --real-profile: on a COPY of the real profile, which itself stays unchanged: C++ reads it with no corrupt-file notice, and a C++
  load-and-save keeps what it reads, unknown settings and passwords included. Only counts and field names are printed, and
  passwords are compared by hash. No network is involved, because this never signs in.

The references were recorded from the Python app before it was removed (its last state is the git tag python-final), each checked
against the live Python code as it was recorded. Passwords are kept as tokens and protected afresh for whoever runs this
(profile_files.py). Exits 1 on a failed check.
"""
import datetime
import gzip
import hashlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import tomllib
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
REFERENCE = os.path.join(CPP, "tests", "reference", "two_way")
sys.path.insert(0, HERE)
import profile_files  # noqa: E402

EXE = os.path.abspath(sys.argv[1])
FAILED = []
NAME = "Çafé \"quoted\""


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + (f" ({detail})" if detail and not ok else ""), flush=True)
    if not ok:
        FAILED.append(name)


def run_cpp(appdata, *args):
    env = dict(os.environ, APPDATA=appdata, LOCALAPPDATA=appdata)
    qt = os.path.join(os.path.dirname(os.path.dirname(EXE)), "deps", "qt", "6.11.1", "msvc2022_64", "bin")
    env["PATH"] = qt + os.pathsep + env.get("PATH", "")
    return subprocess.run([EXE, *args], env=env, capture_output=True, text=True, timeout=120).returncode


def cpp_view(appdata):
    """What the C++ code reads (compat_modes.cpp's --compat-read): settings, profiles with hashed logins, favorites, history."""
    out = os.path.join(appdata, "cpp_view.json")
    code = run_cpp(appdata, "--compat-read", out)
    if code != 0:
        return {"error": f"exit {code}"}
    with open(out, encoding="utf-8") as f:
        view = json.load(f)
    os.remove(out)
    return view


def differences(a, b, where=""):
    """Paths where two JSON values differ. Names keys, never values, which may be personal."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in a.keys() | b.keys():
            # A profile name is a key here: report its position, not the name.
            if key not in a or key not in b:
                out.append(f"{where}/<key only on one side>")
            else:
                out += differences(a[key], b[key], f"{where}/{key if len(where.split('/')) != 2 or where != '/favorites' and where != '/recent' else '<profile>'}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{where}: {len(a)} vs {len(b)} items"]
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += differences(x, y, f"{where}[{i}]")
        return out
    if a != b and not (isinstance(a, (int, float)) and isinstance(b, (int, float)) and float(a) == float(b)):
        return [where]
    return []


def compare(name, expected, got):
    expected = {k: v for k, v in expected.items() if k != "notices"}
    got = {k: v for k, v in got.items() if k != "notices"}
    diff = differences(expected, got)
    check(name, not diff, "; ".join(diff[:6]))


def files_match(name, expected, got):
    bad = sorted(k for k in expected.keys() | got.keys() if expected.get(k) != got.get(k))
    check(name, not bad, "differ: " + ", ".join(bad))


def config_path(appdata):
    return os.path.join(appdata, "IPTVPlayer", "config.toml")


def toml(appdata):
    with open(config_path(appdata), "rb") as f:
        return tomllib.load(f)


# What each known table owns; everything else in config.toml is a setting neither build knows, which a save must keep. As the
# Python loader split them (config.py's _KNOWN_KEYS and load_config at python-final).
KNOWN = {"xtream": {"host", "username", "password"}, "player": {"low_latency", "volume", "mute", "hwdec", "stream_format"},
         "state": {"last_category_id", "last_stream_id", "active_profile"}, "ui": {"accent"}}


def unknown_settings(appdata):
    extra = {}
    for key, value in toml(appdata).items():
        if key == "schema":
            continue
        if key not in KNOWN:
            extra[key] = value
        elif isinstance(value, dict):
            rest = {k: v for k, v in value.items() if k not in KNOWN[key]}
            if rest:
                extra[key] = rest
    return extra


def read_json(appdata, name):
    with open(os.path.join(appdata, "IPTVPlayer", name), encoding="utf-8") as f:
        return json.load(f)


def python_wrote_cpp_reads():
    ref = profile_files.load(os.path.join(REFERENCE, "python_wrote.json"))
    tmp = tempfile.mkdtemp(prefix="iptv_port_compat_")
    try:
        profile_files.write_folder(ref["files"], tmp)
        compare("C++ reads what the Python app wrote", ref["view"], cpp_view(tmp))
        before = unknown_settings(tmp)
        check("C++ load-and-save succeeds", run_cpp(tmp, "--compat-rewrite") == 0)
        files_match("...and writes the files the Python app read back unchanged", ref["after_cpp_rewrite"], profile_files.read_folder(tmp))
        compare("...which C++ reads the same", ref["view"], cpp_view(tmp))
        after = unknown_settings(tmp)
        check("...including settings neither build knows", before == after and bool(before), f"keys {sorted(before)} vs {sorted(after)}")
        check("...and a date stays a date", isinstance(after.get("future_when"), datetime.datetime))
        with open(os.path.join(tmp, "IPTVPlayer", "profiles.json"), encoding="utf-8") as f:
            text = f.read()
        check("passwords stay encrypted", "pä ss" not in text and "dpapi:" in text)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cpp_writes():
    ref = profile_files.load(os.path.join(REFERENCE, "cpp_wrote.json"))
    tmp = tempfile.mkdtemp(prefix="iptv_port_compat_")
    try:
        check("C++ writes", run_cpp(tmp, "--compat-write") == 0)
        files_match("...the files the Python app read as intended", ref["files"], profile_files.read_folder(tmp))
        data = toml(tmp)
        player, state, ui = data.get("player", {}), data.get("state", {}), data.get("ui", {})
        check("config.toml holds what was saved", (player.get("low_latency"), player.get("volume"), player.get("mute"), player.get("hwdec"),
                                                  player.get("stream_format"), state.get("active_profile"), state.get("last_category_id"),
                                                  state.get("last_stream_id"), ui.get("accent"))
              == (False, 61, True, "d3d11va", "m3u8", NAME, "665", 2147483647, "rose"))
        profiles = [(p["name"], p["host"], p["username"], profile_files.unprotect(p["password"])) for p in read_json(tmp, "profiles.json")]
        check("its passwords open with the app's DPAPI", profiles == [(NAME, "http://h:80", "üser", "pä ss"), ("Second", "https://i", "u2", "p2")])
        check("favorites hold what was saved", read_json(tmp, "favorites.json").get(NAME) == [
            {"id": 163571, "name": "قناة \"1\"\n", "category": "SPORTS", "icon": None, "epg_id": None, "kind": "live", "num": 1, "category_id": "665"}])
        recent = read_json(tmp, "recent.json").get(NAME) or []
        check("history holds what was saved", len(recent) == 1 and recent[0].get("watched_at") == 1793000000)
        compare("C++ reads its files as the Python app did", ref["view"], cpp_view(tmp))
        leftovers = [f for f in os.listdir(os.path.join(tmp, "IPTVPlayer")) if f.endswith(".tmp")]
        check("no temp files left", not leftovers)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------------------ the client --- #
ODD_CATEGORIES = [
    {"category_id": "1", "category_name": "Sports"},
    {"category_id": 2, "category_name": "Numeric id"},
    {"category_id": " 3 ", "category_name": None},
    {"category_id": None, "category_name": "no id: skipped"},
    {"category_id": "", "category_name": "empty id: skipped"},
    "not a dict",
    {"category_id": "4"},
]
ODD_STREAMS = [
    {"num": 1, "name": "One", "stream_id": 11, "stream_icon": "http://i/1.png", "epg_channel_id": "e1", "category_id": "1"},
    {"num": "2", "name": "  spaced  ", "stream_id": "12", "stream_icon": "", "epg_channel_id": None, "category_id": 2},
    {"num": None, "name": "", "stream_id": 13, "category_id": "unknown"},
    {"name": "no id: skipped", "stream_id": None},
    {"name": "bad id: skipped", "stream_id": "abc"},
    {"num": "x", "name": 123, "stream_id": 14.0, "category_id": None},
    {"num": 7, "name": "Unicode قناة ⭐", "stream_id": 15, "epg_channel_id": 99},
    "not a dict",
]
ODD_EPG = {"epg_listings": [
    {"title": "VGl0bGUgb25l", "description": "RGVzY3JpYmVk", "start_timestamp": "1700003600", "stop_timestamp": 1700007200},
    {"title": "RWFybGllcg==", "description": "", "start_timestamp": 1700000000, "stop_timestamp": "1700003600"},
    {"title": "", "description": None, "start_timestamp": 1700007200, "stop_timestamp": 1700010800},
    {"title": "bad padding!", "start_timestamp": 1700010800, "stop_timestamp": 1700014400},
    {"title": "no times"},
    "not a dict",
]}
AUTH = {"user_info": {"auth": 1, "status": "Active", "exp_date": "1893456000", "max_connections": "1", "active_cons": "0"}}


class _Odd(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        action = q.get("action", "auth")
        body = {"auth": AUTH, "get_live_categories": ODD_CATEGORIES, "get_live_streams": ODD_STREAMS,
                "get_short_epg": ODD_EPG, "get_simple_data_table": ODD_EPG}.get(action, [])
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_a):
        pass


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def client_view(base, tmp):
    """The C++ client's reading of a panel (compat_modes.cpp's --compat-client), the panel's address as @@BASE@@."""
    out = os.path.join(tmp, "client.json")
    code = run_cpp(tmp, "--compat-client", base, out)
    if code != 0 or not os.path.exists(out):
        return code, {}
    with open(out, encoding="utf-8") as f:
        return code, json.loads(profile_files.normalize(f.read(), {"@@BASE@@": base}))


def clients_agree():
    tmp = tempfile.mkdtemp(prefix="iptv_port_compat_")
    srv = _Server(("127.0.0.1", 0), _Odd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        code, cpp = client_view(base, tmp)
        check("C++ client runs on odd answers", code == 0)
        expected = profile_files.load(os.path.join(REFERENCE, "client_odd_answers.json"))
        for key in expected:
            diff = differences(expected[key], cpp.get(key))
            detail = "; ".join(diff[:5])
            if diff and key in ("streams", "categories", "table"):
                detail += f" reference={json.dumps(expected[key], ensure_ascii=True)[:300]} cpp={json.dumps(cpp.get(key), ensure_ascii=True)[:300]}"
            check(f"the client reads {key} as the Python client did", not diff, detail)
    finally:
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(tmp, ignore_errors=True)

    from local_provider import LocalProvider, STREAMS, CATEGORIES

    tmp = tempfile.mkdtemp(prefix="iptv_port_compat_")
    try:
        with LocalProvider() as lp:
            code, cpp = client_view(lp.base, tmp)
        check("C++ client runs on the stand-in", code == 0)
        check("...and signs in", cpp.get("auth_status") == "Active")
        check(f"...{len(CATEGORIES)} categories", len(cpp.get("categories", [])) == len(CATEGORIES))
        check(f"...{len(STREAMS)} channels", len(cpp.get("streams", [])) == len(STREAMS))
        with gzip.open(os.path.join(REFERENCE, "client_standin.json.gz"), "rt", encoding="utf-8") as f:
            expected = json.load(f)
        diff = differences(expected, cpp)
        check("...the same as the Python client", not diff, "; ".join(diff[:5]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def real_profile():
    real = os.path.join(os.environ["REAL_APPDATA"], "IPTVPlayer")
    fingerprint = {f: hashlib.sha256(open(os.path.join(real, f), "rb").read()).hexdigest()
                   for f in os.listdir(real) if os.path.isfile(os.path.join(real, f))}
    tmp = tempfile.mkdtemp(prefix="iptv_port_compat_")
    try:
        shutil.copytree(real, os.path.join(tmp, "IPTVPlayer"), ignore=shutil.ignore_patterns("*.tmp"))
        before = cpp_view(tmp)
        print(f"copy of the real profile: {len(before.get('profiles', []))} playlist(s), "
              f"{sum(len(v) for v in before.get('favorites', {}).values())} favorites, "
              f"{sum(len(v) for v in before.get('recent', {}).values())} history rows", flush=True)
        check("the copy has data to compare", len(before.get("profiles", [])) > 0)
        check("C++ reads it with no corrupt-file notices", before.get("notices") == 0)
        extra = unknown_settings(tmp) if os.path.exists(config_path(tmp)) else None
        check("C++ load-and-save succeeds on it", run_cpp(tmp, "--compat-rewrite") == 0)
        compare("C++ reads it the same afterwards, favorites, history and passwords included", before, cpp_view(tmp))
        check("...including settings neither build knows", extra is None or unknown_settings(tmp) == extra)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    now = {f: hashlib.sha256(open(os.path.join(real, f), "rb").read()).hexdigest()
           for f in os.listdir(real) if os.path.isfile(os.path.join(real, f))}
    check("the real profile is unchanged", now == fingerprint)


def main():
    os.environ.setdefault("REAL_APPDATA", os.environ["APPDATA"])
    python_wrote_cpp_reads()
    cpp_writes()
    clients_agree()
    if "--real-profile" in sys.argv:
        real_profile()
    print("ALL OK" if not FAILED else f"FAILED: {len(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
