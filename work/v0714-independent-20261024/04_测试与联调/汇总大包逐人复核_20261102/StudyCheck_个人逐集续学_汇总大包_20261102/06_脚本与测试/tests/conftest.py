# -*- coding: utf-8 -*-
"""前端回归的临时目录隔离。

问题（2026-10-24 定位）：
    pytest 默认把每次会话的 basetemp 建在 ``%TEMP%\\pytest-of-<user>\\pytest-N`` 下，
    并在下次会话开始时把超出保留数量的历史目录打包成 ``garbage-*`` 再整目录删除。
    本机这份缓存已攒了几十个 ``garbage-*``（单个目录上千文件），批量删除会被环境的
    安全删除钩子拦下，pytest 因此以退出码 1 收尾、且不再打印 ``N passed`` 汇总行——
    测试全绿却显示成失败。

    注意：把 ``tmp_path_retention_policy`` 设成 ``none`` 不是解法。pytest 在
    ``TempPathFactory.getbasetemp()`` 里对 ``policy == "none"`` 取 ``keep = 0``，
    等于每次会话都把全部历史目录删一遍，反而更糟。

解法：
    每次会话显式给一个**新的短路径** basetemp。pytest 走 ``_given_basetemp`` 分支，
    目录不存在就不会触发删除；名字短，是为了不让测试里的长路径用例（V10 课程名 +
    视频标题）因为临时根太深而顶到 Windows 260 字符上限——那是测试环境造成的假失败，
    实盘安装目录比这浅得多。

    显式传了 ``--basetemp`` 的调用方（CI、脚本）不受影响。
"""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path


def pytest_configure(config) -> None:
    if getattr(config.option, "basetemp", None):
        return
    root = Path(tempfile.gettempdir()) / f"psc{uuid.uuid4().hex[:8]}"
    try:
        root.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        # 建不出来就退回 pytest 默认行为，不让基础设施把整轮测试带崩。
        return
    config.option.basetemp = str(root)
