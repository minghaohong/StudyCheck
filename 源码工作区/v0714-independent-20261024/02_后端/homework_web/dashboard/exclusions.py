"""网站侧统一排除口径（digest-caliber 轮，2026-12-10）。

与日报 EX 同源同构：~/workspace/digest_daily.py 的 EX（32 人）与
~/workspace/tools/wecom-aibot/student_data.py:45 的 EXCLUDED_NAMES。
改动任一处必须同步另外两处；tests_exclusions.py 会断言三处集合相等
（日报 EX 不在仓库里，测试读 VM 侧文件比对，见测试文件说明）。

身份键 = (学校, 姓名)，学校比对走 school_identity.normalize_school
（与 selectors.identity_key / audience.identity 同口径；洪铭浩云档案里
"广州新华学院、"这类带分隔符的写法归一后能对上）。

分母口径（2026-12-10 定）：网站分母向日报口径看齐——分母人口 = 谱系
在册（EX 排除后，日报 lineage_rows_kept，今晚 107 人）。只排除名字
而不统一分母人口时，网站分母会是 Profile 120 / 评审 140，仍对不上
日报 107；分母人口统一是比排除名单更大的改动，不在本模块内——
本模块只保证“被排除的 32 人不在任何分母/名单/目标人群里”。
2026-12-13 同步：日报/推送排除名单 12-11 起扩到 32 人（教授点名
退出等），网站此前仍是 11 人，三处集合已不一致；本轮补齐 21 人
（学校按谱系清单/云档案核定），三处重新相等。同步后网站
active_students() = 94（在册学生账号 117 - 名单内在册 21 - 空身份
账号 2），与日报分母 88 仍差 6：差的是人口维度——日报是谱系在册
（117 行谱系 - 名单内 29 = 88），网站是账号在册，两边各有对方
没有的人（网站多 25 名非谱系学生、日报多 19 名无账号学生，
重合 69），
不能靠排除名单硬凑成同一个数。

接线原则（与 C-website-side.md §3.1 一致）：
  ① 过滤发生在聚合/分母层，不在模板层隐藏；
  ② 不动原始记录读取（学生本人查自己记录、提交详情页仍能读到自己的
     历史行，历史不删；单人详情查询不走本模块）；
  ③ 身份键一律（学校，姓名）+ 学校归一，不用 user_id；
  ④ BoardStudent / StudentGroup 成员这类无 Profile 外键的名单，
     按（学校，姓名）匹配过滤。

已知残留（须数据清理或另定口径，不在本模块内硬编码）：
  - 洪铭浩的云档案/评审行里学校写成 "1" 或 "新华学院" 的行：学校归一
    对不上 "广州新华学院"，"1" 不是学校名、无法归一；这类行仍会出现在
    评审/云档案派生的分母里，须另做数据清理（见 tests_exclusions 的
    xfail 说明与报告）。
  - V11 名单（v11_roster.ROSTER）只有（编号，班级，姓名），没有学校：
    该处用姓名匹配（EXCLUDED_NAMES），只适用于这份 14 人已确认名单，
    见 roster_progress.py 接线注释。
"""
from __future__ import annotations

# 与日报 EX / 推送 EXCLUDED_NAMES 同构的 32 人（学校，姓名）。
EXCLUDED_IDENTITIES = frozenset({
    ("广州新华学院", "洪铭浩"),
    ("广州新华学院", "黄恩琪"),
    ("广州新华学院", "冯思语"),
    ("广州新华学院", "廖一涵"),
    ("广州新华学院", "黄君御"),
    ("广州新华学院", "梁培杰"),
    ("广州新华学院", "郭良玺"),
    ("广州新华学院", "龙静怡"),
    ("广州新华学院", "曾梓贤"),
    ("广州新华学院", "王楚灵"),
    ("广州新华学院", "许炜昊"),
    ("广州新华学院", "陈兴烨"),
    ("广州新华学院", "陈思绮"),
    ("广州新华学院", "黄品溢"),
    ("广州工商学院", "梁文铨"),
    ("广州工商学院", "萧诗琪"),
    ("广州航海学院", "盘梓茵"),
    ("广州航海学院", "张龙涛"),
    ("广州航海学院", "蔡均慧"),
    ("广州航海学院", "郑远龙"),
    ("广州航海学院", "郭俊杰"),
    ("广州航海学院", "黎张浩贤"),
    ("广州航海学院", "陈思玲"),
    ("广州航海学院", "何松徽"),
    ("佛山大学", "吴金镇"),
    ("佛山大学", "黄春蕾"),
    ("佛山大学", "卢永佳"),
    ("佛山大学", "何定佳"),
    ("佛山大学", "高熙竣"),
    ("广州理工学院", "陈涵"),
    ("广州理工学院", "蔡逸轩"),
    ("广东东软学院", "尹洋"),
})

# V11 名单专用：只有姓名，没有学校（见模块 docstring）。
EXCLUDED_NAMES = frozenset(name for _school, name in EXCLUDED_IDENTITIES)

# 已知学校别名（normalize_school 压不掉的真实别名；"1" 不在此列，
# 它不是学校名，见模块 docstring 的残留说明）。
# S3 数据清理（2026-12-11）：评审库里真实出现的 "新华"（24 行）、
# "广州新华"（翁群杰云档案）都是广州新华学院的写法，归一后才能对上排除名单
# 与分母；"广州新华学院、" 由 _norm_key 先剥首尾标点，已覆盖。
SCHOOL_ALIASES = {
    "新华学院": "广州新华学院",
    "新华": "广州新华学院",
    "广州新华": "广州新华学院",
}


def _norm_key(school, name):
    """(学校, 姓名) -> 归一化比对键：学校先查别名再归一，姓名 strip。

    注意：school_identity.normalize_school 不处理顿号等中文标点
    （"广州新华学院、" 归一后仍带 "、"），这里先剥掉首尾标点再归一。
    """
    from .school_identity import normalize_school

    raw = str(school or "").strip().strip("、，。；：；,.;: ")
    alias = SCHOOL_ALIASES.get(raw)
    key = normalize_school(alias if alias is not None else raw)
    return (key, str(name or "").strip())


_EXCLUDED_NORM_KEYS = frozenset(
    _norm_key(s, n) for s, n in EXCLUDED_IDENTITIES
)


def is_excluded(school, name) -> bool:
    """(学校, 姓名) 是否在全局排除名单里。学校写法先归一。"""
    return _norm_key(school, name) in _EXCLUDED_NORM_KEYS


def excluded_q():
    """Django Q 对象：Profile / BoardStudent 查询集用 .exclude() 过滤。"""
    from django.db.models import Q

    query = Q()
    for school, name in sorted(EXCLUDED_IDENTITIES):
        query |= Q(school_name=school, student_name=name)
    return query


def exclude_identities(identities):
    """身份集合差集：{(学校, 姓名)} -> 去掉被排除者（学校归一后比对）。"""
    identities = {(str(s or "").strip(), str(n or "").strip())
                  for s, n in (identities or [])}
    return {item for item in identities if not is_excluded(item[0], item[1])}


def _record_identity(record):
    if isinstance(record, dict):
        school = record.get("school_name", record.get("school", ""))
        name = record.get("student_name", record.get("name", ""))
    else:
        school = getattr(record, "school_name", getattr(record, "school", ""))
        name = getattr(record, "student_name", getattr(record, "name", ""))
    return school, name


def exclude_records(records):
    """评审记录列表过滤：去掉被排除者的行（学校归一后比对）。"""
    return [r for r in (records or [])
            if not is_excluded(*_record_identity(r))]


def exclude_profiles(queryset):
    """Profile 查询集过滤（.exclude(excluded_q()) 的简写）。"""
    return queryset.exclude(excluded_q())
