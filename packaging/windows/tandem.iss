; Inno Setup script for Tandem on Windows. Built by scripts/build_windows.ps1 (it sets TANDEM_VERSION and
; prepares build\dist\Tandem with Tandem.exe, tandem.com and tandem.ico). Per-user install: no admin rights.
#define AppVersion GetEnv("TANDEM_VERSION")
#if AppVersion == ""
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E0B7C8A-3A54-4C55-9C1E-4A0D2B7F51D3}
AppName=Tandem
AppVersion={#AppVersion}
AppPublisher=Tandem
AppComments=Local models do the legwork. Claude steps in when it matters.
DefaultDirName={localappdata}\Programs\Tandem
DisableDirPage=auto
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\build
OutputBaseFilename=Tandem-{#AppVersion}-windows-x64-setup
SetupIconFile=tandem.ico
UninstallDisplayIcon={app}\Tandem.exe
UninstallDisplayName=Tandem
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
ChangesEnvironment=yes
CloseApplications=yes

[Tasks]
Name: "startup"; Description: "Start Tandem when I sign in (agents keep working in the background)"; Flags: unchecked
Name: "desktopicon"; Description: "Add a desktop shortcut"; Flags: unchecked
Name: "addtopath"; Description: "Add the tandem command to my PATH"; Flags: unchecked

[Files]
Source: "..\..\build\dist\Tandem\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Tandem"; Filename: "{app}\Tandem.exe"; IconFilename: "{app}\tandem.ico"; Comment: "Local models do the legwork. Claude steps in when it matters."
Name: "{userdesktop}\Tandem"; Filename: "{app}\Tandem.exe"; IconFilename: "{app}\tandem.ico"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Tasks: addtopath; Check: NeedsAddPath(ExpandConstant('{app}'))

[Run]
Filename: "{app}\tandem.com"; Parameters: "service install"; Flags: runhidden waituntilterminated; Tasks: startup; StatusMsg: "Setting Tandem to start when you sign in..."
Filename: "{app}\Tandem.exe"; Description: "Open Tandem"; Flags: postinstall nowait skipifsilent
Filename: "{app}\tandem.com"; Parameters: "update --finish"; Flags: runhidden nowait; Check: WizardSilent

[UninstallRun]
Filename: "{app}\tandem.com"; Parameters: "stop"; Flags: runhidden waituntilterminated; RunOnceId: "StopTandem"
Filename: "{app}\tandem.com"; Parameters: "service uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveStartup"

[Code]
function NeedsAddPath(Dir: string): Boolean;
var
  Paths: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Paths) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Paths) + ';') = 0;
end;

// Take the app folder back out of the per-user PATH if the "addtopath" task put it there.
procedure RemoveFromPath(Dir: string);
var
  Paths, Padded: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Paths) then
    exit;
  Padded := ';' + Paths + ';';
  if Pos(';' + Uppercase(Dir) + ';', Uppercase(Padded)) = 0 then
    exit;
  StringChangeEx(Padded, ';' + Dir + ';', ';', True);
  Paths := Copy(Padded, 2, Length(Padded) - 2);
  RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Paths);
end;

{ Where Tandem keeps its data: TANDEM_HOME if you set one, else %APPDATA%\Tandem (as config.home() does). }
function DataDir(): string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'TANDEM_HOME', Result) or (Result = '') then
    Result := GetEnv('TANDEM_HOME');
  if Result = '' then
    Result := ExpandConstant('{userappdata}\Tandem');
end;

{ Uninstalling keeps your data (chats, settings, models, sandboxes) unless you say otherwise. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    RemoveFromPath(ExpandConstant('{app}'));
    Data := DataDir();
    { only a folder that really is Tandem's: never a TANDEM_HOME that points at, say, Documents }
    if DirExists(Data) and FileExists(AddBackslash(Data) + 'tandem.db') then
      if MsgBox('Also delete your Tandem data (chats, settings, downloaded models) in ' + Data + '?' + #13#10 +
                'Choose No to keep it for a later install.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
