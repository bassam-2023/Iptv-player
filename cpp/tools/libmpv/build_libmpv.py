"""Build the app's own LGPL libmpv-2.dll into cpp/deps/libmpv-build/out.

    python tools/libmpv/fetch_toolchain.py
    python tools/libmpv/build_libmpv.py

fetch_sources.py runs first. The build itself is build.sh, in MSYS2's UCRT64 shell; it says what's in
the DLL and why. A build of everything from scratch takes about ten minutes.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fetch_sources  # noqa: E402
from fetch_toolchain import msys  # noqa: E402


def main() -> int:
    fetch_sources.main()
    msys("bash tools/libmpv/build.sh")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode or 1)
