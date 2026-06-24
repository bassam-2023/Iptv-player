"""Milestone 1 acceptance check: GL playback skeleton, hardware-decoded.

Plays a single stream in a bare QOpenGLWidget via the mpv render API and prints
the active decoder after a few seconds. Use this to confirm a 4K HEVC stream
plays smoothly and the decoder is ``nvdec``/hardware (not software) before
wiring up the rest of the app.

    # Play an explicit URL:
    python -m iptv_player.tools.test_playback "http://host:port/live/u/p/123.ts"

    # Or build a TS URL from config.toml for a given stream id:
    python -m iptv_player.tools.test_playback --stream-id 123
"""

from __future__ import annotations

import argparse
import logging
import sys

# Set the shared-GL attribute and locate libmpv BEFORE importing Qt widgets/mpv.
from ..main import (
    _import_mpv,
    _make_mpv_log_handler,
    _prepare_libmpv,
    _setup_logging,
)

from PySide6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402

QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

from PySide6.QtWidgets import QApplication  # noqa: E402

log = logging.getLogger("test_playback")


def _resolve_url(args) -> str | None:
    if args.url:
        return args.url
    if args.stream_id is not None:
        from ..config import load_config
        from ..xtream import XtreamClient
        from ..xtream.models import Stream

        cfg = load_config()
        if not cfg.is_complete():
            print("config.toml has no credentials; pass a full URL instead.")
            return None
        client = XtreamClient(
            cfg.xtream.host, cfg.xtream.username, cfg.xtream.password
        )
        stream = Stream(id=args.stream_id, name=f"stream {args.stream_id}", category="")
        return client.build_url(stream, args.fmt)
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test mpv GL playback skeleton.")
    parser.add_argument("url", nargs="?", help="Full stream URL to play.")
    parser.add_argument("--stream-id", type=int, help="Build a URL from config.toml.")
    parser.add_argument("--fmt", default="ts", choices=["ts", "m3u8"])
    parser.add_argument("--hwdec", default="nvdec")
    args = parser.parse_args(argv)

    _setup_logging()
    _prepare_libmpv()

    app = QApplication(sys.argv[:1])

    mpv_mod, err = _import_mpv()
    if mpv_mod is None:
        print(f"libmpv could not be loaded: {err}")
        return 1

    url = _resolve_url(args)
    if not url:
        parser.error("Provide a URL or --stream-id (with credentials in config.toml).")
        return 2

    from ..player.controller import build_mpv_options
    from ..player.gl_widget import MpvGlWidget

    class _Prefs:
        hwdec = args.hwdec

    options = build_mpv_options(_Prefs(), log_handler=_make_mpv_log_handler())
    widget = MpvGlWidget(options)
    widget.resize(1280, 720)
    widget.setWindowTitle(f"test_playback — {args.hwdec}")
    widget.show()

    log.info("Playing: %s", url)
    widget.mpv.play(url)

    def report() -> None:
        try:
            current = widget.mpv.hwdec_current
            vcodec = widget.mpv.video_codec
            w = widget.mpv.width
            h = widget.mpv.height
        except Exception as exc:  # pragma: no cover
            log.warning("Could not read mpv state: %s", exc)
            return
        hw = str(current or "").lower()
        if hw and hw not in ("no", "none", "unknown"):
            log.info("HARDWARE DECODE OK: hwdec=%s codec=%s frame=%sx%s", current, vcodec, w, h)
        else:
            log.warning(
                "SOFTWARE DECODE: hwdec=%s codec=%s frame=%sx%s "
                "(4K HEVC will likely stutter)",
                current, vcodec, w, h,
            )

    # Report a couple of times as the stream connects.
    QTimer.singleShot(3000, report)
    QTimer.singleShot(6000, report)

    def cleanup() -> None:
        widget.shutdown()

    app.aboutToQuit.connect(cleanup)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
