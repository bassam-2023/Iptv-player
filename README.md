# IPTV Player

A fast desktop app for watching live IPTV channels in up to 4K on Windows. It signs in to an Xtream
Codes panel, shows your categories, channels, programme guide, favorites and history, and plays through
libmpv with hardware decoding. C++ and Qt 6 Widgets; the whole app is in [`cpp/`](cpp/README.md).

Versions up to 2.x were a Python app. 3.0 reads the
same settings, profiles, favorites and history, and its installer keeps 2.x's AppId so it replaces a 2.x install in
place (not yet tried in Windows Sandbox).

## Download

Get the latest `IPTVPlayer-Setup-<version>.exe` from the
[Releases page](https://github.com/bassam-2023/Iptv-player/releases/latest) and run it. It installs
per user, with no admin prompt. Unsigned builds get a SmartScreen warning: **More info → Run anyway**.

## Getting started

https://github.com/bassam-2023/Iptv-player/raw/main/docs/demo/iptv-player-demo.mp4

([20-second demo](docs/demo/iptv-player-demo.mp4): first start, sign-in, a channel playing. The provider, login and channels in
it are made up.)

1. On first start the app asks for your IPTV login: the **host** (server address with its port, like
   `http://provider.example:8080`), your **username** and your **password**, as your IPTV provider gave them to you. The
   nickname is optional. It needs an Xtream Codes login. An M3U link from such a provider holds the same three: the
   address before `/get.php`, and the `username=` and `password=` in it.
2. **Validate & save** checks the login with your provider, then the app opens.
3. Open **Live TV**, pick a category, then a channel. Up and Down flip between channels.

Your login is stored only on your PC, in `%APPDATA%\IPTVPlayer`, with the password encrypted for your Windows account. The app
talks to your provider (and the channel logo addresses it lists) and to GitHub, to check for updates. It comes with no channels:
you need a subscription from an IPTV provider.

## Build

Visual Studio 2022 with the C++ workload, and Python 3.13 for the build tools.
Everything else (Qt 6.11.1, libmpv, Inno Setup) is fetched into `cpp/deps` and checked against pinned
SHA-256s: nothing is installed system-wide.

```bash
cd cpp
pip install py7zr
python tools/fetch_deps.py
build.bat
```

## Test

Every test runs hidden and muted, against a local stand-in provider, and never shows a window:

```bash
build\iptv_tests.exe
python tests\compat\signin_flows.py
python tests\compat\app_shots.py
```

[`cpp/README.md`](cpp/README.md) lists every check: the player on real streams, the scrolling and
startup gates, the file-compatibility checks, the codec checks and the AddressSanitizer build.

## Package

```bash
python tools/package.py
deps\innosetup\tools\ISCC.exe installer.iss
```

The portable app is `cpp\dist\IPTVPlayer\`, the installer `cpp\dist\installer\`. Pushing a `v*` tag
builds, tests and publishes the installer through `.github/workflows/release.yml`.

## Docs

- [`cpp/README.md`](cpp/README.md): the code's layout, every command, licences.
- [`DESIGN.md`](DESIGN.md): the design system, which every screen follows.
- [`docs/cpp-port/`](docs/cpp-port/PLAN.md): how the C++ app replaced the Python one, phase by phase,
  with the measurements; [`beta-checklist.md`](docs/cpp-port/beta-checklist.md) is what to try on a
  real screen.
