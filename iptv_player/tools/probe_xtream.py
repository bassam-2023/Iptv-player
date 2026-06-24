"""Milestone 2 acceptance check: auth + categories + live-stream counts.

Reads credentials from config.toml (or --host/--user/--pass) and prints the
account status, every live category, and its channel count. No GUI, no mpv.

    python -m iptv_player.tools.probe_xtream
    python -m iptv_player.tools.probe_xtream --streams "Sports"   # list a category
"""

from __future__ import annotations

import argparse
import logging
import sys

from ..config import load_config
from ..xtream import AuthError, XtreamClient, XtreamError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Probe an Xtream account.")
    parser.add_argument("--host")
    parser.add_argument("--user")
    parser.add_argument("--password")
    parser.add_argument(
        "--streams",
        metavar="CATEGORY_SUBSTR",
        help="Also list channels for categories whose name contains this text.",
    )
    parser.add_argument("--counts", action="store_true",
                        help="Print per-category channel counts (slower; one call each).")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    cfg = load_config()
    host = args.host or cfg.xtream.host
    user = args.user or cfg.xtream.username
    pwd = args.password or cfg.xtream.password
    if not (host and user and pwd):
        print("Missing credentials. Fill config.toml or pass --host/--user/--password.")
        return 2

    client = XtreamClient(host, user, pwd)

    try:
        info = client.authenticate()
    except AuthError as exc:
        print(f"AUTH FAILED: {exc}")
        return 1
    except XtreamError as exc:
        print(f"CONNECTION ERROR: {exc}")
        return 1

    print("== Account ==")
    print(f"  status     : {info.get('status')}")
    print(f"  expires    : {info.get('exp_date')}")
    print(f"  trial      : {info.get('is_trial')}")
    print(f"  max conns  : {info.get('max_connections')}")
    print()

    categories = client.get_categories()
    print(f"== Live categories ({len(categories)}) ==")
    if args.counts:
        total = 0
        for cat in categories:
            n = len(client.get_streams(cat.id))
            total += n
            print(f"  [{cat.id:>5}] {cat.name}  —  {n} channels")
        print(f"\n  TOTAL channels across categories: {total}")
    else:
        for cat in categories:
            print(f"  [{cat.id:>5}] {cat.name}")
        all_streams = client.get_streams()
        print(f"\n  Total live streams (all): {len(all_streams)}")

    if args.streams:
        needle = args.streams.lower()
        print(f"\n== Channels in categories matching '{args.streams}' ==")
        for cat in categories:
            if needle in cat.name.lower():
                streams = client.get_streams(cat.id)
                print(f"\n  -- {cat.name} ({len(streams)}) --")
                for s in streams[:50]:
                    print(f"     {s.id:>8}  {s.name}")
                if len(streams) > 50:
                    print(f"     … and {len(streams) - 50} more")
    return 0


if __name__ == "__main__":
    sys.exit(main())
