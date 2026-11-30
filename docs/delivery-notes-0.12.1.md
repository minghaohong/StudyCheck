# StudyCheck 0.12.1 交付说明（可复现数字）

> 日期：2026-12-01
> 仓库：`D:\Dev\StudyCheck`（采集时分支 `release/0.13.0`）
> 源码根：`源码工作区/v0714-independent-20261024`
> 口径：本文件只记录 0.12.1 历史版本的已核实数字与复算方法；**不代表 0.13.0 已上线**。0.13.0 仍处「已做好、待上线」冻结状态，未向生产部署、未动生产库。
> 0.12.1 的发布事实引用自 `CHANGELOG.md`：2026-11-21 17:55 正式发布（修复版，不加新功能），tag `v0.12.1` = `fe16ef1`。

## 一、版本：三处一致，均为 0.12.1

证据：`docs/evidence/SC-02/version-consistency.txt`（2026-12-01 只读核实）

| 位置 | 值 |
|---|---|
| `03_前端/storage/_build_version.py`：`APP_VERSION` | `0.12.1` |
| `03_前端/VERSION` | `0.12.1` |
| `03_前端/update_manifest.json`：`version` | `0.12.1` |
| 便携包内 `system/version.json` | `0.12.1`（2108 条目录项） |

复算命令（仓库根目录，Git Bash）：

```bash
grep -n "APP_VERSION" 03_前端/storage/_build_version.py
cat 03_前端/VERSION
python -c "import json;print(json.load(open('03_前端/update_manifest.json'))['version'])"
python -c "import zipfile;z=zipfile.ZipFile('release安装包/StudyCheck-v0.12.1-portable.zip');print(z.read('system/version.json'))"
```

## 二、产物哈希与大小：与清单一致

证据：`docs/evidence/SC-02/version-consistency.txt`；发布记录见 `CHANGELOG.md` 2026-11-21 17:55 条目。

| 产物 | 大小（字节） | SHA-256 |
|---|---|---|
| `release安装包/StudyCheck-v0.12.1-portable.zip` | 178806232 | `1ff2fe11efa37c18a55be7ea1a38e78559c465bdd564f9a14b5dec069aa25845` |
| `release安装包/StudyCheckSetup-v0.12.1.exe` | 166387523 | `6d0ca0aca51a593fde9ff928bddafc3f7f87c84395c8762e49ac0e0352a5c006` |

清单字段（`03_前端/update_manifest.json`）：`portable_sha256`、`portable_size_bytes`（178806232）、`installer.sha256`、`installer.size`（166387523）与实测一致；`updated_at = 2026-11-21 18:18:26+08:00`，产物 mtime 为 11-21 18:09（构建先于写清单，顺序合理）。

复算命令（仓库根目录，Git Bash）：

```bash
sha256sum release安装包/StudyCheck-v0.12.1-portable.zip release安装包/StudyCheckSetup-v0.12.1.exe
ls -l release安装包/ | grep 0.12.1
```

Windows PowerShell 等价命令：

```powershell
Get-FileHash .\release安装包\StudyCheck-v0.12.1-portable.zip -Algorithm SHA256
Get-FileHash .\release安装包\StudyCheckSetup-v0.12.1.exe -Algorithm SHA256
```

另可用清单校验脚本（工作根 `源码工作区/v0714-independent-20261024`，Python 为 `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`）：

```bash
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe tools\release\make_manifest.py --check-only
```

预期输出含：`VERSION = 0.12.1`、`channel = stable`、`effective version = 0.12.1`、`portable.sha256 = 1ff2fe11…9aa25845`、`installer.sha256 = 6d0ca0ac…52a5c006`，退出码 0。

## 三、gitleaks：全历史扫描无泄露

证据：`docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`（2026-12-01）

- 2026-12-01 03:24 全历史复扫：108 commits，约 124.82 MB，`EXIT=0`，`no leaks found`。
- `.gitleaksignore` 基线：SC-03 复跑时实查 215 行；同日 03:24 复扫后因 2 条负例 fixture 假值指纹加入，当前基线 **217 行**。新增指纹均来自 fixture / 日志验收样例的假值，不是真实凭据。
- 纪律：这些指纹仅作测试样例 / 负例 fixture 假值基线，不代表轮换义务解除；后续不得把真实凭据加入 `.gitleaksignore`，如发现疑似真实凭据必须单独处置并上报。

复算命令（仓库根目录）：

```bash
tmp/m1-gitleaks/gitleaks.exe detect --source . --log-opts=--all --report-format json -r tmp/verify_all_gitleaks.json
(Get-Content .gitleaksignore).Count   # PowerShell：查基线行数
```

预期：`no leaks found`，退出码 0。

## 四、本地 CI 复跑：六类作业全绿（2026-12-01 02:32–02:40）

证据：`docs/evidence/SC-03/local-ci-rerun-20261201.md`；原始日志在 `D:\Dev\StudyCheck\tmp\local-ci-rerun-20261201\`（每作业一个 `.log` + `summary.json` + `STATUS.txt`）。复跑基线：分支 `release/0.13.0`，HEAD `1c8bedd`，运行期间无新提交。

| 作业 | 结果 | 耗时 |
|---|---|---|
| 00 失败项精确复跑（6 个） | 6 passed, 0 failed | 4.2 秒 |
| 01 后端测试 | 518 passed | 158.9 秒 |
| 02 学生端全量 | 328 passed | 10.1 秒 |
| 03 联调全量 | 987 passed, 11 skipped, 4 subtests passed | 257.0 秒 |
| 04 版本一致性 | 通过（见第二节命令） | 0.3 秒 |
| 05a MD 正向（严格体检） | 1 份，ERROR 0，WARN 0 | 0.1 秒 |
| 05b MD 正向（远端核对） | 1 份，ERROR 0，WARN 0，远端校验通过 | 0.1 秒 |
| 05c MD 负向 | 退出码 1（预期：负向报红即通过），ERROR 2，WARN 1 | 0.2 秒 |
| 06 gitleaks | 104 commits scanned, no leaks found, findings 0 | 4.7 秒 |

Gate 1 结论（引用证据原文）：**本地 PASS，remote BLOCKED**——本地六类作业全部通过，上一轮 5 个测试失败全部消除；按任务要求，Gate 1 仍只能标「本地 PASS，remote BLOCKED」，不能判整门禁 PASS。remote 侧待主控确认。

复算命令（Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`；工作根 `源码工作区/v0714-independent-20261024`；测试专用假密钥 `DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production-…`，`DJANGO_DEBUG=false`，测试库指向系统临时目录，不碰仓库真实库文件）：

```bash
# 01 后端测试（工作目录：源码工作区/v0714-independent-20261024/02_后端/homework_web）
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard telemetry -v 1
# 02 学生端全量（工作根）
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest 03_前端\tests -q
# 03 联调全量（工作根）
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest 04_测试与联调\tests -q
# 06 gitleaks（仓库根）
tmp\m1-gitleaks\gitleaks.exe detect --source . --log-opts=--all --report-format json -r tmp\m1-gitleaks\local-ci-rerun-20261201.json --redact
```

## 五、范围声明

- 本文件所述数字均为 0.12.1 历史版本与 2026-12-01 本地复跑的实测值；**0.13.0 未发布、未上线**，不在本文件断言范围内。
- 复算时不 push、不 commit、不改 remote；不改 `.gitleaksignore`、`settings.py`、`urls.py`、`index.html`、`web_desktop_app.py`；不在结果里输出完整密钥。
