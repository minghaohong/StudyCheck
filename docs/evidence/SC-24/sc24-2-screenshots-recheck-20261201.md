# SC-24-2 复核证据 · 三种窗口宽度截图无错位（难度档位）（2026-12-01）

- 复核人：SC-24 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（难度档位仅 600 一张，缺 1440/900）→ **本次复核：PASS**
- 依据文件：`docs/evidence/SC-24/difficulty_selector_1440.png` /
  `difficulty_selector_900.png` / `difficulty_selector_600.png`

## 结论

三张难度档位截图真实存在、确为本项要求的难度选择器截图；本次逐张目视，
三档下选择器均无重叠、无溢出、无错位。判 **PASS**。

## 三张图核对（本次 scp 拉回本机逐张目视，非只看文件名）

| 文件 | 大小 | sha256（前 16 位） | 目视结果 |
|---|---|---|---|
| `docs/evidence/SC-24/difficulty_selector_1440.png` | 857337 B | `0367f6afe1239f3f` | 双栏；徽标“A 档”+ 说明“基础巩固：按任务顺序完成即可，适合打好基础。”清晰可读；选择器 A/B/C 三钮一排，A 高亮选中，无重叠、无溢出 |
| `docs/evidence/SC-24/difficulty_selector_900.png` | 501331 B | `f375fc69a2cf6f64` | 单栏（侧栏收成图标）；徽标、说明、选择器三钮均清晰，A 高亮，无重叠、无溢出 |
| `docs/evidence/SC-24/difficulty_selector_600.png` | 327244 B | `ccdaf0275ef2c107` | 汉堡菜单；徽标、说明、选择器三钮均清晰，A 高亮，无重叠、无溢出 |

三张图均为 Chrome headless 实拍（证据称 `shot_selector.py` + 本地 http.server
127.0.0.1:8901，`--virtual-time-budget=8000`；尺寸与证据所称 857337 / 501331 /
327244 逐字节一致）。

## 选择器实现与测试（本次独立跑）

```text
cwd: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端
命令：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests/test_difficulty_selector.py -q
结果：1 passed in 0.07s，退出码 0
命令：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests -q
结果：358 passed in 11.16s，退出码 0
```

说明：证据称前端全量“357 通过”，本次实跑为 358 通过（+1，仍全绿）。
多出 1 项应为另一 worker 并行新增的测试，待主控确认；不影响本项结论。
`test_difficulty_selector.py` 与 `app.js` 在工作区为未提交状态（`??` / `M`），
验证针对工作区现状。

## 既有问题（非本项，不扣分）

- 三张图顶栏问候语首字轻微裁切（1440/900 可见“→天，继续稳稳完成学习”），
  证据已记为既有老问题，本次未动顶栏 CSS。
- 图顶“Codex 状态读取失败”“同步失败 09:51”是无后端环境的 API 404/501，
  不是布局问题。
- 三张图未入库：`.gitignore` 有 `*.png`，只存工作区；长期留存需给
  `docs/evidence/SC-24/*.png` 加例外或另存，待主控定。

## 剩余动作

截图入 git 例外待主控定；SC-24 #3/#4 学生试用仍 BLOCKED（不在本项内）。

## 未碰

红级文件（`index.html`、`web_desktop_app.py` 等）、`app.js`（另一 worker 正在做
前端接线，本复核只读未改）、生产服务与数据库、令牌：均未动；未提交 git。
