; 久坐提醒器 Windows 安装包（Inno Setup 6）
; 构建示例：ISCC.exe /DVERSION 1.2.0 setup.iss

#define MyAppName "久坐提醒器"
#define MyAppNameEn "StandupReminder"
#ifndef VERSION
#define VERSION "0.0.0"
#endif

[Setup]
AppId={{1D1795C3-58D3-43C9-82B6-38690AA7CC3D}}
AppName={#MyAppName}
AppVersion={#VERSION}
AppPublisher=FrankJiaShu
DefaultDirName={localappdata}\Programs\{#MyAppNameEn}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\StandupReminder.exe
OutputDir=installer
OutputBaseFilename=StandupReminder-Setup-{#VERSION}-win
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加任务:"; Flags: unchecked
Name: "autostart"; Description: "开机自动启动久坐提醒器(&S)"; GroupDescription: "附加任务:"

[Files]
Source: "dist\StandupReminder.exe"; DestDir: "{app}"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\StandupReminder.exe"
Name: "{group}\卸载{#MyAppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\StandupReminder.exe"; Tasks: desktopicon
Name: "{userstartup}\{#MyAppName}"; Filename: "{app}\StandupReminder.exe"; Tasks: autostart

[Run]
Filename: "{app}\StandupReminder.exe"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "taskkill.exe"; Parameters: "/F /IM StandupReminder.exe"; Flags: runhidden; RunOnceId: "KillApp"
