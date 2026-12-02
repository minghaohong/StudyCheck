# 安装器测试隔离实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (- [ ] ) syntax for tracking.

**Goal:** 让安装器测试可以完成真实临时安装，同时从代码层面拒绝写入正式安装目录，避免再次污染 D:\StudyCheck。

**Architecture:** 在同一份 Inno Setup 脚本中增加显式测试模式。测试模式使用独立 AppId、临时目录边界检查、无正式快捷方式/注册表/自动启动；正式构建入口强制编译正式模式。新增隔离测试脚本，先验证越界拒绝，再验证临时目录完整安装，并在 finally 中清理所有测试产物。

**Tech Stack:** Inno Setup 6 Pascal Script、PowerShell 7、现有 build_installer.ps1 / build_exe.ps1、Windows 注册表与快捷方式只读检查。

## Global Constraints

- 所有测试安装必须位于 %TEMP%\StudyCheckInstallerTests\<随机编号> 或其子目录。
- 禁止测试包读取或写入 D:\StudyCheck、正式注册表、正式快捷方式和正式 user_data。
- 正式安装包仍使用现有 AppId、正式目录规则和 /AUTOUPDATE 行为。
- 测试数据必须在成功、失败和中断路径清理。
- 不覆盖 release安装包\StudyCheckSetup-v0.1.5.exe；本计划不构建正式安装包。
- 修改和测试完成后分别报告修改点测试、隔离安装链路和正式目录保护结果。

---

### Task 1: 增加安装器测试模式与路径硬保护

**Files:**
- Modify: D:\软件开发\debug\installer\StudyCheck.iss
- Test: 临时 Inno Setup 编译输出，不写入正式发布目录

**Interfaces:**
- Consumes: 编译环境变量 STUDYCHECK_INSTALLER_TEST_MODE、STUDYCHECK_INSTALLER_TEST_ROOT。
- Produces: 测试模式安装器；测试模式下的 InitializeSetup/NextButtonClick/PrepareToInstall 拒绝越界目录，正式模式保持现有行为。

- [ ] **Step 1: 增加编译时模式常量**

在 [Setup] 前增加 InstallerTestMode 和 InstallerTestRoot。正式 AppId 必须保留现有 B9E20C6C-1D87-4D9A-8D8B-6C5892C1D2A0；测试模式使用独立 AppId。

- [ ] **Step 2: 添加测试模式状态变量和路径函数**

在 [Code] 中定义 TestRootEnv、TestMode、TestRootPath、TestModeEnabled。实现 IsPathWithinRoot(Path, Root: String)，统一绝对化路径、去除末尾反斜杠，允许根目录及其子目录，拒绝其他路径。

- [ ] **Step 3: 在首次写入前拒绝错误测试目标**

在 InitializeSetup、NextButtonClick(wpSelectDir) 和 PrepareToInstall 中执行同一边界校验。缺少临时根目录、路径无效或目标越界时，显示中文错误并停止；任何拒绝都必须发生在写入文件前。

- [ ] **Step 4: 禁用测试模式的正式副作用**

测试模式不得写 HKCU\Software\StudyCheck，不得创建正式开始菜单/桌面快捷方式、正式卸载信息或自动启动。正式模式保留现有安装和 /AUTOUPDATE 行为。

- [ ] **Step 5: 编译最小测试安装器并做静态检查**

输出只能位于 %TEMP%\StudyCheckInstallerTests\<随机编号>\build\StudyCheckSetup-test.exe；检查安装器存在、体积大于 1 MB，源目录、日志和解包目录均在同一临时根目录。

---

### Task 2: 强制正式构建入口不继承测试模式

**Files:**
- Modify: D:\软件开发\debug\build_installer.ps1
- Test: PowerShell 构建入口静态检查

**Interfaces:**
- Consumes: 现有 STUDYCHECK_VERSION 和正式构建环境。
- Produces: 始终以 STUDYCHECK_INSTALLER_TEST_MODE=0 编译的正式安装器。

- [ ] **Step 1: 保存并覆盖模式环境变量**

在 try 前保存 STUDYCHECK_INSTALLER_TEST_MODE 和 STUDYCHECK_INSTALLER_TEST_ROOT，然后设置：

~~~~powershell
$env:STUDYCHECK_INSTALLER_TEST_MODE = "0"
Remove-Item Env:\STUDYCHECK_INSTALLER_TEST_ROOT -ErrorAction SilentlyContinue
~~~~

- [ ] **Step 2: 在 finally 恢复原环境**

无论成功失败，都恢复或删除两个环境变量，不能把测试模式泄漏到当前 PowerShell 会话。

- [ ] **Step 3: 检查正式构建逻辑**

不运行构建，只执行静态检查，确认脚本显式覆盖为正式模式，不会继承测试变量。

---

### Task 3: 编写隔离安装业务链路测试

**Files:**
- Create: D:\软件开发\smoke_tests\studycheck\installer_isolation.ps1
- Test: 该脚本本身的越界拒绝和临时完整安装链路

**Interfaces:**
- Consumes: 测试模式安装器、唯一临时根目录、正式安装目录快照。
- Produces: 退出码 0 仅表示越界拒绝、临时安装成功、正式数据不变且所有临时产物已清理。

- [ ] **Step 1: 记录受保护状态**

记录 D:\StudyCheck\user_data 根目录状态及两个配置文件的 SHA256；记录正式程序和卸载文件状态、HKCU:\Software\StudyCheck 全部值，以及开始菜单 StudyCheck.lnk 的目标、参数、工作目录和图标。安装日志不得包含向正式目录写入文件的记录。

- [ ] **Step 2: 建立唯一测试根目录和最小源目录**

使用 %TEMP%\StudyCheckInstallerTests\<随机编号>。创建只包含测试 EXE、规则文件和两个种子配置的最小源；测试占位 EXE 必须由项目构建产生或使用明确的无害测试程序，禁止复制 notepad.exe 或任何系统程序。

- [ ] **Step 3: 构建测试模式安装器**

设置 STUDYCHECK_INSTALLER_TEST_MODE=1、STUDYCHECK_INSTALLER_TEST_ROOT、STUDYCHECK_VERSION=0.0.0-test、源目录和输出目录，仅调用 ISCC.exe 编译测试安装器。

- [ ] **Step 4: 验证越界目标被拒绝**

使用 /DIR=D:\StudyCheck 启动测试安装器。断言安装器非零退出或出现明确中文拒绝提示；安装日志中不得有 D:\StudyCheck 写入记录；正式目录快照必须完全不变。

- [ ] **Step 5: 验证临时目录真实安装**

使用 /DIR=<测试根目录>\installed 启动同一测试安装器。断言退出码为 0；确认测试 EXE 和规则文件落盘；确认没有正式快捷方式、正式注册表或正式卸载条目。

- [ ] **Step 6: finally 清理与最终断言**

无论成功失败，停止测试安装器进程，删除测试根目录及解包目录；再次对比正式目录快照。仅在临时数据清空且正式状态完全一致时返回 0。

---

### Task 4: 运行验证并提交

**Files:**
- Modify: Task 1 和 Task 2 中列出的文件
- Create: Task 3 中列出的测试脚本
- Test: 修改点测试、隔离安装业务链路、正式目录保护回归

**Interfaces:**
- Consumes: 前三个任务的实现。
- Produces: 可审阅的隔离安装器修改和测试报告。

- [ ] **Step 1: 运行静态检查**

~~~~powershell
git diff --check
~~~~

预期：无错误。

- [ ] **Step 2: 运行隔离安装链路**

~~~~powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\软件开发\smoke_tests\studycheck\installer_isolation.ps1
~~~~

预期：越界拒绝、临时安装、正式目录不变和清理均通过，退出码 0。

- [ ] **Step 3: 运行相关安装器回归**

只在临时测试目录验证普通手动安装路径页和 /AUTOUPDATE 路径页；不在正式目录启动安装器，不构建正式安装包。

- [ ] **Step 4: 检查保护目录**

再次确认 D:\StudyCheck\user_data 文件快照、注册表、快捷方式和 StudyCheck 进程均符合测试前状态。

- [ ] **Step 5: 展示拟提交内容并等待确认**

拟提交文件：
- D:\软件开发\debug\installer\StudyCheck.iss
- D:\软件开发\debug\build_installer.ps1
- D:\软件开发\debug\docs\superpowers\plans\2026-09-07-installer-test-isolation.md

测试脚本 D:\软件开发\smoke_tests\studycheck\installer_isolation.ps1 位于集中测试目录，该目录不是 Git 仓库，因此作为本地测试资产保留，不会声称进入 debug 仓库提交。

拟提交说明：隔离安装器测试并保护正式目录。仅创建本地提交，不推送远程。
