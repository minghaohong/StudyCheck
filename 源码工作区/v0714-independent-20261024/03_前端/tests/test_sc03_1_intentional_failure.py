"""SC-03-1 verification probe: intentionally failing test.

Purpose: verify that a failing test turns the PR red and unmergeable.
Delete with the branch after verification; never merge.
"""


def test_sc03_1_intentional_failure():
    assert False, "SC-03-1 intentional failure probe (delete with branch)"
