# StudyCheck 微信联系人备注统一任务｜AI 完整交接

更新日期：2026-11-01  
任务状态：身份映射和修改预览已完成；微信中文备注自动写入尚未解决  
接管目标：让新的 AI 无需阅读历史对话即可继续技术验证、完成修改并交付报告

## 1. 用户最终要求

统一 StudyCheck 学习平台相关学生的微信联系人备注。

最终格式固定为：

`年级｜学校简称｜专业简称｜姓名｜【学习平台】`

示例：

`26级｜新华｜计科｜黄思曼｜【学习平台】`

规则：

- 年级写成 `26级`、`25级`，不能写“2026届”。
- 学校和专业允许使用统一简称。
- 字段顺序不得调整。
- 学习小组不写进微信备注，只写进分类报告。
- 身份字段不完整、联系人匹配不唯一时不得猜测修改。
- 用户不接受逐人手工修改、坐标点击、OCR、微信降级和直接修改微信数据库。

## 2. 标准简称

学校：

- 广州新华学院 → 新华
- 广州工商学院 → 广工商
- 广州理工学院 → 广理
- 广州航海学院 → 广航
- 佛山大学 → 佛大

专业：

- 计算机科学与技术 → 计科
- 软件工程 → 软工
- 网络工程 → 网工
- 电气工程及其自动化 → 电气
- 电子信息工程 → 电信
- 通信工程 → 通信
- 人工智能 → 人工智能
- 物联网工程 → 物联网
- 机械设计制造及其自动化 → 机制
- 智能制造工程 → 智能制造
- 电子商务 → 电商
- 数据科学与大数据技术 → 大数据
- 集成电路设计与集成系统 → 集成电路

注意：“电子”“电子信息”“电信”不能随意互换。没有专业全称证据时先列为待核实。

## 3. 必须先读取的文件

### 3.1 任务交接与故障资料

1. `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\05_文档\WorkBuddy_微信备注统一接管_20261101.md`
2. `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\05_文档\StudyCheck_微信备注_写入故障报告_20261101.md`
3. `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\05_文档\StudyCheck_微信标准备注与分类_20261101_修订版.md`
4. `C:\Users\hong2\WorkBuddy\2026-10-29-17-21-34\Codex提问_微信备注写入失败.md`

### 3.2 权威名单与身份数据

1. `D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx`
2. `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调\个人作业逐集版_清单.json`
3. `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调\个人作业MD汇总_逐集版_20261030.md`

### 3.3 微信联系人缓存与预览

目录：

`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调\wechat_remark_backup`

重点文件：

- `contacts-cache.json`：读取到的 695 个联系人缓存。
- `preview-20261101.json`：身份映射与拟修改预览。
- `apply-*.json`：修改前备份与执行记录。

## 4. 当前工具和运行环境

微信：

- 版本：4.1.15.56
- 系统：Windows 11
- 微信已登录
- 控件树物化后根节点：`mmui::MainWindow`

已验证的本地环境：

`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\.tools\wechat-mcp-eval`

虚拟环境：

`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\.tools\wechat-mcp-eval\.venv`

底层库：`pyweixin`

控件树物化工具：

`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\.tools\wechatauto-replica-eval\tools\wake_uia.py`

物化参数：RVA `0xB39C9D8`，将内存字节从 0 改为 1。

现有执行器：

`C:\Users\hong2\WorkBuddy\2026-10-29-17-21-34\wx_remark_runner.py`

旧待修脚本：

`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\.tools\wechat-mcp-eval\tools\standardize_studycheck_remarks.py`

旧脚本曾使用错误格式，禁止未经检查直接执行 `--apply`。

## 5. 已完成的工作

- 成功读取 695 个微信联系人并缓存。
- 成功读取联系人资料页中的昵称、备注、微信号和地区。
- 已生成身份映射、修改预览和分类报告。
- 当前确认 21 人资料完整、具备修改条件。
- 6 人缺少专业信息，暂时不得修改。
- 64 名名单学生未匹配到微信联系人。
- 已将联系人分为计算机学习小组、电子学习小组、产品经理学习小组、教师及协作、待核实等类别。
- 没有向任何联系人或群发送消息。
- 没有修改“佛大曾亚光教授”。

## 6. 需要纠正的旧备注

此前 5 个联系人已被写成不符合最终规则的旧格式，需要优先纠正：

- `新华26人工创新 陈柱睿/学习平台`
- `广航26物联网 利佳瑜/学习平台`
- `广理26电气 汤锵华/学习平台`
- `广理26机制 黄奕童/学习平台`
- `新华26计科创卓 黄思曼/学习平台`

其中黄思曼是当前单人技术验证对象。

当前备注：

`新华26计科创卓 黄思曼/学习平台`

目标备注：

`26级｜新华｜计科｜黄思曼｜【学习平台】`

## 7. 已确认的技术事实

最新单人冷启动复测结果：

- 控件树物化为 `mmui::MainWindow`：成功。
- 打开黄思曼资料页：成功，约 5.8 秒。
- 打开“设置备注和标签”编辑窗：成功，约 11.5 秒。
- 编辑窗内存在两个 Edit：
  - Edit[0] 当前值为黄思曼旧备注，是备注框。
  - Edit[1] 当前值为空，是标签框。
- 根据当前值动态定位备注框，唯一匹配：成功。
- 调用 `set_text(TARGET)` 后立即回读：仍是原备注，完全没有变化。
- 测试已取消，没有保存空值或错误内容。

因此可以确定：

- 不是联系人搜索错误。
- 不是打开了错误资料页。
- 不是 `found_index=0` 指向错误控件。
- 真正失败点是微信 4.1.15.56 的 `mmui::XLineEdit` 拒绝 UIA ValuePattern 写入中文。

## 8. 已经排除的方案

以下方法均已实际测试失败，不要重复消耗时间：

- `edit.set_text()`
- `edit.iface_value.SetValue()`
- Ctrl+V
- Shift+Insert
- Ctrl+Shift+V
- SendInput + `KEYEVENTF_UNICODE`
- WM_CHAR
- WM_SETTEXT
- 右键粘贴
- 普通 Unicode 键盘注入

已知有效但不足以解决中文输入：

- Ctrl+A
- Delete
- 输入 ASCII，例如 `abc123`

用户明确禁止：

- 鼠标坐标批量点击
- OCR/图像识别路线
- 直接修改微信本地数据库
- 降级微信
- 让用户手工逐个修改

## 9. 下一步唯一低风险实验：IME Composition

下一位 AI 应先尝试 Windows Imm32 输入法组合字符串提交，不要直接研究批量修改。

原理：

- 让正确的备注框获得真实焦点。
- 清空旧值并确认编辑框为空。
- 使用顶层“设置备注和标签”窗口 HWND 获取 IME Context。
- 调用 `ImmSetCompositionStringW` 设置目标中文字符串。
- 调用 `ImmNotifyIME(... CPS_COMPLETE ...)` 提交组合字符串。
- 立即读取备注框。
- 只有回读与目标完全相同才允许保存。
- 失败必须 Esc 取消。

关键 Win32 常量：

```python
SCS_SETSTR = 0x0009
NI_COMPOSITIONSTR = 0x0015
CPS_COMPLETE = 0x0001
```

核心调用结构：

```python
import ctypes
from ctypes import wintypes
from time import sleep
import pyautogui

CURRENT = "新华26计科创卓 黄思曼/学习平台"
TARGET = "26级｜新华｜计科｜黄思曼｜【学习平台】"

imm32 = ctypes.WinDLL("imm32", use_last_error=True)

ImmGetContext = imm32.ImmGetContext
ImmGetContext.argtypes = [wintypes.HWND]
ImmGetContext.restype = wintypes.HANDLE

ImmReleaseContext = imm32.ImmReleaseContext
ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
ImmReleaseContext.restype = wintypes.BOOL

ImmSetCompositionStringW = imm32.ImmSetCompositionStringW
ImmSetCompositionStringW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
]
ImmSetCompositionStringW.restype = wintypes.BOOL

ImmNotifyIME = imm32.ImmNotifyIME
ImmNotifyIME.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
]
ImmNotifyIME.restype = wintypes.BOOL

SCS_SETSTR = 0x0009
NI_COMPOSITIONSTR = 0x0015
CPS_COMPLETE = 0x0001

# remark_edit 和 edit_window 由现有导航代码取得。
# 必须先确认 remark_edit.get_value() == CURRENT。

remark_edit.click_input()
sleep(0.5)
pyautogui.hotkey("ctrl", "a")
pyautogui.press("delete")
sleep(0.3)

if remark_edit.get_value() != "":
    raise RuntimeError("备注框没有清空，停止实验")

hwnd = int(edit_window.handle)
if not hwnd:
    raise RuntimeError("无法取得编辑窗口 HWND")

himc = ImmGetContext(hwnd)
if not himc:
    pyautogui.press("esc")
    raise RuntimeError("ImmGetContext 返回 0")

try:
    buffer = ctypes.create_unicode_buffer(TARGET)
    byte_length = len(TARGET.encode("utf-16-le"))

    ok_set = ImmSetCompositionStringW(
        himc,
        SCS_SETSTR,
        ctypes.cast(buffer, wintypes.LPVOID),
        byte_length,
        None,
        0,
    )

    ok_complete = ImmNotifyIME(
        himc,
        NI_COMPOSITIONSTR,
        CPS_COMPLETE,
        0,
    )
finally:
    ImmReleaseContext(hwnd, himc)

sleep(1.0)
actual = remark_edit.get_value()

if actual != TARGET:
    pyautogui.press("esc")
    raise RuntimeError(
        f"IME 提交失败，已取消；实际值={actual!r}"
    )

print("编辑框回读一致，才允许点击完成并再次验证")
```

实施注意：

- Python 与微信必须处于相同权限等级。
- 测试时使用微软拼音。
- `mmui::XLineEdit` 子控件没有可用 HWND，应使用顶层编辑窗口 HWND。
- 如果 `ImmGetContext` 返回 0，可以读取 `GetForegroundWindow()`，但必须验证当前前台窗口确实是“设置备注和标签”。
- 本实验只允许测试黄思曼一人，不得循环。

## 10. IME 实验的判断分支

### 10.1 如果成功

1. 编辑框立即回读必须等于 TARGET。
2. 定位并点击真实“完成”按钮。
3. 重新打开黄思曼资料页验证备注。
4. 关闭并重新打开微信后再验证持久化结果。
5. 再选择第二名资料完整的学生进行单人测试。
6. 两人均成功后才编写小批量执行方案。
7. 每批最多 5 人，逐人保存前后值和验证结果。

### 10.2 如果失败

停止普通 UI 自动化写入，不得继续重复相同路径。

说明当前微信的 Qt/TSF 输入链路同时过滤或拒绝：

- UIA ValuePattern
- 剪贴板粘贴
- 普通 SendInput Unicode
- IMM32 Composition

下一阶段只能评估带签名的虚拟 HID 键盘方案。该方案需要驱动安装和安全评估，不能未经用户确认直接实施。

## 11. 第一批可执行名单

当前报告中资料完整的 21 人：

1. 张智文
2. 李洁梅
3. 梁文铨
4. 廖晓熙
5. 樊浩轩
6. 汤锵华
7. 许愿
8. 黄奕童
9. 利佳瑜
10. 吕沁瑶
11. 吕雨书
12. 吴奕枫
13. 李宇航
14. 林嘉轩
15. 梁培杰
16. 许炜昊
17. 郭良玺
18. 麦梓聪
19. 黄品溢
20. 黄思曼
21. 龙静怡

不得先全量执行。必须先完成黄思曼单人验证。

## 12. 暂不修改名单

以下人员缺少专业或身份字段，不得猜测：

- 黄恩琪
- 陈子珊
- 黄君御
- 黄宇
- 冯思语
- 廖一涵

名单外疑似学生也不得根据昵称直接修改，必须先补齐权威身份映射。

## 13. 特殊联系人

`佛大曾亚光教授` 必须保留原名。

原因：后续 17:00 自动通报任务可能依赖该联系人名称。若未来确需修改，必须同步更新自动发送配置并重新验证，当前任务不处理。

## 14. 数据备份要求

每次执行前保存：

- 微信号（如可读取）
- 昵称
- 原备注
- 目标备注
- 姓名
- 年级
- 学校简称
- 专业简称
- 身份来源
- 执行状态

修改后保存：

- 实际回读值
- 验证时间
- 成功或失败
- 失败原因

任何修改必须能够根据备份恢复原备注。

## 15. 停止条件

出现以下任一情况立即停止并取消当前编辑：

- 当前联系人搜索结果不唯一。
- 微信退出登录或主窗口消失。
- 当前资料页身份与预期不一致。
- 备注框无法唯一定位。
- 清空旧值失败。
- 写入后回读与目标不一致。
- 连续两人保存后验证失败。
- 微信出现安全提示。
- 当前前台窗口无法确认。
- 输入法或窗口焦点状态不可确认。

停止后保留日志和现场，不得改用数据库直写、坐标点击或 OCR。

## 16. 最终验收标准

- 每个成功联系人严格符合最终五字段格式。
- 身份字段均有可靠来源。
- 每人写入后完成资料页回读验证。
- 微信重启后备注仍然存在。
- 没有改错联系人。
- 21 人均有成功、失败或跳过的明确结果。
- 6 名资料不完整者没有被猜测修改。
- `佛大曾亚光教授` 保持原名。
- 没有向任何联系人或群发送消息。
- 最终生成执行报告：

`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\05_文档\StudyCheck_微信标准备注与分类_20261101_最终执行版.md`

报告至少包括：

- 成功人数
- 失败人数
- 跳过人数
- 待核实人数
- 每人的原备注
- 目标备注
- 实际回读值
- 身份数据来源
- 验证时间
- 失败原因
- 是否需要人工处理

## 17. 给接管 AI 的直接任务

请先完整阅读本交接文档和第 3 节列出的四份任务/故障文件，不要重新尝试已经排除的方法。基于现有执行器增加一个仅针对黄思曼的 `--ime-single` 测试模式，使用 Windows Imm32 Composition 提交完整目标备注。写入后必须先在编辑框内回读；不一致立即 Esc 取消，禁止保存。若编辑框回读一致，再保存并通过资料页及微信重启完成两轮验证。成功后才设计每批最多 5 人的执行方案；失败则停止普通 UI 自动化，输出 IMM32 调用返回值、Windows last error、焦点窗口、输入法状态和实际回读值，并评估是否值得进入签名虚拟 HID 键盘路线。不得修改微信数据库、不得坐标点击、不得 OCR、不得降级微信、不得发送消息。

---

## 18. 2026-11-01 18:30 结案更新（已解决，勿再重复排错）

**原判断「微信拒绝 UIA ValuePattern / 剪贴板 / Unicode 注入」不成立。真实原因有两个，都不是输入被拦：**

1. **备注框硬上限 32 单位**（ASCII 计 1，汉字/全角计 2）。实测：注入 40 个 `a` 保留 32；40 个 `中` 保留 16。
   原格式 `年级｜学校｜专业｜姓名｜【学习平台】` 需 36–42 单位，21 人全部超限，物理上写不进去。
2. **`mmui::XLineEdit` 无独立 HWND**，且 `ImmGetContext(编辑窗)` 返回 0（该窗口无 IMM32 上下文，走 TSF）。
   所以第 9 节的 IMM32 Composition 方案在本机必然失败，勿再尝试。

**有效写入路径（已批量验证 19/19）：** 向「设置备注和标签」**顶层窗口 HWND** 发 `PostMessageW(WM_CHAR, ch, 1)`，
Qt 在顶层消息循环里把字符路由给焦点控件。无需 IMM、无需剪贴板、无需真实键盘。

**最终格式（用户已确认 C 方案，因 32 单位限制）：**

`年级|学校简称|专业简称|姓名|学习平台`　例：`26级|新华|计科|黄思曼|学习平台`

**执行器：**

- `C:/Users/hong2/WorkBuddy/2026-10-29-17-21-34/wx_remark_batch.py` —— 单进程批量，人均约 10–11 秒，逐人回读验证。
- `wx_remark_ime_single.py` —— 单人探针/诊断工具（`--diag` 出完整 Win32/IME 状态）。
- `wx_remark_report.py` —— 汇总生成最终执行版报告。

**当前结果：** 19 人已改并验证；梁培杰、廖晓熙因 34 单位超限待定口径；6 人缺专业、64 人未匹配微信；`佛大曾亚光教授` 未动。
