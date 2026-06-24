# Local one-shot build: fetch libmpv -> PyInstaller -> Inno Setup installer.
#
#   powershell -ExecutionPolicy Bypass -File build.ps1
#
# Output:
#   dist\IPTVPlayer\IPTVPlayer.exe            (the packaged app)
#   dist\installer\IPTVPlayer-Setup-<ver>.exe (the installer, if Inno Setup is installed)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSCommandPath
Set-Location $root

# Version from the package (single source of truth).
$src = Get-Content "iptv_player\__init__.py" -Raw
$ver = ([regex]'__version__\s*=\s*"([^"]+)"').Match($src).Groups[1].Value
Write-Output "==> Building IPTV Player $ver"

# 1) libmpv-2.dll
if (-not (Test-Path "libmpv-2.dll")) {
    Write-Output "==> Fetching libmpv-2.dll"
    python build\fetch_libmpv.py
}

# 2) PyInstaller
Write-Output "==> Installing build deps"
python -m pip install --quiet --upgrade pyinstaller
Remove-Item -Recurse -Force "build\work", "dist" -ErrorAction SilentlyContinue
Write-Output "==> PyInstaller"
pyinstaller --noconfirm --clean --workpath build\work --distpath dist build\iptv_player.spec
if (-not (Test-Path "dist\IPTVPlayer\IPTVPlayer.exe")) { throw "PyInstaller build failed." }

# 3) Inno Setup installer (optional — needs Inno Setup 6)
$iscc = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($iscc) {
    Write-Output "==> Inno Setup"
    & $iscc "/DMyAppVersion=$ver" "build\installer.iss"
    Write-Output "Installer -> dist\installer\IPTVPlayer-Setup-$ver.exe"
} else {
    Write-Warning "Inno Setup 6 not found. The packaged app is in dist\IPTVPlayer."
    Write-Warning "Install Inno Setup 6 (https://jrsoftware.org/isdl.php) and re-run to build the installer."
}
