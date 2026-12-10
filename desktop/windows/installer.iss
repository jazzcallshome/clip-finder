; Inno Setup script for Jazz's Clip Finder (built by desktop/build.sh on Windows)
#define MyVersion GetEnv("CF_VERSION")

[Setup]
AppId={{6B0E3C52-6A1F-4C8E-9D0B-2F7A1C5E9B41}
AppName=Jazz's Clip Finder
AppVersion={#MyVersion}
AppVerName=Jazz's Clip Finder {#MyVersion}
AppPublisher=Jazz Calls Home
AppPublisherURL=https://github.com/jazzcallshome/clip-finder
DefaultDirName={autopf}\Jazz's Clip Finder
DefaultGroupName=Jazz's Clip Finder
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\build\out
OutputBaseFilename=ClipFinder-Windows-Setup
SetupIconFile=..\..\build\icons\icon.ico
UninstallDisplayIcon={app}\ClipFinder.exe
UninstallDisplayName=Jazz's Clip Finder
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Put a shortcut on the desktop"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\..\build\dist\ClipFinder\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\Jazz's Clip Finder"; Filename: "{app}\ClipFinder.exe"
Name: "{autodesktop}\Jazz's Clip Finder"; Filename: "{app}\ClipFinder.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ClipFinder.exe"; Description: "Open Jazz's Clip Finder"; Flags: nowait postinstall skipifsilent
