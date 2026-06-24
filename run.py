"""Convenience launcher so you can run ``python run.py`` from the project root."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from iptv_player.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
