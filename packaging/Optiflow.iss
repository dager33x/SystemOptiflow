#define AppName "Optiflow 3.0"
#define AppVersion "3.0.0"
#define AppExeName "SystemOptiflow.exe"

[Setup]
AppId={{3B5E34D9-9A2E-46B9-86DD-8C3A6C316B4A}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName}
AppPublisher=Optiflow
DefaultDirName={localappdata}\Programs\Optiflow 3.0
DefaultGroupName=Optiflow 3.0
UninstallDisplayName=Optiflow 3.0
UninstallDisplayIcon={app}\{#AppExeName}
OutputDir=..\dist
OutputBaseFilename=Optiflow-3.0-Setup
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
WizardStyle=modern
Compression=lzma2/ultra64
SolidCompression=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "..\dist\SystemOptiflow_Release\*"; DestDir: "{app}"; Excludes: ".env;*.log;*.pyc;__pycache__\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\SystemOptiflow_Release\.env.example"; DestDir: "{app}"; DestName: ".env"; Flags: onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{autoprograms}\Optiflow 3.0"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\Optiflow 3.0"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch Optiflow 3.0"; WorkingDir: "{app}"; Flags: postinstall nowait skipifsilent
