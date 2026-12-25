; Inno Setup script for "Install MULE.exe" (the release workflow builds it and
; keeps the copy at the top of the repo current).
;
;     iscc /DMyAppVersion=1.0.0 /DDistDir=..\dist\MULE packaging\mule.iss
;
; Installs dist\MULE (packaging/mule.spec) for the current user only - no admin
; prompt - into %LOCALAPPDATA%\Programs\MULE, with Start-menu and desktop
; shortcuts and an uninstaller; Finish starts the game. Output:
; Output\Install MULE.exe next to this file (or /O<folder>).

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "..\dist\MULE"
#endif

[Setup]
AppId={{5751122D-298C-4417-A25B-BFABC69CF658}
AppName=M.U.L.E.
AppVersion={#MyAppVersion}
AppVerName=M.U.L.E. {#MyAppVersion}
AppPublisher=mule-game
DefaultDirName={autopf}\MULE
DefaultGroupName=M.U.L.E.
PrivilegesRequired=lowest
DisableWelcomePage=no
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
OutputBaseFilename=Install MULE
SetupIconFile=mule.ico
UninstallDisplayIcon={app}\MULE.exe
UninstallDisplayName=M.U.L.E.
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; a new version replaces the old program files (not the player's settings,
; which live in %APPDATA%\MULE)
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\M.U.L.E."; Filename: "{app}\MULE.exe"; WorkingDir: "{app}"; IconFilename: "{app}\MULE.exe"
Name: "{autodesktop}\M.U.L.E."; Filename: "{app}\MULE.exe"; WorkingDir: "{app}"; IconFilename: "{app}\MULE.exe"

[Run]
Filename: "{app}\MULE.exe"; Description: "Launch M.U.L.E."; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
