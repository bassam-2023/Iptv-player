"""Self-check of ui/image_cache.py edge cases the harness can't reach.

Usage:  python image_cache_check.py

Runs against a fresh temp dir (LOCALAPPDATA/APPDATA point there), no network,
no window. Covers: round trip, the JPEG/PNG choice, original bytes kept as-is,
expiry, corrupt files, leftover .tmp cleanup and the size-bounded trim.
Exits 1 on the first failed check.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
_tmp = tempfile.mkdtemp(prefix="iptv_imgcache_")
os.environ["APPDATA"] = _tmp
os.environ["LOCALAPPDATA"] = _tmp

from PySide6.QtGui import QColor, QGuiApplication, QImage  # noqa: E402

app = QGuiApplication(["imgcache"])
from iptv_player.ui import image_cache as ic  # noqa: E402

FAILED = []


def check(name: str, ok: bool) -> None:
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        FAILED.append(name)


def _img(alpha: bool, w: int = 64, h: int = 64) -> QImage:
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(200, 40, 90, 120 if alpha else 255))
    return img


check("cache dir is under the temp dir", ic.cache_dir().startswith(_tmp))
check("miss on an empty cache", ic.load("http://x/a.png", 76) is None)

ic.store("http://x/a.png", 76, _img(alpha=False))
got = ic.load("http://x/a.png", 76)
check("round trip", got is not None and got.width() == 64)
with open(ic._path("http://x/a.png", 76), "rb") as fh:
    check("opaque image is re-encoded as JPEG", fh.read(2) == b"\xff\xd8")

ic.store("http://x/b.png", 76, _img(alpha=True))
with open(ic._path("http://x/b.png", 76), "rb") as fh:
    check("transparent image stays PNG", fh.read(4) == b"\x89PNG")
check("same URL at another size is another entry", ic.load("http://x/a.png", 300) is None)

raw = b"\x89PNG-the-provider's-own-bytes"
ic.store("http://x/c.png", 76, _img(alpha=False), original=raw)
with open(ic._path("http://x/c.png", 76), "rb") as fh:
    check("undownscaled original is written as downloaded", fh.read() == raw)

old = time.time() - ic._MAX_AGE_S - 60
os.utime(ic._path("http://x/a.png", 76), (old, old))
before = ic.stats["expired"]
check("expired entry is a miss", ic.load("http://x/a.png", 76) is None
      and ic.stats["expired"] == before + 1)

path_b = ic._path("http://x/b.png", 76)
with open(path_b, "wb") as fh:
    fh.write(b"garbage")
check("corrupt entry is a miss", ic.load("http://x/b.png", 76) is None)
check("corrupt entry is deleted", not os.path.exists(path_b))

stale_tmp = os.path.join(ic.cache_dir(), "dead.img.1-2.tmp")
fresh_tmp = os.path.join(ic.cache_dir(), "live.img.1-3.tmp")
for p in (stale_tmp, fresh_tmp):
    with open(p, "wb") as fh:
        fh.write(b"x")
old_tmp = time.time() - ic._TMP_STALE_S - 60
os.utime(stale_tmp, (old_tmp, old_tmp))
ic.trim()
check("trim drops expired entries", not os.path.exists(ic._path("http://x/a.png", 76)))
check("trim drops a stale .tmp", not os.path.exists(stale_tmp))
check("trim keeps an in-flight .tmp", os.path.exists(fresh_tmp))

for i in range(40):  # ~40 files, oldest first
    ic.store(f"http://x/n{i}.png", 512, _img(True, 256, 256))
    t = time.time() - 3600 + i
    os.utime(ic._path(f"http://x/n{i}.png", 512), (t, t))
sizes = [os.path.getsize(ic._path(f"http://x/n{i}.png", 512)) for i in range(40)]
budget = sum(sizes) // 2
ic.trim(max_bytes=budget)
left = [i for i in range(40) if os.path.exists(ic._path(f"http://x/n{i}.png", 512))]
total = sum(e.stat().st_size for e in os.scandir(ic.cache_dir()) if e.name.endswith(ic._SUFFIX))
check("trim gets under its goal", total <= int(budget * ic._TRIM_TO))
check("trim removes the oldest first", bool(left) and left == list(range(left[0], 40)))

print(f"stats: {ic.stats}")
sys.exit(1 if FAILED else 0)
