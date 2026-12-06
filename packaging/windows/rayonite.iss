; Inno Setup script for Rayonite.
;   iscc /DAppVersion=1.0.0 packaging\windows\rayonite.iss
;
; The installer asks "Install for me only" (the default, no admin rights needed, installs to
; %LOCALAPPDATA%\Programs\Rayonite) or "Install for all users" (asks for admin, installs to
; Program Files). Silent installs pick with /CURRENTUSER or /ALLUSERS.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{8F2B1E43-6C1A-4D7E-9A3B-2E5C7D9F1A20}
AppName=Rayonite
AppVersion={#AppVersion}
AppVerName=Rayonite {#AppVersion}
AppPublisher=Rayonite
DefaultDirName={autopf}\Rayonite
DefaultGroupName=Rayonite
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
; Start at sign-in and the right-click menu are per-user choices: the app's own settings toggle the very
; same HKCU entries, so they stay in HKCU in both modes (other users turn them on from Settings).
UsedUserAreasWarning=no
OutputDir=..\..\dist
OutputBaseFilename=Rayonite-{#AppVersion}-Setup
SetupIconFile=..\..\rayonite\assets\rayonite.ico
UninstallDisplayIcon={app}\Rayonite.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[CustomMessages]
english.StartupTask=Start Rayonite when I sign in (recommended)
french.StartupTask=Lancer Rayonite à l'ouverture de session (recommandé)
english.MenuTask=Add “Open with Rayonite” to the right-click menu
french.MenuTask=Ajouter « Ouvrir avec Rayonite » au clic droit
english.OpenWith=Open with Rayonite
french.OpenWith=Ouvrir avec Rayonite
english.LaunchNow=Launch Rayonite
french.LaunchNow=Lancer Rayonite

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startup"; Description: "{cm:StartupTask}"
Name: "contextmenu"; Description: "{cm:MenuTask}"

[Files]
Source: "..\..\dist\Rayonite\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Rayonite"; Filename: "{app}\Rayonite.exe"
Name: "{autodesktop}\Rayonite"; Filename: "{app}\Rayonite.exe"; Tasks: desktopicon
Name: "{usersendto}\Rayonite"; Filename: "{app}\Rayonite.exe"; Tasks: contextmenu

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Rayonite"; \
    ValueData: """{app}\Rayonite.exe"" --background"; Flags: uninsdeletevalue; Tasks: startup
Root: HKCU; Subkey: "Software\Classes\*\shell\Rayonite"; ValueType: string; ValueName: ""; \
    ValueData: "{cm:OpenWith}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\*\shell\Rayonite"; ValueType: string; ValueName: "Icon"; \
    ValueData: "{app}\Rayonite.exe"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\*\shell\Rayonite"; ValueType: string; ValueName: "MultiSelectModel"; \
    ValueData: "Player"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\*\shell\Rayonite\command"; ValueType: string; ValueName: ""; \
    ValueData: """{app}\Rayonite.exe"" ""%1"""; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Rayonite"; ValueType: string; ValueName: ""; \
    ValueData: "{cm:OpenWith}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Rayonite"; ValueType: string; ValueName: "Icon"; \
    ValueData: "{app}\Rayonite.exe"; Tasks: contextmenu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Rayonite\command"; ValueType: string; ValueName: ""; \
    ValueData: """{app}\Rayonite.exe"" ""%1"""; Tasks: contextmenu

[Run]
Filename: "{app}\Rayonite.exe"; Description: "{cm:LaunchNow}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\Rayonite.exe"; Parameters: "--quit"; Flags: runhidden skipifdoesntexist; RunOnceId: "QuitRayonite"
