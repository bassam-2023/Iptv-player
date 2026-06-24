# Creates a Desktop shortcut ("IPTV Player") that launches the app with
# pythonw.exe (no console window). Re-run any time to refresh it.
#
#   powershell -ExecutionPolicy Bypass -File make_shortcut.ps1

$ErrorActionPreference = 'Stop'

# Locate pythonw next to the python on PATH (fall back to python.exe).
$py = (Get-Command python).Source
$pyw = $py -replace 'python\.exe$', 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }

# Project root = the folder this script lives in.
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'IPTV Player.lnk'

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = $pyw
$lnk.Arguments = '-m iptv_player.main'
$lnk.WorkingDirectory = $projectRoot
$lnk.Description = 'Personal 4K IPTV Player'
$appIcon = Join-Path $projectRoot 'iptv_player\resources\app.ico'
if (Test-Path $appIcon) { $lnk.IconLocation = "$appIcon,0" } else { $lnk.IconLocation = "$pyw,0" }
$lnk.Save()

Write-Output "Created shortcut: $lnkPath"
Write-Output "  -> $pyw -m iptv_player.main  (workdir: $projectRoot)"
