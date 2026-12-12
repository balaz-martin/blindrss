; BlindRSS installer (Inno Setup 6).
;
; Installs and updates BlindRSS. Running a newer installer over an existing
; installation updates it in place and keeps the user's data (config.json,
; rss.db, podcasts\) because those files are never part of the package.
; Uninstalling asks whether to delete that data too. Installing into a folder with
; data left by an earlier uninstall asks whether to use it or start fresh.
;
; Built by `build.bat build|release` (requires ISCC.exe from Inno Setup 6), or by hand:
;   ISCC.exe /DAppVersion=1.2.3 installer.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "dist\BlindRSS"
#endif
#ifndef OutputDir
  #define OutputDir "dist"
#endif

#define AppName "BlindRSS"
#define AppExeName "BlindRSS.exe"
#define AppPublisher "Martin Baláž"
#define AppURL "https://github.com/balaz-martin/blindrss"
; Must stay in sync with core/windows_integration.py (APP_USER_MODEL_ID).
#define AppUserModelID "BlindRSS.App"

[Setup]
; Never change AppId: it is what lets a new installer find and update an existing installation.
AppId={{6C2F2E1B-6A0B-4E5B-9B9E-2D4C8B1A7F31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#AppVersion}
; Per-user install: BlindRSS keeps config.json and rss.db next to the exe,
; so the install folder must be writable without administrator rights.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
OutputDir={#OutputDir}
OutputBaseFilename={#AppName}-Setup-v{#AppVersion}
; GNU General Public License v3, shown on the license page (must be accepted).
LicenseFile=LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Matches wx.SingleInstanceChecker("BlindRSS-Instance-Lock") in main.py, so setup
; asks the user to close a running BlindRSS before updating.
AppMutex=BlindRSS-Instance-Lock
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "czech"; MessagesFile: "compiler:Languages\Czech.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
czech.LaunchApp=Spustit BlindRSS
english.LaunchApp=Launch BlindRSS
czech.DeleteUserData=Smazat také vaše data BlindRSS?%n%nKanály a články (rss.db), nastavení (config.json), stažené podcasty a uložená přihlášení na webech.%n%nZvolte Ne, pokud chcete BlindRSS později nainstalovat znovu se stejnými daty.
english.DeleteUserData=Also delete your BlindRSS data?%n%nFeeds and articles (rss.db), settings (config.json), downloaded podcasts and saved site logins.%n%nChoose No if you want to reinstall BlindRSS later with the same data.
czech.LeftoverData=Ve složce %1 jsou data z dřívější, už odinstalované instalace BlindRSS (kanály, články, nastavení).%n%nChcete je použít?%n%nAno = pokračovat s původními kanály.%nNe = začít s prázdnou databází; původní data se přesunou do složky %2.
english.LeftoverData=The folder %1 contains data from an earlier, uninstalled BlindRSS installation (feeds, articles, settings).%n%nDo you want to use it?%n%nYes = continue with the old feeds.%nNo = start with an empty database; the old data is moved to %2.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Remove the previous build's runtime before copying the new one, so no stale
; libraries are left behind. User data in {app} is not touched.
Type: filesandordirs; Name: "{app}\_internal"
; Leftover from the removed built-in updater.
Type: files; Name: "{app}\update_helper.bat"

[UninstallDelete]
; WebView2 cache of the article view (re-created on demand, not user data).
Type: filesandordirs; Name: "{app}\webview"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "\config.json,\rss.db,\rss.db-wal,\rss.db-shm,\podcasts,\accounts,\webview"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; Same path the app itself uses for its notification shortcut (core/windows_integration.py).
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; AppUserModelID: "{#AppUserModelID}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchApp}"; Flags: nowait postinstall skipifsilent

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6C2F2E1B-6A0B-4E5B-9B9E-2D4C8B1A7F31}_is1';

{ User data BlindRSS keeps next to the exe (see core/config.py, core/db.py, core/site_accounts.py). }
function UserDataItem(Index: Integer): String;
begin
  case Index of
    0: Result := 'config.json';
    1: Result := 'rss.db';
    2: Result := 'rss.db-wal';
    3: Result := 'rss.db-shm';
    4: Result := 'podcasts';
    5: Result := 'accounts';
    6: Result := 'webview';
    7: Result := 'bin';
  else
    Result := '';
  end;
end;

procedure DeletePath(Path: String);
begin
  if DirExists(Path) then
    DelTree(Path, True, True, True)
  else if FileExists(Path) then
    DeleteFile(Path);
end;

{ Data left behind by an earlier uninstall: rss.db exists, but no installation is registered. }
procedure HandleLeftoverData();
var
  AppDir, Backup, Item: String;
  I: Integer;
begin
  AppDir := ExpandConstant('{app}');
  if not FileExists(AppDir + '\rss.db') then
    Exit;
  if RegKeyExists(HKCU, UninstallKey) then
    Exit;  { A normal update: keep the data. }
  if WizardSilent then
    Exit;
  Backup := ExpandConstant('{localappdata}') + '\BlindRSS-data-' + GetDateTimeString('yyyymmdd-hhnnss', #0, #0);
  if SuppressibleMsgBox(FmtMessage(CustomMessage('LeftoverData'), [AppDir, Backup]),
      mbConfirmation, MB_YESNO, IDYES) = IDYES then
    Exit;
  ForceDirectories(Backup);
  for I := 0 to 7 do
  begin
    Item := UserDataItem(I);
    if FileExists(AppDir + '\' + Item) or DirExists(AppDir + '\' + Item) then
      if not RenameFile(AppDir + '\' + Item, Backup + '\' + Item) then
        Log('Could not move ' + Item + ' to ' + Backup);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    HandleLeftoverData();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  AppDir: String;
  I: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    { Undo what BlindRSS registers at runtime. }
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#AppName}');
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\AppUserModelId\{#AppUserModelID}');
    { User data stays unless the user chooses to delete it (never in a silent uninstall). }
    AppDir := ExpandConstant('{app}');
    if UninstallSilent then
      Exit;
    if not (FileExists(AppDir + '\rss.db') or FileExists(AppDir + '\config.json')
            or DirExists(AppDir + '\podcasts') or DirExists(AppDir + '\accounts')) then
      Exit;
    if MsgBox(CustomMessage('DeleteUserData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    begin
      for I := 0 to 7 do
        DeletePath(AppDir + '\' + UserDataItem(I));
      RemoveDir(AppDir);
    end;
  end;
end;
