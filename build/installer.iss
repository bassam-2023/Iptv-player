; Inno Setup script for IPTV Player.
; Build:  ISCC.exe /DMyAppVersion=1.2.3 build\installer.iss
; (defaults to 2.0.0 if /DMyAppVersion is not passed)
; Produces: dist\installer\IPTVPlayer-Setup-<version>.exe

#define MyAppName "IPTV Player"
#ifndef MyAppVersion
  #define MyAppVersion "2.0.0"
#endif
#define MyAppExe "IPTVPlayer.exe"
#define MyAppPublisher "bassam-2023"
#define MyAppURL "https://github.com/bassam-2023/Iptv-player"
; Project root = parent of this script's folder (build\). All paths below are
; absolute off this, so it doesn't matter where ISCC is invoked from.
#define ProjRoot ExtractFileDir(ExtractFileDir(SourcePath))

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
OutputDir={#ProjRoot}\dist\installer
OutputBaseFilename=IPTVPlayer-Setup-{#MyAppVersion}
SetupIconFile={#ProjRoot}\iptv_player\resources\app.ico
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
; An update replaces the whole PyInstaller payload. Remove the previous one
; first so modules/DLLs dropped by a newer build can't linger and be loaded.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#ProjRoot}\dist\IPTVPlayer\*"; DestDir: "{app}"; \
  Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
; Relaunch after install (also runs after a silent auto-update). Not skipifsilent
; on purpose so the app comes back up after an in-app update.
Filename: "{app}\{#MyAppExe}"; Description: "Launch {#MyAppName}"; \
  Flags: nowait postinstall

[UninstallDelete]
; Log files the app writes (iptv.log*, crash.log). Settings, profiles and
; favorites in %APPDATA%\IPTVPlayer are left alone on purpose.
Type: filesandordirs; Name: "{localappdata}\IPTVPlayer\logs"
