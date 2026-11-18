#define MyAppName "StudyCheck"
#define MyAppVersion GetEnv("STUDYCHECK_VERSION")
#if MyAppVersion == ""
#error STUDYCHECK_VERSION must be provided by build_installer.ps1
#endif
#define MyAppPublisher "StudyCheck"
#define SourceRoot GetEnv("STUDYCHECK_INSTALLER_SOURCE_ROOT")
#if SourceRoot == ""
#error STUDYCHECK_INSTALLER_SOURCE_ROOT must be provided by build_installer.ps1
#endif
#define OutputRoot GetEnv("STUDYCHECK_INSTALLER_OUTPUT_ROOT")
#if OutputRoot == ""
#error STUDYCHECK_INSTALLER_OUTPUT_ROOT must be provided by build_installer.ps1
#endif
#define RegRoot "Software\StudyCheck"
#define InstallerTestMode GetEnv("STUDYCHECK_INSTALLER_TEST_MODE")
#if InstallerTestMode == ""
#define InstallerTestMode "0"
#endif
#define InstallerTestRoot GetEnv("STUDYCHECK_INSTALLER_TEST_ROOT")

[Setup]
#if InstallerTestMode == "1"
AppId={{1CB45593-4699-42F4-B175-8645AA2A890A}
AppName={#MyAppName} 安装测试
DefaultDirName={#InstallerTestRoot}\installed
Uninstallable=no
CreateUninstallRegKey=no
#else
AppId={{B9E20C6C-1D87-4D9A-8D8B-6C5892C1D2A0}
AppName={#MyAppName}
DefaultDirName={reg:HKCU\Software\StudyCheck,InstallDir|{localappdata}\{#MyAppName}}
#endif
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DisableDirPage=no
DisableProgramGroupPage=yes
OutputBaseFilename=StudyCheckSetup-v{#MyAppVersion}
OutputDir={#OutputRoot}
#if InstallerTestMode == "1"
Compression=none
SolidCompression=no
#else
Compression=lzma
SolidCompression=yes
#endif
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 关闭 RedirectionGuard：本程序是「非管理员安装（lowest）」且面向学生，
; 学生常把安装目录（AppData\Local\StudyCheck）做成 junction/符号链接映射到
; 别的盘（C 盘空间不足）。Inno Setup 6 默认的 RedirectionGuard 会拒绝遍历
; 这类「不受信任的装入点」，报「错误 448 无法遍历该路径」导致安装中断。
; 该防护主要防「非特权用户利用 junction 提权」，对本程序的 lowest 安装场景
; 收益有限，故关闭以允许映射安装目录。
RedirectionGuard=no
SetupLogging=yes
CloseApplications=yes
CloseApplicationsFilter=StudyCheck.exe
RestartApplications=no
SetupIconFile=..\system\assets\app_icon.ico
WizardSmallImageFile=wizard_small.bmp
WizardImageFile=wizard_large.bmp

[Languages]
Name: "chinesesimp"; MessagesFile: "ChineseSimplified.isl"

[LangOptions]
LanguageName=ChineseSimplified
LanguageID=$0804
LanguageCodePage=936
DialogFontName=Microsoft YaHei UI
DialogFontSize=10
WelcomeFontName=Microsoft YaHei UI
WelcomeFontSize=15

[Messages]
SetupAppTitle=安装程序
SetupWindowTitle=安装 - %1
UninstallAppTitle=卸载
UninstallAppFullTitle=%1 卸载
InformationTitle=提示
ConfirmTitle=确认
ErrorTitle=错误
ButtonBack=< 上一步(&B)
ButtonNext=下一步(&N) >
ButtonInstall=安装(&I)
ButtonOK=确定
ButtonCancel=取消
ButtonYes=是(&Y)
ButtonNo=否(&N)
ButtonFinish=完成(&F)
ButtonBrowse=浏览(&B)...
ButtonWizardBrowse=浏览(&B)...
ButtonNewFolder=新建文件夹(&M)
ExitSetupTitle=退出安装
ExitSetupMessage=安装还没有完成。如果现在退出，软件不会被安装。%n%n是否退出安装？
SetupAppRunningError=检测到 %1 正在运行。%n%n请先关闭软件，然后点击“确定”继续，或点击“取消”退出安装。
UninstallAppRunningError=检测到 %1 正在运行。%n%n请先关闭软件，然后点击“确定”继续，或点击“取消”退出卸载。
ClickNext=点击“下一步”继续，或点击“取消”退出安装。
WelcomeLabel1=欢迎来到 StudyCheck
WelcomeLabel2=准备好你的学习空间。%n%n此向导将安装 [name/ver]，保留已有学习记录，并创建安全的本地运行环境。%n%n建议在继续前关闭其他正在运行的程序。
WizardSelectDir=选择安装位置
SelectDirDesc=StudyCheck 应该安装到哪里？
SelectDirLabel3=安装程序会将 StudyCheck 安装到下面的文件夹。
SelectDirBrowseLabel=点击“下一步”继续。如果你想选择其他文件夹，请点击“浏览”。
DiskSpaceGBLabel=至少需要 [gb] GB 可用磁盘空间。
DiskSpaceMBLabel=至少需要 [mb] MB 可用磁盘空间。
BrowseDialogTitle=选择文件夹
BrowseDialogLabel=请选择一个文件夹，然后点击“确定”。
NewFolderName=新建文件夹
CannotInstallToNetworkDrive=不能安装到网络驱动器。
CannotInstallToUNCPath=不能安装到 UNC 路径。
InvalidPath=请输入完整路径，例如：%n%nC:\StudyCheck
InvalidDrive=选择的磁盘不存在或无法访问，请选择其他位置。
DiskSpaceWarningTitle=磁盘空间不足
DiskSpaceWarning=安装至少需要 %1 KB 可用空间，但当前磁盘只有 %2 KB。%n%n是否仍然继续？
DirExistsTitle=文件夹已存在
DirExists=文件夹：%n%n%1%n%n已经存在。是否继续安装到这个文件夹？
DirDoesntExistTitle=文件夹不存在
DirDoesntExist=文件夹：%n%n%1%n%n不存在。是否创建这个文件夹？
WizardSelectTasks=选择附加任务
SelectTasksDesc=还需要执行哪些附加任务？
SelectTasksLabel2=请选择安装时需要执行的附加任务，然后点击“下一步”。
WizardReady=准备安装
ReadyLabel1=安装程序已经准备好开始安装 [name]。
ReadyLabel2a=点击“安装”继续，或点击“上一步”检查和修改设置。
ReadyLabel2b=点击“安装”继续。
ReadyMemoDir=安装位置：
ReadyMemoTasks=附加任务：
WizardInstalling=正在安装
InstallingLabel=请稍候，安装程序正在安装 [name]。
StatusCreateDirs=正在创建文件夹...
StatusExtractFiles=正在释放文件...
StatusCreateIcons=正在创建快捷方式...
StatusCreateRegistryEntries=正在写入注册表...
StatusSavingUninstall=正在保存卸载信息...
StatusRunProgram=正在完成安装...
FinishedHeadingLabel=正在完成 [name] 安装向导
FinishedLabelNoIcons=安装程序已经完成 [name] 的安装。
FinishedLabel=安装程序已经完成 [name] 的安装。你可以通过快捷方式启动软件。
ClickFinish=点击“完成”退出安装。
RunEntryExec=运行 %1
ErrorExecutingProgram=无法执行文件：%n%1
UninstallNotFound=文件“%1”不存在，无法卸载。
UninstallOpenError=无法打开文件“%1”，无法卸载。
UninstallUnsupportedVer=无法识别卸载日志文件“%1”的格式，无法卸载。
UninstallUnknownEntry=卸载日志中出现未知条目：%1。
ConfirmUninstall=确定要完全移除 %1 及其所有组件吗？
UninstallOnlyOnWin64=此程序只能在 64 位 Windows 上卸载。
OnlyAdminCanUninstall=此程序只能由具有管理员权限的用户卸载。
UninstallStatusLabel=请稍候，正在从电脑中移除 %1。
UninstalledAll=%1 已成功从电脑中移除。
UninstalledMost=%1 卸载完成。%n%n部分内容无法自动移除，可以手动删除。
UninstalledAndNeedsRestart=要完成 %1 的卸载，需要重新启动电脑。%n%n是否现在重新启动？
UninstallDataCorrupted=文件“%1”已损坏，无法卸载。
WizardUninstalling=正在卸载
StatusUninstalling=正在卸载 %1...
ShutdownBlockReasonInstallingApp=正在安装 %1。
ShutdownBlockReasonUninstallingApp=正在卸载 %1。

[Tasks]
#if InstallerTestMode != "1"
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加选项"; Flags: checkedonce
#endif

[Files]
Source: "{#SourceRoot}\system\*"; DestDir: "{app}\system"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\user_data\config\settings.json"; DestDir: "{app}\user_data\config"; Flags: onlyifdoesntexist
Source: "{#SourceRoot}\user_data\config\client_settings.json"; DestDir: "{app}\user_data\config"; Flags: onlyifdoesntexist

[Dirs]
Name: "{app}\user_data"
Name: "{app}\user_data\config"
Name: "{app}\user_data\data"
Name: "{app}\user_data\downloads"
Name: "{app}\user_data\reports"
Name: "{app}\user_data\logs"
Name: "{app}\user_data\runtime"
Name: "{app}\user_data\updates"
Name: "{app}\user_data\imports"

[UninstallDelete]
; BUG-008：绝不能删整个 {app}。user_data 下是学生的课程、已下载视频、
; 作答记录和提交回执，卸载/重装/修复安装都不应该动它们。
; 这里只清理安装器自己管理的 system 目录（含运行期产生的 __pycache__、
; 自更新残留等 Inno 卸载日志之外的垃圾），user_data 保持原样。
#if InstallerTestMode != "1"
Type: filesandordirs; Name: "{app}\system"
#endif

[Icons]
#if InstallerTestMode != "1"
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\system\StudyCheck.exe"; WorkingDir: "{app}\system"
Name: "{autoprograms}\{#MyAppName} 旧版兼容界面"; Filename: "{app}\system\StudyCheck.exe"; Parameters: "--legacy-ui"; WorkingDir: "{app}\system"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\system\StudyCheck.exe"; WorkingDir: "{app}\system"; Tasks: desktopicon
#endif

[Registry]
#if InstallerTestMode != "1"
Root: HKCU; Subkey: "{#RegRoot}"; Flags: uninsdeletekeyifempty
Root: HKCU; Subkey: "{#RegRoot}"; ValueType: string; ValueName: "InstallDir"; ValueData: "{app}"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "{#RegRoot}"; ValueType: string; ValueName: "Version"; ValueData: "{#MyAppVersion}"; Flags: uninsdeletevalue
#endif

[Run]
#if InstallerTestMode != "1"
Filename: "{app}\system\StudyCheck.exe"; Description: "启动 StudyCheck"; Flags: nowait postinstall skipifsilent
#endif

[Code]
const
  RegSubKey = 'Software\StudyCheck';
  InstallerTestModeValue = '{#InstallerTestMode}';
  InstallerTestRootValue = '{#InstallerTestRoot}';

var
  AutoUpdateMode: Boolean;
  InstallerTestModeEnabled: Boolean;
  InstallerTestRootPath: String;
  { 卸载时 student data 的临时寄放位置。见 ProtectUserDataOnUninstall 的说明。 }
  UserDataKeepPath: String;

procedure ProtectUserDataOnUninstall();
var
  SourcePath: String;
  KeepPath: String;
begin
  { BUG-008 的兜底层。本版起 [UninstallDelete] 只删 app 目录下的 system 子目录，
    但学生机多半是「老版本覆盖升级到新版」。Inno 升级时会把新安装内容追加进
    已有的 unins000.dat，老版本里那条「删整个 app 目录」的 UninstallDelete
    记录也会留在里面 —— 单改 .iss 救不了升级后卸载的情况（本机实测：干净装再
    卸载能保住 user_data，装旧版再升级后卸载则整目录被清空）。

    这里的办法是：删除动作开始前把 user_data 整个挪出安装目录（此时它不在待删
    目录树里，任何 UninstallDelete 都碰不到），卸载结束后再挪回原位置。
    挪动失败就保持原样，绝不为了“保护”而把数据弄丢。

    注意：Pascal 的花括号注释遇到第一个右花括号就结束，注释正文里不要写常量。 }
  UserDataKeepPath := '';
  SourcePath := ExpandConstant('{app}') + '\user_data';
  if not DirExists(SourcePath) then
  begin
    Log('ProtectUserData: user_data not present, nothing to keep.');
    Exit;
  end;
  KeepPath := ExpandConstant('{app}') + '.__user_data_keep';
  if DirExists(KeepPath) then
    DelTree(KeepPath, True, True, True);
  if RenameFile(SourcePath, KeepPath) then
  begin
    UserDataKeepPath := KeepPath;
    Log('ProtectUserData: moved user_data to ' + KeepPath);
  end
  else
    Log('ProtectUserData: unable to move user_data, leaving it in place.');
end;

procedure RestoreUserDataAfterUninstall();
var
  TargetPath: String;
begin
  if UserDataKeepPath = '' then
    Exit;
  TargetPath := ExpandConstant('{app}') + '\user_data';
  if not ForceDirectories(ExpandConstant('{app}')) then
    Log('RestoreUserData: cannot create ' + ExpandConstant('{app}'));
  if RenameFile(UserDataKeepPath, TargetPath) then
    Log('RestoreUserData: user_data restored to ' + TargetPath)
  else
    Log('RestoreUserData: FAILED to restore user_data from ' + UserDataKeepPath);
end;

function NormalizedPath(Value: String): String;
begin
  Result := RemoveBackslashUnlessRoot(ExpandFileName(Value));
end;

function IsSameOrChildPath(Value: String; Root: String): Boolean;
var
  NormalizedValue: String;
  NormalizedRoot: String;
  RootPrefix: String;
begin
  NormalizedValue := NormalizedPath(Value);
  NormalizedRoot := NormalizedPath(Root);
  RootPrefix := AddBackslash(NormalizedRoot);
  Result := (CompareText(NormalizedValue, NormalizedRoot) = 0) or
    (CompareText(Copy(NormalizedValue, 1, Length(RootPrefix)), RootPrefix) = 0);
end;

function ValidateInstallerTestRoot(): Boolean;
var
  AllowedBase: String;
begin
  Result := True;
  if not InstallerTestModeEnabled then
    Exit;

  InstallerTestRootPath := NormalizedPath(InstallerTestRootValue);
  AllowedBase := NormalizedPath(AddBackslash(GetEnv('TEMP')) + 'StudyCheckInstallerTests');
  Result := (CompareText(InstallerTestRootPath, AllowedBase) <> 0) and
    IsSameOrChildPath(InstallerTestRootPath, AllowedBase);
  if (not Result) and (not WizardSilent) then
    MsgBox('测试安装器的临时根目录无效，已停止安装。', mbError, MB_OK);
end;

function IsInstallerTestTargetAllowed(TargetPath: String): Boolean;
begin
  Result := (not InstallerTestModeEnabled) or
    IsSameOrChildPath(TargetPath, InstallerTestRootPath);
end;

function InstallerDirArgument(): String;
var
  I: Integer;
  Argument: String;
begin
  Result := '';
  for I := 1 to ParamCount do
  begin
    Argument := ParamStr(I);
    if CompareText(Copy(Argument, 1, 5), '/DIR=') = 0 then
    begin
      Result := Copy(Argument, 6, Length(Argument));
      Exit;
    end;
  end;
end;

function IsAutoUpdate(): Boolean; forward;

function EscapeSingleQuotes(Value: String): String;
var
  I: Integer;
  Buffer: String;
begin
  Buffer := '';
  for I := 1 to Length(Value) do
  begin
    if Value[I] = '''' then
      Buffer := Buffer + ''''''
    else
      Buffer := Buffer + Value[I];
  end;
  Result := Buffer;
end;

function HasDetachedParam(): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), '/DETACHED=1') = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function RelaunchDetached(): Boolean;
var
  CmdLine: String;
  Script: String;
  ResultCode: Integer;
  RequestedDir: String;
begin
  Result := False;
  { 不要用 cmdline 常量：Inno Pascal Script 的 ExpandConstant 不支持它（会抛异常）。
    这里硬编码完整的重定位参数，不再拼接 GetCmdTail()：GetCmdTail 会把 Inno 内部
    握手参数 /SL5=... 一并带进新命令行，导致重定位实例出现重复 /SL5、/VERYSILENT，
    属内部握手参数，虽本机实测可容忍但有理论风险（v0.7.10 遗留）。
    /AUTOUPDATE 必须保留：重定位实例仍以自动更新身份继续；/DETACHED=1 由本函数
    添加，InitializeSetup 据此防自脱离死循环，两者共同兜底。 }
  CmdLine := '"' + ExpandConstant('{srcexe}') + '"' +
    ' /AUTOUPDATE /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DETACHED=1';
  { Preserve the target selected by the running client.  Older code dropped
    /DIR while detaching through WMI, so the second installer instance fell
    back to a stale registry path and the shortcut kept launching the old
    copy. }
  RequestedDir := InstallerDirArgument();
  if RequestedDir <> '' then
    CmdLine := CmdLine + ' /DIR="' + RequestedDir + '"';
  if Trim(CmdLine) = '' then
  begin
    Log('Detached relaunch skipped: command line unavailable.');
    Exit;
  end;
  { 让新实例等 2 秒再启动：给当前实例时间释放 Inno 的安装器互斥锁，
    否则新实例可能被判定为“安装程序已在运行”而直接退出。 }
  CmdLine := 'cmd.exe /c timeout /t 2 /nobreak >nul & ' + CmdLine;
  CmdLine := EscapeSingleQuotes(CmdLine);
  Script := 'Invoke-CimMethod -ClassName Win32_Process -MethodName Create ' +
    '-Arguments @{CommandLine=''' + CmdLine + '''} | Out-Null';
  if Exec(ExpandConstant('{sys}') + '\WindowsPowerShell\v1.0\powershell.exe',
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + Script + '"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := (ResultCode = 0);
end;

function InitializeSetup(): Boolean;
var
  RequestedDir: String;
begin
  InstallerTestModeEnabled := CompareText(InstallerTestModeValue, '1') = 0;
  Result := True;
  { v0.7.8：内更新时本安装器是被 StudyCheck.exe（PyInstaller onefile）以子进程拉起的，
    它因此处在父进程 kill-on-close 的 Job 里。旧客户端仍然这样启动我们（它的代码里
    只有普通 Popen），所以即使安装器自己不用 /T，父进程被 taskkill 后 Job 关闭
    也会连带杀掉安装器 —— 这就是“更新秒闪退”的另一条路径（M2）。
    这里先用 WMI 以“脱离 Job”的方式重启自己（带 /DETACHED=1 防死循环），本实例立即退出；
    WMI 不可用时保持原行为，不阻断手动双击安装。 }
  if IsAutoUpdate() and (not InstallerTestModeEnabled) and (not HasDetachedParam()) then
  begin
    if RelaunchDetached() then
    begin
      Log('Installer relaunched detached from the parent job.');
      Result := False;
      Exit;
    end;
    Log('Detached relaunch unavailable; continuing in the current process.');
  end;
  Result := ValidateInstallerTestRoot();
  if Result and InstallerTestModeEnabled then
  begin
    RequestedDir := InstallerDirArgument();
    if (RequestedDir <> '') and
      (not IsInstallerTestTargetAllowed(RequestedDir)) then
    begin
      Log('Test installer rejected an out-of-root /DIR target.');
      if not WizardSilent then
        MsgBox('这是测试安装包，只能安装到指定临时目录。', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

function IsAutoUpdate(): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), '/AUTOUPDATE') = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

procedure InitializeWizard();
begin
  AutoUpdateMode := IsAutoUpdate() and (not InstallerTestModeEnabled);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
var
  ExistingDir: String;
begin
  Result := False;
  if AutoUpdateMode and (PageID = wpSelectDir) then
  begin
    if RegQueryStringValue(HKCU, RegSubKey, 'InstallDir', ExistingDir) then
    begin
      Result := FileExists(ExistingDir + '\system\StudyCheck.exe');
    end;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  TargetDir: String;
  NormalizedDir: String;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and
     (not IsInstallerTestTargetAllowed(WizardForm.DirEdit.Text)) then
  begin
    MsgBox('这是测试安装包，只能安装到指定临时目录。', mbError, MB_OK);
    Result := False;
    Exit;
  end;
  if (CurPageID = wpSelectDir) and (not AutoUpdateMode) and
     (not InstallerTestModeEnabled) then
  begin
    TargetDir := WizardForm.DirEdit.Text;
    NormalizedDir := RemoveBackslashUnlessRoot(TargetDir);
    if (FileExists(AddBackslash(NormalizedDir) + 'system\StudyCheck.exe')) or
       (CompareText(ExtractFileName(NormalizedDir), 'StudyCheck') = 0) then
    begin
      WizardForm.DirEdit.Text := NormalizedDir;
    end
    else
    begin
      WizardForm.DirEdit.Text := AddBackslash(NormalizedDir) + 'StudyCheck';
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  TaskKillResult: Integer;
begin
  Result := '';
  if not IsInstallerTestTargetAllowed(WizardDirValue) then
  begin
    Result := '这是测试安装包，只能安装到指定临时目录。';
    Exit;
  end;

  { Restart Manager cannot always close the frozen one-file executable and
    its embedded browser children. Stop that process tree before files are
    replaced so an in-app update does not show the misleading retry dialog. }
  { v0.7.8：绝对不能用 /T。安装器是 StudyCheck.exe 的子进程，/T 会连坐杀掉
    整棵进程树（包括安装器自己），这就是“更新时秒闪退”的直接原因。
    v0.7.8 客户端已经改用 WMI 让安装器脱离 PyInstaller 的 Job，
    这里只按镜像名结束 StudyCheck.exe 本身即可。 }
  if not InstallerTestModeEnabled then
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'),
      '/F /IM StudyCheck.exe', '', SW_HIDE, ewWaitUntilTerminated,
      TaskKillResult);
    Sleep(500);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { 保护学习数据：删除开始前把 user_data 挪到安装目录的同级目录（不在待删目录树内），
    卸载结束后挪回。老版本遗留的「删整个安装目录」卸载记录因此碰不到学生数据。 }
  if CurUninstallStep = usUninstall then
    ProtectUserDataOnUninstall();
  if CurUninstallStep = usPostUninstall then
    RestoreUserDataAfterUninstall();
end;
