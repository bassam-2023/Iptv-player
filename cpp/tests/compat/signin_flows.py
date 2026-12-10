"""Every way startup can go, run by the C++ startup code with a robot at the keyboard, comparing every dialog's state, what's left on
disk and what the window was told with tests/reference/signin_flows. On the offscreen platform, so nothing can reach the screen, and
against a small server here, so nothing can reach a provider.

    python tests/compat/signin_flows.py [scenario ...]

Each scenario is a list of steps. The robot waits for what a step needs, records the dialog as it stands, and acts. Each reference
holds the profile folder the scenario starts from, as the earlier Python app wrote it, and that app's trace of the same steps (its
last state is the git tag python-final), which the port matched. Addresses are tokens there (@@PANEL@@ and the like), and passwords
are protected afresh for whoever runs this (profile_files.py).
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
BENCH = os.environ.get("IPTV_BENCH_EXE") or os.path.join(CPP, "build", "iptv_bench.exe")
QT_BIN = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64", "bin")
OUT = os.path.join(CPP, "build", "signin_flows")
REFERENCE = os.path.join(CPP, "tests", "reference", "signin_flows")
sys.path.insert(0, HERE)
import profile_files  # noqa: E402


# --------------------------------------------------------------------------- the panel --- #
def info(status="Active", auth=1):
    return {"user_info": {"username": "u", "auth": auth, "status": status, "exp_date": "1900000000", "max_connections": "1", "active_cons": "0"},
            "server_info": {"url": "local"}}


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # a client that gave up waiting, on purpose


class Panel(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def answer(self, status, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def do_GET(self):
        query = parse_qs(urlsplit(self.path).query)
        user = (query.get("username") or [""])[0]
        password = (query.get("password") or [""])[0]
        if query.get("action"):
            return self.answer(200, [])
        if user == "good":
            return self.answer(200, info() if password == "pw" else info(auth=0, status=""))
        if user == "wrong":
            return self.answer(200, info(auth=0, status=""))
        if user == "expired":
            return self.answer(200, info(status="Expired"))
        if user == "banned":
            return self.answer(200, info(status="Banned"))
        if user == "disabled":
            return self.answer(200, info(status="Disabled", auth=0))
        if user == "slow":
            time.sleep(8)
            return self.answer(200, info())
        if user == "notjson":
            return self.answer(200, b"<html>hello</html>")
        if user.startswith("http"):
            return self.answer(int(user[4:]), b"no")
        return self.answer(200, info(auth=0, status=""))


# --------------------------------------------------------------------------- scenarios --- #
GOOD = {"name": "Home", "user": "good", "pw": "pw"}


def saved(name="Home", user="good", password="pw", host="{panel}"):
    return {"name": name, "host": host, "username": user, "password": password}


SCENARIOS = {
    # First run: no profile at all.
    "first run, Cancel": {"steps": [{"do": "click", "button": "cancel"}]},
    "first run, the X": {"steps": [{"do": "click", "button": "x"}]},
    "first run, Esc": {"steps": [{"do": "key", "key": "esc"}]},
    "first run, every field checked, then signs in": {"steps": [
        {"do": "click", "button": "ok"},
        {"do": "fill", "host": "{panel}"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "good"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "first run, a nickname": {"steps": [
        {"do": "fill", "name": "  My  place ", "host": "{panel}", "user": "good", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "first run, a host with no scheme": {"steps": [
        {"do": "fill", "host": "{bare}", "user": "good", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "first run, a host that can't be one": {"steps": [
        {"do": "fill", "host": "not a host!", "user": "good", "pass": "pw"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "host": "http://"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "host": "{panel}"},
        {"do": "snapshot"},
        {"do": "click", "button": "cancel"},
    ]},
    "first run, wrong password, then right": {"steps": [
        {"do": "fill", "host": "{panel}", "user": "good", "pass": "nope"},
        {"do": "click", "button": "ok"},
        {"do": "snapshot"},
        {"do": "fill", "pass": "pw"},
        {"do": "snapshot"},
        {"do": "click", "button": "ok"},
    ]},
    "first run, the eye shows the password": {"steps": [
        {"do": "fill", "pass": "secret"},
        {"do": "eye"},
        {"do": "snapshot"},
        {"do": "eye"},
        {"do": "click", "button": "cancel"},
    ]},
    "first run, every refusal in turn": {"steps": [
        {"do": "fill", "host": "{panel}", "user": "wrong", "pass": "x"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "expired"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "banned"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "disabled"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "http401"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "http403"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "http404"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "http429"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "http500"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "http509"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "http512"},
        {"do": "click", "button": "ok"},
        {"do": "fill", "user": "notjson"},
        {"do": "click", "button": "ok"},
        {"do": "snapshot"},
        {"do": "click", "button": "cancel"},
    ]},
    "first run, an unreachable provider": {"steps": [
        {"do": "fill", "host": "{closed}", "user": "good", "pass": "pw"},
        {"do": "click", "button": "ok"},
        {"do": "snapshot"},
        {"do": "click", "button": "cancel"},
    ]},
    "first run, Esc during a sign-in": {"steps": [
        {"do": "fill", "host": "{panel}", "user": "slow", "pass": "pw"},
        {"do": "click", "button": "ok"},
        {"do": "key", "key": "esc", "busy_ok": True},
    ]},
    "first run, Cancel stays live during a sign-in": {"steps": [
        {"do": "fill", "host": "{panel}", "user": "slow", "pass": "pw"},
        {"do": "click", "button": "ok"},
        {"do": "snapshot", "busy_ok": True},
        {"do": "click", "button": "cancel", "busy_ok": True},
    ]},

    # A saved profile.
    "saved profile signs in": {"saved": [saved()], "active": "Home", "steps": []},
    "second saved profile is the active one": {"saved": [saved("One", "wrong"), saved("Two")], "active": "Two", "steps": []},
    "no active profile named: the first": {"saved": [saved("One"), saved("Two", "wrong")], "steps": []},
    "wrong password, Cancel quits": {"saved": [saved(user="wrong")], "active": "Home", "steps": [{"do": "click", "button": "cancel"}]},
    "wrong password, Esc quits": {"saved": [saved(user="wrong")], "active": "Home", "steps": [{"do": "key", "key": "esc"}]},
    "wrong password, fixed": {"saved": [saved(user="good", password="stale")], "active": "Home",
                              "favorites": {"Home": [{"id": 7, "name": "Seven"}]}, "steps": [
        {"do": "snapshot"},
        {"do": "fill", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "fixed under a new nickname: its data moves": {"saved": [saved(user="good", password="stale")], "active": "Home",
                                                   "favorites": {"Home": [{"id": 7, "name": "Seven"}]}, "steps": [
        {"do": "fill", "name": "Renamed", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "fixed under a nickname in use: it gets a number": {"saved": [saved("Home", "good", "stale"), saved("Other"), saved("Other (2)")], "active": "Home",
                                                        "favorites": {"Home": [{"id": 7, "name": "Seven"}], "Other": [{"id": 8, "name": "Eight"}]}, "steps": [
        {"do": "fill", "name": "Other", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "fix fails, then works": {"saved": [saved(user="wrong")], "active": "Home", "steps": [
        {"do": "click", "button": "ok"},
        {"do": "snapshot"},
        {"do": "fill", "user": "good", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "expired, Continue": {"saved": [saved(user="expired")], "active": "Home", "steps": [{"do": "choose", "label": "Continue"}]},
    "expired, the X": {"saved": [saved(user="expired")], "active": "Home", "steps": [{"do": "click", "button": "dialog_x"}]},
    "expired, Esc": {"saved": [saved(user="expired")], "active": "Home", "steps": [{"do": "key", "key": "esc"}]},
    "expired, Edit login, Cancel still starts": {"saved": [saved(user="expired")], "active": "Home", "steps": [
        {"do": "choose", "label": "Edit login…"},
        {"do": "snapshot"},
        {"do": "click", "button": "cancel"},
    ]},
    "expired, Edit login, fixed": {"saved": [saved(user="expired")], "active": "Home", "steps": [
        {"do": "choose", "label": "Edit login…"},
        {"do": "fill", "user": "good", "pass": "pw"},
        {"do": "click", "button": "ok"},
    ]},
    "banned, Continue": {"saved": [saved(user="banned")], "active": "Home", "steps": [{"do": "choose", "label": "Continue"}]},
    "disabled with auth 0, Continue": {"saved": [saved(user="disabled")], "active": "Home", "steps": [{"do": "choose", "label": "Continue"}]},
    "connection limit starts anyway": {"saved": [saved(user="http509")], "active": "Home", "steps": []},
    "another panel's connection limit": {"saved": [saved(user="http429")], "active": "Home", "steps": []},
    "server error starts anyway": {"saved": [saved(user="http500")], "active": "Home", "steps": []},
    "forbidden starts anyway": {"saved": [saved(user="http403")], "active": "Home", "steps": []},
    "not found starts anyway": {"saved": [saved(user="http404")], "active": "Home", "steps": []},
    "not a panel starts anyway": {"saved": [saved(user="notjson")], "active": "Home", "steps": []},
    "unreachable starts anyway": {"saved": [saved(host="{closed}")], "active": "Home", "steps": []},
    "slow sign-in, skipped": {"saved": [saved(user="slow")], "active": "Home", "steps": [{"do": "skip"}]},
    "slow sign-in, Alt+F4 on the splash": {"saved": [saved(user="slow")], "active": "Home", "steps": [{"do": "close_splash"}]},
    "a legacy account becomes a profile": {"legacy": {"host": "{panel}", "username": "good", "password": "pw"}, "steps": []},
}


def safe_name(name):
    return "".join(c if c.isalnum() else "_" for c in name)


def run_cpp(scenario, reference, tokens, work):
    """Lays out the reference's profile folder and runs the C++ robot on it. Returns its trace, addresses as tokens."""
    root = os.path.join(work, "cpp")
    os.makedirs(root)
    profile_files.write_folder(reference["files"], root, tokens)
    text = json.dumps(scenario, ensure_ascii=False)
    for placeholder, token in (("{panel}", "@@PANEL@@"), ("{bare}", "@@BARE@@"), ("{closed}", "@@CLOSED@@")):
        text = text.replace(placeholder, tokens[token])
    path = os.path.join(work, "cpp_scenario.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    trace = os.path.join(work, "cpp_trace.json")
    env = dict(os.environ, APPDATA=root, LOCALAPPDATA=root, QT_QPA_PLATFORM="offscreen", IPTV_ASSETS_DIR=os.path.join(CPP, "assets"),
               PATH=QT_BIN + os.pathsep + os.environ["PATH"], PYTHONUTF8="1")
    try:
        r = subprocess.run([BENCH, "signin", path, trace], env=env, cwd=CPP, timeout=90, capture_output=True, text=True, errors="replace")
    except subprocess.TimeoutExpired:
        return {"failure": "timed out"}
    if not os.path.exists(trace):
        return {"failure": f"exit {r.returncode}: {r.stderr[-1500:]}"}
    with open(trace, encoding="utf-8") as f:
        return json.loads(profile_files.normalize(f.read(), tokens))


def differences(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            yield from differences(a.get(key, "<missing>"), b.get(key, "<missing>"), f"{path}.{key}")
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            yield f"{path}: {len(a)} items vs {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            yield from differences(x, y, f"{path}[{i}]")
    elif a != b:
        yield f"{path}: reference {a!r} / c++ {b!r}"


def main():
    wanted = sys.argv[1:] or list(SCENARIOS)
    server = QuietServer(("127.0.0.1", 0), Panel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    # A port that was just free, so nothing answers on it.
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    closed_port = probe.getsockname()[1]
    probe.close()
    tokens = {"@@PANEL@@": f"http://127.0.0.1:{port}", "@@BARE@@": f"127.0.0.1:{port}",
              "@@CLOSED@@": f"http://127.0.0.1:{closed_port}", "@@CLOSED_BARE@@": f"127.0.0.1:{closed_port}"}

    os.makedirs(OUT, exist_ok=True)
    failed = 0
    references = {f[:-5] for f in os.listdir(REFERENCE) if f.endswith(".json")}
    unused = references - {safe_name(n) for n in SCENARIOS}
    if unused:
        print("FAIL  references with no scenario:", sorted(unused))
        failed += 1
    for name in wanted:
        work = tempfile.mkdtemp(prefix="iptv_port_signin_")
        try:
            path = os.path.join(REFERENCE, safe_name(name) + ".json")
            if not os.path.exists(path):
                print(f"FAIL  {name}: no reference", flush=True)
                failed += 1
                continue
            reference = profile_files.load(path)
            expected = reference["trace"]
            cpp = run_cpp(SCENARIOS[name], reference, tokens, work)
            diff = list(differences(expected, cpp))
            bad = bool(diff) or "failure" in cpp or cpp.get("steps_left") or expected.get("steps_left")
            print(f"{'FAIL' if bad else 'ok  '}  {name}  ({len(expected.get('trace', []))} states)", flush=True)
            if bad:
                failed += 1
                for line in diff[:12]:
                    print("        " + line[:400], flush=True)
            with open(os.path.join(OUT, f"{safe_name(name)}_cpp.json"), "w", encoding="utf-8") as f:
                json.dump(cpp, f, ensure_ascii=False, indent=1)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    print("ALL OK" if not failed else f"FAILED: {failed} of {len(wanted)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
