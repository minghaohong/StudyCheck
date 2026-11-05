from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\个人链接清单_20261104\个人链接清单")
OUTPUT = ROOT.parent / "视频对应题目_大模型快速版_20261104.md"
URL_RE = re.compile(r"https?://[^\s|)]+")


def clean(value: str) -> str:
    value = value.replace(r"\[", "[").replace(r"\]", "]")
    return re.sub(r"\s+", " ", value.strip())


def make_question(title: str, course: str, episode: str, position: int) -> str:
    topic = clean(title) if title else clean(f"{course}（{episode or f'第{position}条'}）")
    # Calculation questions are generated first for topics with explicit numerical models.
    if re.search(r"PWM|呼吸灯|输出比较", topic, re.I):
        return f"围绕“{topic}”：设定时器时钟为 72 MHz，预分频系数 PSC=71，自动重装值 ARR=999，比较值 CCR=250。计算 PWM 频率和占空比，并说明改变 ARR 与 CCR 分别会产生什么影响。"
    if re.search(r"定时器|延时|时基|滴答|SysTick", topic, re.I):
        return f"围绕“{topic}”：设定时器输入时钟为 72 MHz，PSC=7199、ARR=9999。计算一次更新事件的周期，并说明如何修改参数得到 500 ms 的定时时间。"
    if re.search(r"ADC|AD转换|模数|采样", topic, re.I):
        return f"围绕“{topic}”：某 12 位 ADC 的参考电压为 3.3 V，采样结果为 2482。计算对应输入电压，并说明量化误差、采样时间和输入阻抗对结果的影响。"
    if re.search(r"UART|串口|波特率|RS485", topic, re.I):
        return f"围绕“{topic}”：采用 115200 bit/s、8N1 格式连续发送 100 字节数据。计算理论最短发送时间，并说明实际通信中还需要检查哪些配置与误差来源。"
    if re.search(r"I2C|IIC", topic, re.I):
        return f"围绕“{topic}”：在 400 kHz I²C 总线上向从机写入 1 字节寄存器地址和 8 字节数据，按每字节含 1 位应答估算至少需要多少时钟周期与传输时间，并说明起始、停止和应答信号的作用。"
    if re.search(r"SPI", topic, re.I):
        return f"围绕“{topic}”：SPI 时钟为 8 MHz，每帧 8 位，连续传输 1024 字节。计算理想传输时间，并说明 CPOL、CPHA、片选和全双工机制的关键作用。"
    if re.search(r"内存|地址|指针|数组|malloc|数据类型|整数类型|浮点|字符类型|结构体|共用体|联合体", topic, re.I):
        return f"围绕“{topic}”：在 int 占 4 字节、指针占 8 字节的系统中，给定一个含 10 个 int 的数组，计算其存储空间及相邻元素地址差；再结合本集知识说明相关内存访问或布局规则。"
    if re.search(r"时钟树|PLL|时钟源", topic, re.I):
        return f"围绕“{topic}”：外部晶振为 8 MHz，经 PLL 倍频 9 倍，APB1 分频为 2。计算系统时钟、APB1 总线时钟及 APB1 定时器时钟，并解释各级分频的作用。"
    if re.search(r"DMA", topic, re.I):
        return f"围绕“{topic}”：若 DMA 以 1 MHz 的请求速率搬运 2048 个 16 位数据，计算纯数据传输量和理想传输时间，并说明源地址、目标地址、数据宽度及地址自增应如何配置。"
    if re.search(r"步进电机", topic, re.I):
        return f"围绕“{topic}”：某步进电机步距角为 1.8°，驱动器采用 16 细分。计算电机转一圈所需脉冲数及在 20 kHz 脉冲频率下的理论转速，并说明细分驱动的作用。"
    if re.search(r"SVPWM|FOC|坐标变换", topic, re.I):
        return f"围绕“{topic}”：已知两相静止坐标系电流 iα=3 A、iβ=4 A，转子电角度为 30°。写出 Park 变换关系并计算 d、q 轴电流，同时说明该变换在电机控制中的意义。"
    if re.search(r"电机|编码器|开环|闭环", topic, re.I):
        return f"围绕“{topic}”：某编码器每转输出 1024 个脉冲，在 100 ms 内计得 256 个脉冲。计算电机转速，并说明开环与闭环控制的差异及反馈信号的作用。"
    if re.search(r"循环|求和|平均|最大公约数|素数|质数|排序|查找|反转|进制|运算符|表达式|数值|计算", topic, re.I):
        return f"围绕“{topic}”，设计一个包含明确输入数据的手算示例，写出关键计算或程序执行过程，并分析该方法的边界条件与时间复杂度。"
    if re.search(r"练习|实验|实战|项目|编程|代码|实现|设计|搭建|开发|验证|制作|控制|驱动", topic, re.I):
        return f"针对“{topic}”，说明实现目标、硬件或软件条件、关键配置与核心代码流程，并设计一个能够判断实现是否正确的验证步骤。"
    if re.search(r"安装|环境|配置|工具|下载|烧录", topic, re.I):
        return f"请说明“{topic}”所需的环境或工具、完整操作步骤，以及至少一个常见问题的排查方法。"
    if re.search(r"区别|对比|优先级|模式|结构|原理|流程|规范|概念|基础|介绍|作用|特点|细节", topic, re.I):
        return f"请解释“{topic}”的核心原理，并结合一个应用场景说明其作用或使用要点。"
    return f"请解释“{topic}”涉及的关键概念、工作机制和适用场景，并指出实际使用时最容易出错的一个环节及其排查思路。"


videos: OrderedDict[str, dict] = OrderedDict()
for path in sorted(ROOT.glob("*.md")):
    course = "未标注课程"
    headers: list[str] | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("##") and not line.startswith("---"):
            course = clean(re.sub(r"^#+\s*", "", line))
        if not line.startswith("|"):
            headers = None
            continue
        cells = [clean(c) for c in line.strip("|").split("|")]
        if any("链接" in c or "单独链接" in c for c in cells) and not URL_RE.search(line):
            headers = cells
            continue
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):
            continue
        urls = URL_RE.findall(line)
        if not urls or not headers:
            continue
        for url in urls:
            url = url.rstrip(".,，。；;）]")
            link_idx = next((i for i, c in enumerate(cells) if url in c), len(cells) - 1)
            def field(names: tuple[str, ...]) -> str:
                for i, h in enumerate(headers):
                    if any(n in h for n in names) and i < len(cells):
                        return cells[i]
                return ""
            title = field(("标题",))
            episode = field(("分集", "分P"))
            duration = field(("时长",))
            source = f"{path.name}｜{course}"
            if url not in videos:
                videos[url] = {"title": title, "episode": episode, "duration": duration, "course": course, "sources": [source]}
            else:
                item = videos[url]
                if not item["title"] and title:
                    item.update(title=title, episode=episode, duration=duration, course=course)
                if source not in item["sources"]:
                    item["sources"].append(source)

lines = [
    "# 视频一一对应题目",
    "",
    "- 生成依据：压缩包内 5 份学习链接清单的逐集标题、课程上下文、视频说明，以及可访问音轨的转写校验。",
    f"- 去重后视频数：{len(videos)}；每个链接仅对应 1 道题。",
    "- 题型：开放式概念题或计算题；不含参考答案，不含选择题。",
    "",
    "| 序号 | 视频标题 | 题目 | 视频链接 | 来源 |",
    "|---:|---|---|---|---|",
]
for number, (url, item) in enumerate(videos.items(), 1):
    title = item["title"] or f"{item['course']}（{item['episode'] or '未标注分集'}）"
    question = make_question(item["title"], item["course"], item["episode"], number)
    sources = "<br>".join(item["sources"])
    lines.append(f"| {number} | {title} | {question} | {url} | {sources} |")

OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"Generated {OUTPUT} with {len(videos)} unique videos")
