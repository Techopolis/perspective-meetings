#ifndef AppSource
  #error AppSource must point to a fresh one-folder build
#endif
#ifndef AppVersion
  #error AppVersion is required
#endif
#ifndef OutputDir
  #error OutputDir is required
#endif

[Setup]
AppId={{BCB09648-4E72-4267-85E8-06BCE475AB6C}
AppName=Perspective Meetings
AppVersion={#AppVersion}
AppPublisher=Perspective Meetings contributors
DefaultDirName={localappdata}\Programs\Perspective Meetings
DefaultGroupName=Perspective Meetings
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
OutputBaseFilename=Perspective-Meetings-{#AppVersion}-setup-UNSIGNED
LicenseFile={#AppSource}\licenses\Perspective-Meetings-MIT.txt
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\Perspective Meetings.exe
SetupIconFile={#AppSource}\assets\perspective-meetings.ico
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Perspective Meetings"; Filename: "{app}\Perspective Meetings.exe"
Name: "{autodesktop}\Perspective Meetings"; Filename: "{app}\Perspective Meetings.exe"; Tasks: desktopicon

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
  Names: array[0..7] of String;
  I: Integer;
  Failed: Boolean;
begin
  if (CurUninstallStep <> usPostUninstall) or UninstallSilent then
    exit;
  DataDir := ExpandConstant('{localappdata}\Perspective Meetings');
  if MsgBox('Keep your local meeting and calendar data? Select No to consider permanently deleting the local databases.', mbConfirmation, MB_YESNO or MB_DEFBUTTON1) <> IDNO then
    exit;
  if MsgBox('Permanently delete the meeting and calendar databases for this Windows user? This cannot be undone. Backups and other files are not deleted.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    exit;
  Names[0] := 'meetings.sqlite3';
  Names[1] := 'meetings.sqlite3-wal';
  Names[2] := 'meetings.sqlite3-shm';
  Names[3] := 'meetings.sqlite3-journal';
  Names[4] := 'meetings.calendar.sqlite3';
  Names[5] := 'meetings.calendar.sqlite3-wal';
  Names[6] := 'meetings.calendar.sqlite3-shm';
  Names[7] := 'meetings.calendar.sqlite3-journal';
  Failed := False;
  for I := 0 to 7 do
    if FileExists(DataDir + '\' + Names[I]) and not DeleteFile(DataDir + '\' + Names[I]) then
      Failed := True;
  RemoveDir(DataDir);
  if Failed then
    MsgBox('Some database files could not be removed. Close the app and remove them manually from ' + DataDir, mbError, MB_OK);
end;
