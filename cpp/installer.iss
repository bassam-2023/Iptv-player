; Inno Setup script for the C++ build of IPTV Player.
; Build:  deps\innosetup\tools\ISCC.exe installer.iss   (after tools\package.py)
; Produces: dist\installer\IPTVPlayer-Setup-<version>.exe
;
; Same AppId and exe name as the installer of the Python 2.x versions had, so it upgrades a 2.x install in place.
; Settings, profiles and favorites in %APPDATA%\IPTVPlayer are never touched.

#define MyAppName "IPTV Player"
#ifndef MyAppVersion
  #define MyAppVersion "3.0.1"
#endif
#define MyAppExe "IPTVPlayer.exe"
#define MyAppPublisher "bassam-2023"
#define MyAppURL "https://github.com/bassam-2023/Iptv-player"

[Setup]
; Stable AppId so updates upgrade in place (do NOT change this between versions).
AppId={{8A7C2E14-5B3D-4F6A-9C12-7E3F1A2B4C5D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
; Per-user install -> no admin / UAC prompt; auto-update can replace files.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\IPTVPlayer
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=dist\installer
OutputBaseFilename=IPTVPlayer-Setup-{#MyAppVersion}
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Let the installer close + (via [Run]) relaunch a running instance on update.
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; An update replaces the whole payload. Remove the previous one first, so files a newer build
; dropped can't linger and be loaded: _internal is the Python build's, the rest is this build's.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\assets"
Type: filesandordirs; Name: "{app}\iconengines"
Type: filesandordirs; Name: "{app}\imageformats"
Type: filesandordirs; Name: "{app}\licenses"
Type: filesandordirs; Name: "{app}\platforms"
Type: filesandordirs; Name: "{app}\styles"

[Files]
Source: "dist\IPTVPlayer\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
; The third-party licences and notices, reachable without knowing where the app is installed.
Name: "{group}\Licenses"; Filename: "{app}\licenses"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
; Relaunch after install (also runs after a silent auto-update). Not skipifsilent on purpose, so
; the app comes back up after an in-app update.
Filename: "{app}\{#MyAppExe}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall

[UninstallDelete]
; Log files the app writes (iptv.log*, crash.log, minidumps). Settings, profiles and favorites in
; %APPDATA%\IPTVPlayer are left alone on purpose.
Type: filesandordirs; Name: "{localappdata}\IPTVPlayer\logs"
