# Runs inside Windows Sandbox (see sandbox_upgrade_test.wsb): installs Python 2.0.0, gives it a
# profile, upgrades it with the C++ installer, then uninstalls, and writes what it found to
# C:\out\result.txt. The sandbox is thrown away afterwards, so nothing here touches this PC.
#
# It needs the two installers in the mapped input folder:
#   IPTVPlayer-Setup-2.0.0.exe, IPTVPlayer-Setup-3.0.0.exe

$ErrorActionPreference = 'Stop'
$out = 'C:\out\result.txt'
$problems = New-Object System.Collections.ArrayList

function Say($text) { Add-Content -Path $out -Value $text; Write-Output $text }
function Check($name, $ok) {
    if ($ok) { Say "ok    $name" } else { Say "FAIL  $name"; [void]$problems.Add($name) }
}
function Install($setup) {
    # /NORESTART and no [Run] relaunch check: the app starting after install is expected, closed below.
    $p = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru -Wait
    Get-Process IPTVPlayer -ErrorAction SilentlyContinue | Stop-Process -Force
    return $p.ExitCode
}

Set-Content -Path $out -Value "Upgrade test, $(Get-Date -Format s)"
$app = "$env:LOCALAPPDATA\Programs\IPTVPlayer"
$data = "$env:APPDATA\IPTVPlayer"

Check 'Python 2.0.0 installs' ((Install 'C:\in\IPTVPlayer-Setup-2.0.0.exe') -eq 0)
Check 'the Python build is there' (Test-Path "$app\_internal")
Start-Sleep -Seconds 2

# A profile as after real use. Passwords are DPAPI blobs in reality; this file's stays as text.
New-Item -ItemType Directory -Force -Path $data | Out-Null
Set-Content -Path "$data\config.toml" -Encoding utf8 -Value "schema = 1`n[player]`nmute = true`n[state]`nactive_profile = `"Test`"`nlast_stream_id = 5`n[ui]`naccent = `"violet`"`n"
Set-Content -Path "$data\profiles.json" -Encoding utf8 -Value '[{"name": "Test", "host": "http://127.0.0.1:9", "username": "u", "password": "p"}]'
Set-Content -Path "$data\favorites.json" -Encoding utf8 -Value '{"Test": [{"id": 5, "name": "One", "category": "", "kind": "live"}]}'
Set-Content -Path "$data\recent.json" -Encoding utf8 -Value '{"Test": [{"id": 5, "name": "One", "category": "", "kind": "live", "watched_at": 1793000000}]}'
$before = Get-ChildItem $data -File | Sort-Object Name | ForEach-Object { "$($_.Name) $((Get-FileHash $_.FullName).Hash)" }

Check 'the C++ build installs over it' ((Install 'C:\in\IPTVPlayer-Setup-3.0.0.exe') -eq 0)
Check 'Python''s files are gone' (-not (Test-Path "$app\_internal"))
$version = (Get-Item "$app\IPTVPlayer.exe").VersionInfo.ProductVersion
Check "the exe is 3.0.0 (it says $version)" ($version -eq '3.0.0')
Check 'libmpv is next to it' (Test-Path "$app\libmpv-2.dll")
Check 'the licence notices shipped' (Test-Path "$app\licenses\THIRD_PARTY_NOTICES.txt")
$uninstallKeys = Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall' | Where-Object { $_.PSChildName -like '*8A7C2E14-5B3D-4F6A-9C12-7E3F1A2B4C5D*' }
Check 'one uninstall entry, the same app id' (@($uninstallKeys).Count -eq 1)

$selftest = Start-Process -FilePath "$app\IPTVPlayer.exe" -ArgumentList '--selftest' -PassThru -Wait
Check 'the exe loads libmpv' ($selftest.ExitCode -eq 0)

$after = Get-ChildItem $data -File | Sort-Object Name | ForEach-Object { "$($_.Name) $((Get-FileHash $_.FullName).Hash)" }
Check 'the profile folder is unchanged' (($before -join '|') -eq ($after -join '|'))

$uninstaller = Get-ChildItem $app -Filter 'unins*.exe' | Select-Object -First 1
$p = Start-Process -FilePath $uninstaller.FullName -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru -Wait
Check 'it uninstalls' ($p.ExitCode -eq 0)
Start-Sleep -Seconds 3
Check 'nothing is left of the app' (-not (Test-Path "$app\IPTVPlayer.exe"))
Check 'the profile folder is still there' (Test-Path "$data\profiles.json")

if ($problems.Count -eq 0) { Say 'ALL OK' } else { Say "FAILED: $($problems.Count)" }
