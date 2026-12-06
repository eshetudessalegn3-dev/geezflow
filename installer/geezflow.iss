; GeezFlow Inno Setup script (Phase 9).
;
; Compile on Windows with Inno Setup 6 (CI installs it — see
; .github/workflows/build-windows.yml):
;   ISCC.exe installer\geezflow.iss
; Output: installer\output\GeezFlowSetup.exe
;
; The [Files] section takes its input from the PyInstaller
; one-folder bundle (dist\GeezFlow\*) produced by
; `pyinstaller geezflow.spec`. The CI workflow builds that bundle
; first, then compiles this script — the two must stay in sync
; (tests/test_packaging_phase9.py checks every Source path here
; against a path the CI build produces).
;
; Inno Setup itself is Windows-only: this script CANNOT be
; compiled or validated on the Linux build machine. The first CI
; run on windows-latest is the real validation — see
; docs/phase9.md §6 for the exact checklist of what it must prove.

#define MyAppName "GeezFlow"
; NOTE: this version MUST equal app/_version.py __version__.
; Inno Setup cannot read Python, so the packaging test enforces
; the equality (bump app/_version.py, then bump this line).
#define MyAppVersion "0.1.0"
#define MyAppPublisher "GeezFlow Contributors"
#define MyAppURL "https://github.com/eshetudessalegn3-dev/geezflow"

[Setup]
AppId={{73CB0C27-5EB7-48B4-A70C-EC7E1ACA6FA8}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=output
OutputBaseFilename=GeezFlowSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UninstallDisplayIcon={app}\GeezFlow.exe
; No SetupIconFile: the repo has no .ico yet, so the installer
; uses Inno's default icon. The shortcuts below use GeezFlow.exe
; itself as their icon.

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; The whole PyInstaller one-folder bundle, as CI produces it.
; (Source is relative to this script's directory, installer\.)
Source: "..\dist\GeezFlow\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\GeezFlow.exe"; IconFilename: "{app}\GeezFlow.exe"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\GeezFlow.exe"; IconFilename: "{app}\GeezFlow.exe"; Tasks: desktopicon
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\GeezFlow.exe"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
