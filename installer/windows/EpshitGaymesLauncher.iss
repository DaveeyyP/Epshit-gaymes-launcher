; Windows installer for Epshit Gaymes Launcher (Inno Setup 6: https://jrsoftware.org/isinfo.php)
; Build: run build_installer.bat (it makes the program, then compiles this script).
#define AppName "Epshit Gaymes Launcher"
#define AppExe "Epshit Gaymes Launcher.exe"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{19989031-E38E-4770-AEB4-A3C5AEE25280}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=DaveeyyP
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; installs for you only: no admin rights needed (you can still pick "all users" in the wizard)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist-installer
OutputBaseFilename=EpshitGaymesLauncher-Windows-Setup
SetupIconFile=..\..\minilauncher\web\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; a running launcher is closed before its files are replaced (older launchers started the installer
; while they were still closing); and a log in %TEMP% ("Setup Log ...") to see why an install failed
CloseApplications=force
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no
SetupLogging=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; after a quiet update (the launcher's own update): start the new version
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

; Your library, playtime and settings live in %APPDATA%\MiniLauncher: uninstalling keeps them.
