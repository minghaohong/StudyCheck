"""SC-03-1 验证探针：故意失败的测试.

用途：验证“失败测试 -> PR 红且不可合并”。验证完随分支一起删，不进主干。
"""


def test_sc03_1_intentional_failure():
    assert False, "SC-03-1 intentional failure probe (delete with branch)"
