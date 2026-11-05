"""Create the answer-free Markdown view shown to students."""

from __future__ import annotations

import re


PRIVATE_ANSWER_HEADING = re.compile(
    r"^\s{0,3}(#{1,6})\s*(?:标准答案|参考答案|答案解析|教师参考|评分参考)(?:\s|$|[:：])",
    re.IGNORECASE | re.MULTILINE,
)
INLINE_ANSWER = re.compile(
    r"^(\s*(?:(?:[-*+]|\d+[.)])\s*)?(?:\*{0,2})?(?:标准答案|参考答案|答案)(?:\*{0,2})?\s*[:：])\s*.*$",
    re.IGNORECASE | re.MULTILINE,
)
ANSWER_PLACEHOLDER = " [提交后由教师反馈]"


def student_markdown(markdown: str) -> str:
    """Remove teacher-only answer sections without changing the source file."""
    output: list[str] = []
    skipped_level: int | None = None
    in_fence = False
    for line in str(markdown or "").splitlines(keepends=True):
        if re.match(r"^\s*(```|~~~)", line):
            in_fence = not in_fence
            if skipped_level is None:
                output.append(line)
            continue
        if not in_fence:
            heading = re.match(r"^\s{0,3}(#{1,6})\s+", line)
            if skipped_level is not None:
                if heading and len(heading.group(1)) <= skipped_level:
                    skipped_level = None
                else:
                    continue
            private = PRIVATE_ANSWER_HEADING.match(line)
            if private:
                skipped_level = len(private.group(1))
                continue
            inline = INLINE_ANSWER.match(line.rstrip("\r\n"))
            if inline:
                ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
                output.append(f"{inline.group(1)}{ANSWER_PLACEHOLDER}{ending}")
                continue
        if skipped_level is None:
            output.append(line)
    return "".join(output)
