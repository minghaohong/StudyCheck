# SC-22 干净机矩阵可行性评估（2026-12-01）

> 评估人：Muse 子代理｜分支 release/0.13.0，HEAD b423cca｜评估时间 2026-12-01 16:16–16:25（CST）
> 范围：只评估 + 出方案。**没有跑 66 格，没有编数据，没有装虚拟机软件，没有改任何系统配置，没有提交 git，没有动生产，没有碰令牌，没有碰 docs/handover/*，没有改 PDF_COVERAGE_20261201.json/.md。**
> 口径：任务书 F6（6 个虚拟机快照 M1–M6）为准；任务简报“Hyper-V 4 + 实机 2”不采用。

## 0. 结论先行

**凑不齐。6 台干净机环境当前 0 台就绪。**

- Hyper-V、Windows Sandbox：MING 是 Windows 11 家庭中文版，功能根本不存在，装不上（不是没开，是没有）。
- VirtualBox、VMware、Docker：全都没装，注册表、程序目录、虚拟机目录三项皆无。
- 磁盘够、内存逐台跑够用、硬件虚拟化实测可用——缺的不是硬件，是 hypervisor 软件 + 6 份系统镜像/授权 + 6 个快照。
- **SC-22-1、SC-22-2 维持 BLOCKED**（理由见 §4）；SC-22-4（P0 否决）仍 PASS，不受影响。
- 候选包不是瓶颈：`--plan` 预检 9/9 PASS，安装包与便携包哈希与 12:29 构建记录一致。

## 1. 逐项实查（命令 + 原始输出 + 结论）

全部命令均为 2026-12-01 16:16–16:25 经 SSH 在 MING 上实跑，默认 shell 为 cmd，单次均在 20 秒内完成。

### 1.1 系统版本：Windows 11 家庭中文版

命令：

```text
powershell -NoProfile -Command "(Get-CimInstance Win32_OperatingSystem).Caption; ..."
```

输出：`Microsoft Windows 11 家庭中文版`

结论：家庭版。Hyper-V 与 Windows Sandbox 是专业版及以上才有的功能，家庭版没有安装入口——这两条路在 MING 上直接堵死，不是“开一下功能”能解决的。

### 1.2 Hyper-V：功能不存在，服务未安装

命令：

```text
powershell -NoProfile -Command "Write-Output ('HyperV=' + (Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -ErrorAction SilentlyContinue).State)"
sc query vmms
```

输出：

```text
HyperV=
[SC] EnumQueryServicesStatus:OpenService 失败 1060：指定的服务未安装
```

结论：`HyperV=` 为空表示该可选功能在当前系统里不存在；Hyper-V 虚拟机管理服务（vmms）报错 1060（服务未安装）。与 `docs/evidence/candidate-package-0.13.0-20261201.md` §5 “无 Hyper-V 服务”独立互证。

### 1.3 Windows Sandbox：功能不存在

命令：

```text
powershell -NoProfile -Command "Write-Output ('Sandbox=' + (Get-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -ErrorAction SilentlyContinue).State)"
```

输出：`Sandbox=`（空，即功能不存在）

结论：Windows Sandbox 同样不可用。另：`Containers=` 亦为空（容器功能未装）。

### 1.4 VirtualBox：未装

命令：`where VBoxManage`，另查 `C:\Program Files\Oracle\VirtualBox\VBoxManage.exe`、`C:\Users\hong2\VirtualBox VMs`、注册表 `HKLM\SOFTWARE\Oracle\VirtualBox`

输出：`where` 报“用提供的模式无法找到文件”；exe 路径、虚拟机目录、注册表项三项均不存在（无回显）。

结论：未安装，无任何残留虚拟机目录。

### 1.5 VMware：未装

命令：`where vmware`，另查 `C:\Program Files (x86)\VMware\VMware Workstation\vmware.exe`、`C:\Program Files (x86)\VMware\VMware Player\vmplayer.exe`、注册表 `HKLM\SOFTWARE\VMware, Inc.`

输出：`where` 报找不到文件；Workstation / Player 路径、注册表项均不存在。

结论：未安装。

### 1.6 Docker：未装（且即使装了也跑不了安装包）

命令：`where docker`，另查 `C:\Program Files\Docker\Docker\Docker Desktop.exe`

输出：`where` 报找不到文件；Docker Desktop 路径不存在。

结论：未安装。另按任务口径确认：Windows 容器跑不了 .exe 图形安装包，Docker 本来也不是这条矩阵的承载方案——缺它不影响结论，只是顺带确认“没有”。

### 1.7 CPU 与固件虚拟化：WMI 标志与实测矛盾，以实测为准

命令：

```text
powershell -NoProfile -Command "... (Get-CimInstance Win32_Processor).VirtualizationFirmwareEnabled; ... SecondLevelAddressTranslationExtensions ..."
(Get-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform).State
wsl --list --verbose
wsl --exec echo WSL_OK
```

输出：

```text
VirtFW=False
SLAT=False
VMPlatform=Enabled
NAME              STATE           VERSION
* Ubuntu-24.04    Stopped         2
WSL_OK
```

结论：

- WMI 读到的 `VirtualizationFirmwareEnabled=False`、`SLAT=False`，与实测矛盾——WSL2（Ubuntu-24.04，版本 2）能正常启动并执行命令（`WSL_OK`），WSL2 的 hypervisor 必须靠硬件虚拟化才能跑，说明硬件虚拟化实际可用。
- 因此 WMI 这两个标志**不可单独作为“固件已关”的判据**（可能原因：该标志在已启用虚拟化平台的机器上读取口径不一致；未进 BIOS 核实，不下定论）。实践意义：Type-2 hypervisor（VirtualBox/VMware）没有已证实的固件层阻拦，装上之后大概率能跑，最终以装完实测为准。
- CPU：Intel Core Ultra 5 338H；内存 31.5 GB；逻辑处理器 12 个。

### 1.8 磁盘：C: 不够，D:/E:/F:/G: 够

命令：`powershell -NoProfile -Command "Get-Volume | Select-Object DriveLetter, FileSystemLabel, FileSystem, Size, SizeRemaining | Format-Table -AutoSize"`

输出：

```text
DriveLetter FileSystemLabel FileSystem          Size SizeRemaining
----------- --------------- ----------          ---- -------------
          C Windows         NTFS        317089378304   15845888000
          G （游戏盘）       NTFS       1000202039296  852208873472
          E （游戏SSD）      NTFS        500091056128  102816518144
          D Data            NTFS        705638166528  279445782528
          F （备份文件）      NTFS       1000202039296  413590614016
```

结论：C: 仅剩 15,845,888,000 字节（约 14.8 GiB），**虚拟机绝对不能放 C:**；D: 约 260 GiB 空闲、E: 约 95.8 GiB、F: 约 385 GiB、G: 约 794 GiB。6 台 Windows 虚拟机按每台系统盘 25–40 GB + 快照开销估算，总计约 200–350 GB，G: 单盘即够，D: 也够（见 §2 核算）。

### 1.9 现有虚拟机 / 快照：无

排查：无 hypervisor 软件（§1.4、§1.5）、无 Hyper-V 服务与数据目录（§1.2）、无 VirtualBox 虚拟机目录（§1.4）。未发现任何 M1–M6 快照或现成虚拟机。

结论：0/6 台就绪，无快照可复用。本次未做全盘 .vhdx/.vmdk/.vdi 文件搜索（耗时大、且无 hypervisor 的前提下搜到文件也无承载方），如需补查可单列一次全盘搜索。

### 1.10 候选包：已就绪，不是瓶颈

见附录 A：`clean_machine_matrix.py --plan --version 0.13.0` 预检 9/9 PASS，安装包与便携包哈希与 12:29 构建记录逐字节一致。

## 2. 容量核算（够不够 6 台）

| 资源 | 现状 | 6 台需求（估算） | 结论 |
|---|---|---|---|
| 磁盘 | G: 794 GiB / F: 385 GiB / D: 260 GiB 空闲；C: 14.8 GiB | 每台 Win11 系统盘 25–40 GB，6 台 + 快照约 200–350 GB | 够，放 G:（或 D:），禁放 C: |
| 内存 | 31.5 GB | M6 定额 4 GB；其余未定额，按 4–8 GB/台计，6 台同时跑需 24–48 GB + 宿主开销 | 同时全开不够；**逐台跑 + 跑完恢复快照够用** |
| CPU | Ultra 5 338H，12 逻辑处理器 | 单台虚拟机 2–4 核 | 逐台跑够用 |
| 硬件虚拟化 | WSL2 实测可用（§1.7） | VirtualBox/VMware 需 VT-x | 无已证实的固件阻拦，装完实测为准 |

## 3. 缺什么（缺 6/6 台）

| # | 缺项 | 说明 |
|---|---|---|
| 1 | Hypervisor 软件（二选一） | VirtualBox 7 或 VMware Workstation（二者皆无，需新装；装软件属系统配置变更，按主机铁律须铭浩先点头） |
| 2 | Windows 系统镜像 | M1/M2/M4/M5/M6 用 Win11，M3 用 Win10（无 WebView2）；镜像来源待确认（微软官方 ISO / 评估镜像） |
| 3 | Windows 授权 | 6 台虚拟机的激活来源待确认（评估版 90 天期限 / 已有授权复用 / 另购），本次未定 |
| 4 | 每台按矩阵口径的配置 | M2 中文用户名标准用户账号；M4 一款国产杀软（具体哪款未定）+ Defender 开启；M5 系统代理 + 下行限速 1Mbps（代理源可用 MING 现有 Clash Verge 7897，限速方式待定）；M6 内存 4 GB 且先装 0.12.1 再升级 |
| 5 | 6 个快照 M1–M6 | 每台干净态快照 + snapshot_id 填入矩阵；目前 0 个 |
| 6 | 执行人力与签字 | 执行人、独立复跑人、质量签字（冯思语）、发版签字四栏皆空（矩阵文件 12:36 版签字栏仍为“待填”） |

另：反馈通道（plan §6 阻塞项 7，无正式反馈通道回执）仍未解，与干净机无关，SC-22-2 的 feedback_id 全空有一半原因在此——即使机器齐了，feedback_id 仍需反馈通道落地才能填。

## 4. SC-22-1/2 维持 BLOCKED 的理由

- SC-22-1（每候选版本一份矩阵报告，6 行 × 11 步）：66 格仍全 NOT RUN。**卡住的原因已经变了**：11:01 的 BLOCKED 核实写的是“候选包不存在”；到 12:36，候选包已打好、预检 9/9 PASS，矩阵模板已生成——现在卡的是**6 台干净机 0 台就绪**，没有机器可装包，66 格无一格可填。
- SC-22-2（每格三态判定）：同上，无机器 → 无判定可做。
- SC-22-3（每格附反馈编号）：66 格 feedback_id 全空；干净机缺失 + 反馈通道未通，双重原因。
- SC-22-4（P0 不通过否决发版）：仍 PASS，不受本次评估影响。
- 解锁顺序：干净机就绪（§5 任选一方案落地）→ 按执行计划跑满 66 格 → 回填 feedback_id → 四栏签字 → 结论 GO/NO-GO。

## 5. 凑齐方案（只给方案，不擅自定）

### 方案 A（推荐）：MING 装 VirtualBox，建 6 台虚拟机

- 做法：铭浩点头后，在 MING 上装 VirtualBox 7（个人使用免费）；Win11 镜像建 M1/M2/M4/M5/M6（M6 内存限 4 GB，M2 用中文标准用户，M4 另装一款国产杀软，M5 配代理 + 限速 1 Mbps），Win10 镜像建 M3（确认未装 WebView2）；每台打干净态快照；逐台跑 11 步，跑完恢复快照。虚拟机磁盘放 G:（794 GiB 空闲）。
- 先决条件：铭浩点头装软件；Windows 镜像与授权来源确认；M4 杀软选定；M5 限速方式确认。
- 成本：软件 0 元；授权待确认；耗时约半天搭环境 + 6 台 × 15 分钟跑矩阵。
- 风险：VirtualBox 与 WSL2 共存（7.x 支持 Hyper-V 后援模式，需装完实测）；镜像下载耗时；评估版授权 90 天期限。
- 决定人：铭浩（装软件 + 授权）。

### 方案 B：MING 装 VMware Workstation

- 与 A 同构，换 VMware Workstation（个人免费政策以安装时官方口径为准，需核实）。其余镜像、授权、快照、逐台跑均同 A。
- 决定人：铭浩。A/B 二选一即可，不必两个都装。

### 方案 C：云上开 6 台 Windows 虚拟机

- 做法：Azure / AWS / 腾讯云等按量开 6 台 Windows 虚拟机，传安装包上去跑矩阵；跑完释放。
- 优点：不动 MING，不装软件，不占本地磁盘。
- 缺点：要花钱（费用按厂商价目核算，本次未估）；M3 的 Win10 桌面版镜像云上未必有（云厂商多为 Server 版）；M5 代理 + 限速、M4 国产杀软在云上的复现方式与本地不同，口径需另定；170 MB 安装包需上传。
- 决定人：主控 / 铭浩（花钱 + 口径）。

### 方案 D：改矩阵口径（需冯思语 / 主控定）

- D1 同一台虚拟机打 6 次快照轮换：省磁盘省内存，但 M3（Win10）与 M6（4 GB）仍是不同底子，轮换约等于重建，省得有限。
- D2 简报口径“Hyper-V 4 + 实机 2”：MING 没有 Hyper-V，等于没解决，不推荐。
- D3 降格为 1 台干净虚拟机 + 系统还原点跑 6 轮配置：口径大改，需任务书修订，且还原点不如快照干净。
- 以上任一改动都需修订任务书/执行计划，不由本评估擅自定。

### 方案 E：借真机

- 做法：向实验室 / 同学借 Windows 真机凑 M1–M6 中的几台。
- 现状：身边无闲置 Windows 真机（荣耀笔记本已退役、旧小米送修中、腾讯云是 Linux 服务器），借到的机器也没有快照，干净态靠重装 / 系统还原，执行成本高、口径需改。
- 决定人：铭浩 / 冯思语。仅作备选。

## 附录 A：`clean_machine_matrix.py --plan` 输出（2026-12-01 16:20 实跑）

工具位置：`源码工作区/v0714-independent-20261024/tools/verify/clean_machine_matrix.py`（仓库根没有 `tools/verify/`，脚本在源码工作区里；任务所写路径按此理解）。

本次用 `--out %TEMP%\sc22-plan-20261201` 把模板写到 MING 临时目录，**未写入 `docs/evidence/`，仓库未动**。跑前跑后 `git status --short docs/evidence/SC-22/` 一致（两处 M 为 12:36 工作区已有改动，非本次产生）。

预检输出（原文，中文乱码处已按 --help 与源码还原）：

```text
候选版本           = 0.13.0
通道               = stable
源码 VERSION        = 0.13.0
[PASS] 源码 VERSION：VERSION 与候选版本一致：0.13.0
APP_VERSION         = 0.13.0
[PASS] APP_VERSION：APP_VERSION 与候选版本一致：0.13.0
installer          = D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheckSetup-v0.13.0.exe
installer.sha256   = 057022cc919eea9988b4ff8b5f00ab3eaa2d446c15e6a115fec077669e44f419
installer.size     = 172895559
[PASS] 安装包：StudyCheckSetup-v0.13.0.exe（172895559 字节，sha256 057022cc919eea99…）
portable           = D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.13.0-portable.zip
portable.sha256    = 410a8c00898b12026e1f2dfb88a3b8f57aaa25a5d17ca5011dc0d0368b685efd
portable.size      = 185324605
包内版本标记       = 0.13.0
[PASS] 包内版本标记：system/version.json 的 version 与候选版本一致：0.13.0
manifest.version   = 0.13.0
[PASS] 更新清单：清单 version 与候选版本一致，哈希/大小无冲突：0.13.0
[PASS] 前置文件 bootstrap.ps1：干净机装环境用，一条命令建虚拟环境+装依赖
[PASS] 前置文件 requirements-lock.txt：依赖锁文件，版本与 CI 一致
[PASS] 前置文件 docs/smoke_checklist.md：SC-21 的 11 步冒烟清单（操作/期望现象/出错时看什么日志）；尚未合入真源，执行前须先合入
[PASS] 前置文件 docs/release_gate.md：SC-21 的发版门禁清单（P0 清单出处）；尚未合入真源，执行前须先合入
预检结论：PASS（PASS 9 / FAIL 0 / BLOCKED 0，共 9 项）
已写入矩阵模板：C:\Users\hong2\AppData\Local\Temp\sc22-plan-20261201\clean-machine-matrix-0.13.0.json
已写入矩阵模板：C:\Users\hong2\AppData\Local\Temp\sc22-plan-20261201\clean-machine-matrix-0.13.0.md
矩阵：6 行 x 11 步 = 66 格，NOT RUN 66 格，结论 BLOCKED
```

模板与仓库内 12:36 版 `docs/evidence/SC-22/clean-machine-matrix-0.13.0.md` 逐行 diff 仅两处不同：生成时间（12:36 → 16:20），以及口径段一行——12:36 版写“该文件已于 2026-12-01 03:15 合入真源”，本次工具新生成的仍写“该文件尚未合入真源”。说明 12:36 版那一行是人工改过的，工具 `render_markdown` 里还硬编码着旧文案；预检里两文件判 PASS 只因文件存在，与文案无关。下一轮修工具文案即可，不影响本次 BLOCKED 结论（本次未改工具）。

## 附录 B：复现命令清单

```text
ssh hong2@100.112.31.66 "powershell -NoProfile -Command \"(Get-CimInstance Win32_OperatingSystem).Caption; (Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V).State; (Get-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM).State; (Get-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform).State; (Get-CimInstance Win32_Processor).VirtualizationFirmwareEnabled; (Get-CimInstance Win32_Processor).Name; [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1); (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors\""
ssh hong2@100.112.31.66 "where VBoxManage & where vmware & where docker & where wsl & sc query vmms"
ssh hong2@100.112.31.66 "powershell -NoProfile -Command \"Get-Volume | Select-Object DriveLetter, FileSystemLabel, FileSystem, Size, SizeRemaining | Format-Table -AutoSize\""
ssh hong2@100.112.31.66 "wsl --list --verbose & wsl --exec echo WSL_OK"
ssh hong2@100.112.31.66 "powershell -NoProfile -Command \"Get-ChildItem 'D:\Dev\StudyCheck' -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'v0714-independent-20261024') } | ForEach-Object { py -3 (Join-Path $_.FullName 'v0714-independent-20261024\tools\verify\clean_machine_matrix.py') --plan --version 0.13.0 --root (Join-Path $_.FullName 'v0714-independent-20261024') --out %TEMP%\sc22-plan-20261201 }\""
```

注记：

- SSH 公式与 TOOLS.md 一致（tailnet-proxy 3130 端口、`-o UserKnownHostsFile=/home/hatch/.ssh/known_hosts`，cmd 为默认 shell）；单次 exec 均控制在 20 秒内。
- 执行中遇到的小坑：含中文路径的命令走 SSH 命令行会乱码，本次 --plan 改用 PowerShell 按 ASCII 目录名 `v0714-independent-20261024` 定位工程根，绕开了中文路径；另 `py -3` 与 `python` 均为 Python 3.14.10。
- 证据文件读取方式：矩阵脚本、矩阵报告、执行计划、BLOCKED 核实、SC-22 核查表、候选包收口均先 scp 回本机再读，未凭印象写。
