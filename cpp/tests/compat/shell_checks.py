"""The packaged app's start: what a test inside one process can't reach. Hidden and muted, on a copy of nothing real: every run has
its own temporary profile folder, and no run opens a real provider. The one start that isn't hidden, the normal app's, runs on Qt's
offscreen platform, muted, against 192.0.2.1, which nothing answers (see normal_start).

    python tests/compat/shell_checks.py

Refuses to run while IPTV Player is open, because the single-instance guard is shared with the real app.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
EXE = os.path.join(CPP, "dist", "IPTVPlayer", "IPTVPlayer.exe")
QT_BIN = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64", "bin")
sys.path.insert(0, HERE)

failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok or not detail else f'  ({detail})'}", flush=True)
    failed += 0 if ok else 1


def running():
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq IPTVPlayer.exe"], capture_output=True, text=True).stdout
    return "IPTVPlayer.exe" in out


def env_for(root, **extra):
    return dict(os.environ, APPDATA=root, LOCALAPPDATA=root, IPTV_PERF_HIDDEN="1", **extra)


def log_of(root):
    path = os.path.join(root, "IPTVPlayer", "logs", "iptv.log")
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def wait_for(predicate, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class ProxyTrap:
    """A proxy on 127.0.0.1 that answers nothing: it notes each request's first line and hangs up. The normal start's update check and
    anything else not bound for the test provider go here instead of leaving the PC."""

    def __init__(self):
        import socket
        import threading
        self.seen = []
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.url = f"http://127.0.0.1:{self._sock.getsockname()[1]}"
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2)
                try:
                    self.seen.append(conn.recv(4096).split(b"\r\n", 1)[0].decode("latin-1"))
                except OSError:
                    pass

    def close(self):
        self._sock.close()


def normal_start(work):
    """A start that isn't hidden is the user's app: it signs in to whatever host the profile names. Run here so nothing can show or
    sound: Qt's offscreen platform (no window reaches the desktop, and it plays no dialog sounds), a temp profile with mute set, a
    provider at 192.0.2.1 (TEST-NET-1, which nothing answers), every other request sent to a local proxy that answers nothing, and
    Windows' crash dialogs off for the child. With no provider the app runs on, so it's stopped here by its PID."""
    import ctypes
    from local_provider import make_profile_dir

    offscreen = os.path.join(QT_BIN, os.pardir, "plugins", "platforms", "qoffscreen.dll")
    if not os.path.exists(offscreen):
        check("a normal start signs in to the profile's own host", False, f"no offscreen platform at {offscreen}: not run")
        return
    root = os.path.join(work, "normal")
    os.makedirs(root)
    folder = make_profile_dir(root, SimpleNamespace(base="http://192.0.2.1:8080"))
    with open(os.path.join(folder, "config.toml"), encoding="utf-8") as f:
        muted = any(line.replace(" ", "") == "mute=true" for line in f.read().splitlines())
    check("the normal start's profile is muted", muted)
    if not muted:
        return
    trap = ProxyTrap()
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("IPTV_PERF_HIDDEN", "IPTV_ASSETS_DIR", "QT_PLUGIN_PATH")}
    env.update(APPDATA=root, LOCALAPPDATA=root, QT_QPA_PLATFORM="offscreen",
               QT_QPA_PLATFORM_PLUGIN_PATH=os.path.normpath(os.path.dirname(offscreen)),
               HTTP_PROXY=trap.url, HTTPS_PROXY=trap.url, NO_PROXY="192.0.2.1", IPTV_PERF_TRACE=os.path.join(work, "normal_trace.txt"))
    # No "stopped working" or critical-error box: the child inherits this process's error mode.
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    app = subprocess.Popen([EXE], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        tried = wait_for(lambda: "Startup auth could not reach server" in log_of(root) or app.poll() is not None, 40)
    finally:
        subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"], capture_output=True)
        app.wait(10)
        trap.close()
    log = log_of(root)
    check("a normal start signs in to the profile's own host, not refused", tried and "Startup auth could not reach server" in log
          and "only runs against the local stand-in" not in log, f"exit {app.returncode}")
    check("...and the update check went to the local proxy, nothing else did",
          all(line.startswith("CONNECT api.github.com:443") for line in trap.seen), "; ".join(trap.seen[:3]))


def main():
    if running():
        print("IPTV Player is open: its single-instance guard is the one under test. Close it first.")
        return 2
    from local_provider import LocalProvider, make_profile_dir

    work = tempfile.mkdtemp(prefix="iptv_port_shell_")
    try:
        with LocalProvider() as lp:
            root = os.path.join(work, "local")
            os.makedirs(root)
            make_profile_dir(root, lp)

            r = subprocess.run([EXE, "--selftest"], env=env_for(root), timeout=30)
            check("--selftest passes on the package", r.returncode == 0, str(r.returncode))

            trace = os.path.join(work, "trace.txt")
            first = subprocess.Popen([EXE], env=env_for(root, IPTV_PERF_TRACE=trace))
            try:
                shown = wait_for(lambda: os.path.exists(trace) and "window_shown" in open(trace, errors="replace").read(), 30)
                check("the app starts on the real theme and shows its window", shown)
                # The window shows before the sign-in answers (by design), so its mark lands a few ms after window_shown.
                check("...signed in behind the splash", wait_for(lambda: "signed_in" in open(trace, errors="replace").read(), 10))
                check("...and the stylesheet was accepted", "Could not parse application stylesheet" not in log_of(root))
                before = time.monotonic()
                second = subprocess.run([EXE], env=env_for(root), timeout=30)
                check("a second instance exits at once", second.returncode == 0 and time.monotonic() - before < 15, str(second.returncode))
                check("...saying why, without showing a dialog", "Already running" in log_of(root) and "Dialog not shown in a hidden run" in log_of(root))
                check("...and the first keeps running", first.poll() is None)
                first_frame = wait_for(lambda: "first_frame" in open(trace, errors="replace").read(), 20)
                check("the first instance plays", first_frame)
            finally:
                subprocess.run(["taskkill", "/PID", str(first.pid), "/T", "/F"], capture_output=True)
                first.wait(10)
            time.sleep(0.5)  # the guard's shared memory goes with the process
            again = subprocess.Popen([EXE], env=env_for(root, IPTV_PERF_TRACE=trace + "2"))
            try:
                check("the guard is gone when the app is", wait_for(lambda: os.path.exists(trace + "2") and "window_shown" in open(trace + "2", errors="replace").read(), 30))
            finally:
                subprocess.run(["taskkill", "/PID", str(again.pid), "/T", "/F"], capture_output=True)
                again.wait(10)
            check("a subscription years away isn't warned about", "Your subscription" not in log_of(root))

        # Three weeks or less left: one warning once the window is up, naming the days. Noon twelve days on, so it's 12 at any hour.
        import datetime
        ends = datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=12), datetime.time(12, 0))
        with LocalProvider(expires=str(int(ends.timestamp()))) as lp:
            soon = os.path.join(work, "soon")
            os.makedirs(soon)
            make_profile_dir(soon, lp)
            app = subprocess.Popen([EXE], env=env_for(soon))
            try:
                warned = wait_for(lambda: "Dialog not shown in a hidden run: Your subscription ends soon" in log_of(soon), 30)
                check("a subscription with 12 days left warns after the start", warned and "ends in 12 days, on" in log_of(soon))
                time.sleep(1)
                check("...once", log_of(soon).count("Your subscription ends soon") == 1, str(log_of(soon).count("Your subscription ends soon")))
            finally:
                subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"], capture_output=True)
                app.wait(10)

        # A hidden run is a test: it refuses any host but the stand-in's, with or without the user's old switch. A host name that doesn't
        # exist: if the check ever failed, nothing could answer.
        real = os.path.join(work, "real")
        os.makedirs(real)
        make_profile_dir(real, SimpleNamespace(base="http://provider.invalid:8080"))
        r = subprocess.run([EXE], env=env_for(real), timeout=30)
        check("a hidden run refuses anything but the stand-in", r.returncode == 1 and "only runs against the local stand-in" in log_of(real), str(r.returncode))
        before = len(log_of(real))
        r = subprocess.run([EXE, "--real-provider"], env=env_for(real), timeout=30)
        check("...with --real-provider too", r.returncode == 1 and "only runs against the local stand-in" in log_of(real)[before:], str(r.returncode))
        normal_start(work)

        # The exe alone, finding Qt through PATH: no libmpv next to it.
        lone = os.path.join(work, "lone")
        os.makedirs(lone)
        shutil.copy(EXE, lone)
        shutil.copytree(os.path.join(os.path.dirname(EXE), "assets"), os.path.join(lone, "assets"))
        shutil.copytree(os.path.join(os.path.dirname(EXE), "platforms"), os.path.join(lone, "platforms"))
        root3 = os.path.join(work, "lone_data")
        os.makedirs(root3)
        env = env_for(root3, PATH=os.path.dirname(EXE) + os.pathsep + os.environ["PATH"])
        lone_exe = os.path.join(lone, "IPTVPlayer.exe")
        r = subprocess.run([lone_exe, "--selftest"], env=env, timeout=30)
        check("--selftest says libmpv is missing", r.returncode == 2, str(r.returncode))
        r = subprocess.run([lone_exe], env=env, timeout=30)
        check("no libmpv is an error message, not a crash", r.returncode == 1 and "libmpv could not be loaded" in log_of(root3), str(r.returncode))

        shutil.rmtree(os.path.join(lone, "assets", "fonts"))
        shutil.copy(os.path.join(os.path.dirname(EXE), "libmpv-2.dll"), lone)
        r = subprocess.run([lone_exe, "--selftest"], env=env, timeout=30)
        check("--selftest says the fonts are missing", r.returncode == 3, str(r.returncode))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("ALL OK" if not failed else f"FAILED: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
