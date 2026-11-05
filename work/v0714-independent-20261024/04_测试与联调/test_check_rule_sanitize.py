import sys, pathlib
root = pathlib.Path(__file__).parent
sys.path.insert(0, str(root.parent / '03_前端'))

from workflows.task_config_generate import sanitize_check_rule  # noqa: E402

cases = [
    # (输入, 期望移除循环条款)
    ("已运行一次 AI 自查，并根据建议至少修改过一次；最终内容由本人确认", True),
    ("三个填写项都不为空；学习总结不少于80字；运行一次 AI 自查并根据建议至少修改一次；最终内容由本人确认。", True),
    ("三个填写项都不能为空。学习总结不少于80字。AI 建议只能用于辅助修改，最终答案必须由学生本人确认。", False),
    ("", False),
]
fail = 0
for text, should_strip in cases:
    out = sanitize_check_rule(text)
    has_circular = ("自查" in out and "修改" in out and "不要求" not in out) if out else False
    if should_strip:
        ok = out and not has_circular
    else:
        ok = (out == text.strip(" ；;。\n")) or (not text and not out)
    print(("PASS" if ok else "FAIL"), "|", text[:48] or "(空)", "->", out[:60] or "(空)")
    fail += 0 if ok else 1

# 关键：不能把"不要求提供"这类否定句删掉
neg = "自查只评估本次提交的内容，不要求提供“已修改过”的证据。"
if sanitize_check_rule(neg).strip() == "":
    print("FAIL | 否定句被误删")
    fail += 1
else:
    print("PASS | 否定句保留")

print(f"\n===== 自查规则清洗测试: {'全部通过' if fail == 0 else str(fail) + ' 失败'} =====")
sys.exit(1 if fail else 0)
