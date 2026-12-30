; Inno Setup script for "Install MULE.exe" (the release workflow builds it and
; keeps the copy at the top of the repo current).
;
;     python packaging\installer_art.py
;     iscc /DMyAppVersion=1.0.0 /DDistDir=..\dist\MULE packaging\mule.iss
;
; Installs dist\MULE (packaging/mule.spec) for the current user only - no admin
; prompt - into %LOCALAPPDATA%\Programs\MULE, with Start-menu and desktop
; shortcuts and an uninstaller. Two clicks: Install, then Finish (which starts
; the game). Output: Output\Install MULE.exe next to this file (or /O<folder>).
;
; The same file installs, updates and repairs. The first page says which it
; will be: it reads the version that is on the computer (the uninstall entry
; Inno Setup keeps under AppId) and compares it with its own. Program files
; are replaced; the player's settings (%APPDATA%\MULE) are kept. If the game is
; open, Setup asks to close it first (the mutex of packaging/mule_launcher.py).
;
; MyAppVersion must be numbers and dots (1.2.0): it is compared with the
; installed one and stamped on the file.

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "..\dist\MULE"
#endif
#ifndef ArtDir
  #define ArtDir "art"
#endif
#define MyAppId "5751122D-298C-4417-A25B-BFABC69CF658"
#define MyAppUrl "https://github.com/bmagnos/mule-ai"

[Setup]
AppId={{{#MyAppId}}
AppName=M.U.L.E.
AppVersion={#MyAppVersion}
AppVerName=M.U.L.E. {#MyAppVersion}
AppPublisher=mule-game
AppPublisherURL={#MyAppUrl}
AppSupportURL={#MyAppUrl}
AppUpdatesURL={#MyAppUrl}
; the same name as in packaging/mule_launcher.py
AppMutex=MULE-{#MyAppId}
DefaultDirName={autopf}\MULE
DefaultGroupName=M.U.L.E.
; an update goes where the game already is, with no questions
UsePreviousAppDir=yes
PrivilegesRequired=lowest
MinVersion=10.0
DisableWelcomePage=no
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
ShowLanguageDialog=no
CloseApplications=yes
RestartApplications=no
OutputBaseFilename=Install MULE
SetupIconFile=mule.ico
UninstallDisplayIcon={app}\MULE.exe
UninstallDisplayName=M.U.L.E.
VersionInfoVersion={#MyAppVersion}
VersionInfoProductName=M.U.L.E.
VersionInfoDescription=M.U.L.E. Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
#if FileExists(AddBackslash(SourcePath) + ArtDir + "\side_1x.bmp")
WizardImageFile={#ArtDir}\side_1x.bmp,{#ArtDir}\side_2x.bmp
WizardSmallImageFile={#ArtDir}\corner_1x.bmp,{#ArtDir}\corner_2x.bmp
#endif
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

; plain words (the first page's text is set in [Code], by what is installed)
[Messages]
SetupAppTitle=M.U.L.E. Setup
SetupWindowTitle=M.U.L.E. Setup
FinishedHeadingLabel=M.U.L.E. is ready
FinishedLabelNoIcons=The game is on your computer.%n%nTo play, double-click the M.U.L.E. picture on your desktop.
FinishedLabel=The game is on your computer.%n%nTo play, double-click the M.U.L.E. picture on your desktop. It is in the Start menu too.
ClickFinish=Click Finish to close this window.
SetupAppRunningError=M.U.L.E. is open.%n%nPlease close the game, then click OK to go on. (Cancel stops the setup; nothing is changed.)
UninstallAppRunningError=M.U.L.E. is open.%n%nPlease close the game, then click OK to go on.
ExitSetupTitle=Stop the setup?
ExitSetupMessage=M.U.L.E. is not set up yet.%n%nYou can run this again any time.%n%nStop now?
ConfirmUninstall=Remove M.U.L.E. from this computer?
UninstalledAll=M.U.L.E. was removed from this computer.

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; a new version replaces the old program files (not the player's settings,
; which live in %APPDATA%\MULE)
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\M.U.L.E."; Filename: "{app}\MULE.exe"; WorkingDir: "{app}"; IconFilename: "{app}\MULE.exe"; Comment: "Play M.U.L.E."
Name: "{autodesktop}\M.U.L.E."; Filename: "{app}\MULE.exe"; WorkingDir: "{app}"; IconFilename: "{app}\MULE.exe"; Comment: "Play M.U.L.E."

[Run]
Filename: "{app}\MULE.exe"; Description: "Start M.U.L.E. now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#MyAppId}}_is1';

{ The version of the game on this computer, '' when there is none. }
function InstalledVersion(): String;
begin
  Result := '';
  if not RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', Result) then
    if not RegQueryStringValue(HKLM, UninstallKey, 'DisplayVersion', Result) then
      Result := '';
end;

{ -1: this file is older than what is installed, 0: the same, 1: newer.
  A version that can't be read counts as older, so the file updates it. }
function CompareWithInstalled(Installed: String): Integer;
var
  Mine, Theirs: Int64;
begin
  Result := 1;
  if StrToVersion('{#MyAppVersion}', Mine) and StrToVersion(Installed, Theirs) then
    Result := ComparePackedVersion(Mine, Theirs);
end;

procedure InitializeWizard();
var
  Installed, Heading, Body: String;
begin
  Installed := InstalledVersion();
  if Installed = '' then
  begin
    Heading := 'Welcome to M.U.L.E.';
    Body := 'This puts the game on your computer and a M.U.L.E. picture on your desktop to start it.' + #13#10#13#10 +
            'It takes less than a minute and asks for no password.' + #13#10#13#10 +
            'Click Install to begin.';
  end
  else
    case CompareWithInstalled(Installed) of
      1:
        begin
          Heading := 'Update M.U.L.E.';
          Body := 'You have version ' + Installed + '. This updates it to version {#MyAppVersion}.' + #13#10#13#10 +
                  'Your settings are kept, and the M.U.L.E. picture on your desktop stays where it is.' + #13#10#13#10 +
                  'Click Install to update.';
        end;
      0:
        begin
          Heading := 'M.U.L.E. is already up to date';
          Body := 'You already have this version ({#MyAppVersion}), so there is nothing you need to do.' + #13#10#13#10 +
                  'Click Cancel to close this window.' + #13#10#13#10 +
                  'If the game has stopped working, click Install to put it on again. Your settings are kept.';
        end;
    else
      begin
        Heading := 'You have a newer M.U.L.E.';
        Body := 'Version ' + Installed + ' is on your computer, and this file is the older version {#MyAppVersion}.' + #13#10#13#10 +
                'Click Cancel to keep the newer one. That is the right choice for most people.' + #13#10#13#10 +
                'Click Install only if you want to go back to the older version.';
      end;
    end;
  WizardForm.WelcomeLabel1.Caption := Heading;
  WizardForm.WelcomeLabel2.Caption := Body;
end;

{ The first page is the only one before the work starts: its button says so. }
procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpWelcome then
    WizardForm.NextButton.Caption := 'Install';
end;

{ Closing an "already up to date" window is not stopping a setup: no question. }
procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
var
  Installed: String;
begin
  Installed := InstalledVersion();
  if (CurPageID = wpWelcome) and (Installed <> '') and (CompareWithInstalled(Installed) <= 0) then
    Confirm := False;
end;

{ Removing the game leaves the player's settings unless they say otherwise. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Settings: String;
begin
  if CurUninstallStep <> usPostUninstall then
    exit;
  Settings := ExpandConstant('{userappdata}\MULE');
  if DirExists(Settings) and not UninstallSilent() then
    if MsgBox('Remove your M.U.L.E. settings too?' + #13#10#13#10 +
              'Click No if you may put the game back one day.',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Settings, True, True, True);
end;
