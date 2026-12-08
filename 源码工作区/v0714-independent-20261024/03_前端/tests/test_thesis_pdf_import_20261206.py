"""回归：论文导入支持 PDF（2026-12-06 设计 + staging）。

背景：论文导入只接受 docx/txt/md，前端 accept + 白名单双重拦死 PDF，
后端 import_from_file 也没有 PDF 分支。产品决策后才落盘；本测试锁住
staging 补丁的行为：

  1) 后端：两页中文 PDF → 标题/正文/页数都提出来，正文带 [第 N 页] 标记；
  2) 后端：101 页 PDF → 只提前 100 页，truncated 为真；
  3) 后端：空白页 PDF（扫描版的最小复现）→ 中文 ValueError，提示含扫描版/OCR；
  4) 后端：损坏字节 → 中文 ValueError；
  5) 回归：.md 仍按原路解析；
  6) 前端源码锚点：thesis.js 白名单/alert/确认框页数、index.html accept/文案。

测试用 PDF 全部由本文件现场生成（纯 Python：zlib 压缩内容流 +
( ... ) Tj 文本算子，中文走单字节自定义编码 + /ToUnicode CMap，
与 Word/WPS 导出的真实论文 PDF 同一形态），不依赖任何外部
文件，学生真实姓名学号不进仓库。

只碰论文板块自己的解析函数，不写任何数据。
"""
from __future__ import annotations

import base64
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _pdf_escape(raw: bytes) -> bytes:
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _make_pdf(pages: list[list[str]]) -> bytes:
    """生成最小合法 PDF：每页若干行，每行一个 (text) Tj。

    中文走“单字节自定义编码 + /ToUnicode CMap”——与 Word/WPS 导出的
    真实论文 PDF 同一形态（子集化字体 + ToUnicode 映射），pypdf 靠
    CMap 把字节码解回中文。内容流用 FlateDecode，同样是常见形态。
    """
    # 给每个不同字符分配一个单字节码（跳过 ( ) \\ 换行回车，避免转义歧义）。
    forbidden = {0x0A, 0x0D, 0x28, 0x29, 0x5C}
    char_to_code: dict[str, int] = {}
    next_code = 1
    for lines in pages:
        for line in lines:
            for ch in line:
                if ch not in char_to_code:
                    while next_code in forbidden or next_code > 0xFF:
                        next_code += 1
                    char_to_code[ch] = next_code
                    next_code += 1
    n_pages = len(pages)
    page_nums = [5 + 2 * i for i in range(n_pages)]
    content_nums = [6 + 2 * i for i in range(n_pages)]
    objs: list[tuple[int, bytes]] = []
    objs.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    kids = " ".join(f"{n} 0 R" for n in page_nums)
    objs.append((2, f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode("ascii")))
    objs.append((3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                    b"/Encoding /WinAnsiEncoding /ToUnicode 4 0 R >>"))
    cmap_lines = [
        b"/CIDInit /ProcSet findresource begin",
        b"12 dict begin",
        b"begincmap",
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        b"/CMapName /Adobe-Identity-UCS def",
        b"/CMapType 2 def",
        b"1 begincodespacerange",
        b"<01> <FF>",
        b"endcodespacerange",
        f"{len(char_to_code)} beginbfchar".encode("ascii"),
    ]
    for ch, code in sorted(char_to_code.items(), key=lambda kv: kv[1]):
        cmap_lines.append(f"<{code:02X}> <{ord(ch):04X}>".encode("ascii"))
    cmap_lines += [b"endbfchar", b"endcmap", b"CMapName currentdict /CMap defineresource pop", b"end", b"end"]
    cmap_stream = b"\n".join(cmap_lines)
    objs.append((4, b"<< /Length " + str(len(cmap_stream)).encode("ascii") +
                 b" >>\nstream\n" + cmap_stream + b"\nendstream"))
    for i, lines in enumerate(pages):
        parts = [b"BT /F1 18 Tf 72 720 Td"]
        for j, line in enumerate(lines):
            raw = bytes(char_to_code[ch] for ch in line)
            parts.append(b"(" + _pdf_escape(raw) + b") Tj")
            if j < len(lines) - 1:
                parts.append(b"0 -24 Td")
        parts.append(b"ET")
        stream = zlib.compress(b"\n".join(parts))
        objs.append((page_nums[i],
                     f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                     f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_nums[i]} 0 R >>".encode("ascii")))
        objs.append((content_nums[i],
                     b"<< /Length " + str(len(stream)).encode("ascii") +
                     b" /Filter /FlateDecode >>\nstream\n" + stream + b"\nendstream"))
    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for num, body in objs:
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_pos = len(out)
    max_num = max(n for n, _ in objs)
    out += f"xref\n0 {max_num + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for n in range(1, max_num + 1):
        out += f"{offsets[n]:010d} 00000 n \n".encode("ascii")
    out += (f"trailer\n<< /Size {max_num + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n").encode("ascii")
    return bytes(out)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def test_thesis_pdf_import_20261206() -> None:
    checks = []

    def check(name: str, cond: bool) -> None:
        checks.append((name, cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    from services import thesis_service as ts

    print("=== A. 两页中文 PDF：标题/正文/页数 ===")
    pdf = _make_pdf([
        ["运算放大器的负反馈",
         "摘要：本文讨论运算放大器负反馈电路的基本原理。"],
        ["引言：负反馈能稳定放大增益、降低非线性失真。",
         "结论：合理引入负反馈可显著改善放大器性能。"],
    ])
    parsed = ts.import_from_file("运算放大器的负反馈.pdf", _b64(pdf))
    check("标题取自正文首行", parsed.get("title") == "运算放大器的负反馈")
    check("正文含第 1 页内容", "负反馈电路的基本原理" in parsed.get("body", ""))
    check("正文含第 2 页内容", "降低非线性失真" in parsed.get("body", ""))
    check("正文带第 1 页标记", "[第 1 页]" in parsed.get("body", ""))
    check("正文带第 2 页标记", "[第 2 页]" in parsed.get("body", ""))
    check("页数 == 2", parsed.get("page_count") == 2)
    check("source_format == pdf", parsed.get("source_format") == "pdf")
    check("未截断", parsed.get("truncated") is False)
    check("字数统计正确", parsed.get("char_count") == len(parsed.get("body", "")))

    print("=== B. 101 页 PDF：只提前 100 页 ===")
    many = _make_pdf([[f"第{i}页内容"] for i in range(1, 102)])
    parsed_many = ts.import_from_file("长论文.pdf", _b64(many))
    check("总页数 == 101", parsed_many.get("page_count") == 101)
    check("truncated 为真", parsed_many.get("truncated") is True)
    check("正文含第 100 页", "[第 100 页]" in parsed_many.get("body", ""))
    check("正文不含第 101 页", "[第 101 页]" not in parsed_many.get("body", ""))
    check("正文含第 100 页内容", "第100页内容" in parsed_many.get("body", ""))

    print("=== C. 空白页 PDF（扫描版最小复现）：明确报错 ===")
    blank = _make_pdf([[]])
    try:
        ts.import_from_file("扫描版.pdf", _b64(blank))
        check("空白 PDF 应抛 ValueError", False)
    except ValueError as exc:
        check("空白 PDF 抛 ValueError", True)
        check("提示提到扫描版/OCR", ("扫描版" in str(exc) or "OCR" in str(exc)))

    print("=== D. 损坏字节：明确报错 ===")
    try:
        ts.import_from_file("坏的.pdf", _b64(b"not a pdf at all"))
        check("损坏 PDF 应抛 ValueError", False)
    except ValueError as exc:
        check("损坏 PDF 抛 ValueError", True)
        check("提示可照做（重新导出）", "重新导出" in str(exc))

    print("=== E. 回归：.md 仍按原路解析 ===")
    sample = "# 运算放大器的负反馈\n摘要：本文讨论运算放大器负反馈电路的基本原理。\n"
    parsed_md = ts.import_from_file("测试论文.md", _b64(sample.encode("utf-8")))
    check("md 标题仍解析", parsed_md.get("title") == "运算放大器的负反馈")
    check("md 正文仍解析", "负反馈" in parsed_md.get("body", ""))
    check("md source_format == text", parsed_md.get("source_format") == "text")
    check("md page_count == 0", parsed_md.get("page_count") == 0)

    print("=== F. 前端源码锚点 ===")
    base = Path(__file__).resolve().parents[1]
    js = (base / "web_ui_probe" / "thesis.js").read_text(encoding="utf-8")
    check("thesis.js 白名单含 pdf", "'pdf'" in js)
    check("thesis.js alert 文案含 PDF", "PDF（.pdf）文件" in js)
    check("thesis.js 确认框显示页数", "parsed.page_count" in js)
    html = (base / "web_ui_probe" / "index.html").read_text(encoding="utf-8")
    check("index.html accept 含 .pdf", 'accept=".docx,.txt,.md,.markdown,.pdf"' in html)
    check("index.html 提示文案含 PDF", "PDF（.pdf）" in html)

    failed = [n for n, ok in checks if not ok]
    assert not failed, f"失败项：{failed}"
    print(f"\n总计: {len(checks)} 项全部通过")
