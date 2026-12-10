"""Stand-in provider for tools/demo/make_demo.py. Listens on 127.0.0.1 and also works as an HTTP proxy, so the app can be told
to sign in to a made-up address (http://my-provider.example:8080) while every request lands here. Prints its port."""
import base64
import os
import sys
import time
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, sys.argv[1])  # cpp/tests/compat
import local_provider as lp  # noqa: E402

CATS = ["Sports", "News", "Movies", "Kids", "Music", "Documentaries", "Entertainment", "Lifestyle", "Comedy", "Nature"]
CATEGORIES = [{"category_id": str(i + 1), "category_name": n, "parent_id": 0} for i, n in enumerate(CATS)]
NAMES = {
    "1": ["Sports Arena 1", "Sports Arena 2", "Goal TV", "Racing Live", "Tennis Court", "Fight Night", "Golf Central", "Extreme Sports",
          "Sports Arena 3", "Match Day", "Cricket Live", "Hoops TV", "Sports News 24", "Winter Games", "Sports Arena 4"],
    "2": ["World News 24", "Global Report", "Business Today", "Morning Brief", "City News", "Weather Now"],
    "3": ["Cinema One", "Action Movies", "Classic Films", "Drama Club", "Thriller Zone"],
}
STREAMS = []
sid = 1
for cid, _ in [(c["category_id"], c) for c in CATEGORIES]:
    names = NAMES.get(cid) or [f"{CATS[int(cid) - 1]} {k}" for k in (1, 2, 3, 4)]
    for k, name in enumerate(names):
        tag = " 4K" if k % 5 == 0 else " HD" if k % 2 else ""
        STREAMS.append({"num": sid, "name": name + tag, "stream_type": "live", "stream_id": sid, "stream_icon": f"/img/{sid + 3}.png",
                        "epg_channel_id": f"e{sid}", "category_id": cid})
        sid += 1

SHOWS = ["Live: Final Round", "Highlights", "The Big Match", "Pre-game Show", "Evening News", "Late Night Talk", "Feature Film",
         "Weekend Special", "Countdown", "Studio Live"]


def epg(stream_id, n):
    t = int(time.time()) - 1800
    rows = []
    for k in range(n):
        span = (30 + (stream_id * 7 + k * 13) % 60) * 60
        title = SHOWS[(stream_id + k) % len(SHOWS)]
        rows.append({"title": base64.b64encode(title.encode()).decode(), "start_timestamp": str(t), "stop_timestamp": str(t + span),
                     "description": base64.b64encode(b"Live coverage and analysis.").decode()})
        t += span
    return {"epg_listings": rows}


class Handler(lp._Handler):
    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/player_api.php":
            a = q.get("action", "auth")
            if a == "auth":
                return self._json({"user_info": {"auth": 1, "username": q.get("username", "demo"), "status": "Active",
                                                 "exp_date": str(int(time.time()) + 300 * 86400), "max_connections": "2", "active_cons": "0"},
                                   "server_info": {"url": "my-provider.example", "port": "8080"}}, 0.6)
            if a == "get_live_categories":
                return self._json(CATEGORIES, 0.1)
            if a == "get_live_streams":
                cat = q.get("category_id")
                return self._json([dict(s, stream_icon="") for s in STREAMS if not cat or s["category_id"] == cat], 0.1)
            if a == "get_short_epg":
                return self._json(epg(int(q.get("stream_id") or 0), 2), 0.05)
            if a == "get_simple_data_table":
                return self._json(epg(int(q.get("stream_id") or 0), 12), 0.05)
            return self._json([], 0.02)
        # Rewrite an absolute (proxied) URL to its path for the base class.
        self.path = url.path + (("?" + url.query) if url.query else "")
        return super().do_GET()


if __name__ == "__main__":
    os.environ.setdefault("IPTV_MEDIA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "media"))
    Handler.data = open(lp.ensure_media(), "rb").read()
    srv = lp._WideServer(("127.0.0.1", 0), Handler)
    Handler.dataset = "demo"
    Handler.base = f"http://127.0.0.1:{srv.server_address[1]}"
    print("PORT", srv.server_address[1], flush=True)
    srv.serve_forever()
