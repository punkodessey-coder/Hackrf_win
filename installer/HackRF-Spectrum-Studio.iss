#define AppName "HackRF Spectrum Studio"
#define AppVersion "0.1.0"
[Setup]
AppId={{8E2A41AF-2C63-4B5D-AE52-8BFEA9C3A6B1}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={autopf}\HackRF Spectrum Studio
DefaultGroupName={#AppName}
OutputDir=..\dist
OutputBaseFilename=HackRF-Spectrum-Studio-Setup
ArchitecturesInstallIn64BitMode=x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
[Files]
Source: "..\dist\HackRF-Spectrum-Studio\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\HackRF Spectrum Studio"; Filename: "{app}\HackRF-Spectrum-Studio.exe"
