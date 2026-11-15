"""名称归一化（``app/core/text.py``）回归。

背景：采集侧与房价侧曾各写一份正则，口径悄悄漂移——「万科城（一期）」在跨源去重
时被判成「万科城」，在房价匹配时却是「万科城一期」，同一个名字两条链路结论不同。

收敛到一份实现后，两侧共用同一套基础规则（NFKC 全半角、去标点空白、小写），
但**保留一处有意的分叉**：

- 去重（crawler）用宽松档：连括号内容一起剥，``万科城（一期）`` → ``万科城``，
  避免同一实体重复建行；
- 房价匹配（price）用严格档：只删括号字符、保留内容，``万科城（一期）`` →
  ``万科城一期``，与 ``万科城`` 不同键，避免把一期价格写到二期头上。

这组用例同时守住「基础规则一致」与「分叉方向正确」两件事。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.text import normalize_poi_name, normalize_poi_name_loose  # noqa: E402
from app.services import crawler  # noqa: E402
from app.services import price_crawl_service as price_svc  # noqa: E402

#: 覆盖：全角括号 / 半角括号 / 方括号 / 括号内容 / 空格 / 大小写 / 全角字母 /
#: 中英文标点 / 空值 / 非字符串（Mock、数字）
CASES = [
    "万科城",
    "万科城（一期）",
    "万科城(一期)",
    " 万科城（一期） ",
    "万科城 一期",
    "【深圳】科技园·支行",
    "招商银行（科技园支行）",
    " 招商银行(科技园支行) ",
    "招商银行[科技园支行]",
    "ＡＢＣ　房地产（深圳）有限公司",
    "MiXeD-Name_With.Punct",
    "",
    "   ",
    None,
    123,
    object(),
]


def _has_bracket(raw):
    return isinstance(raw, str) and any(c in raw for c in "（()[]【】")


def _is_subsequence(short, long):
    """short 的每个字符按序出现在 long 中（不要求连续）。

    用「子序列」而不是「子串」描述两档关系：剥掉括号内容后，括号前后的片段会直接
    拼接（``ＡＢＣ 房地产（深圳）有限公司`` → ``abc房地产有限公司``），此时宽松档
    并不是严格档 ``abc房地产深圳有限公司`` 的连续子串，但仍是它的有序子序列。
    """
    it = iter(long)
    return all(ch in it for ch in short)


@pytest.mark.parametrize("raw", CASES, ids=lambda v: repr(v)[:24])
def test_strict_and_loose_share_the_same_base_rules(raw):
    """基础规则只有一份：不含括号时两档结果必须一致，含括号时宽松档只多剥一步。"""
    strict = normalize_poi_name(raw)
    loose = normalize_poi_name_loose(raw)
    if not _has_bracket(raw):
        assert strict == loose
        return
    # 两档都不会在结果里留下括号字符（差异只在括号内容，不在括号符号）
    assert not any(c in strict for c in "（()[]【】")
    assert not any(c in loose for c in "（()[]【】")
    # 宽松档多剥了括号内容，因此剩下的字符必须是严格档结果里的有序子序列
    assert _is_subsequence(loose, strict), (loose, strict)


@pytest.mark.parametrize("raw", CASES, ids=lambda v: repr(v)[:24])
def test_entry_points_use_the_intended_tier(raw):
    """采集侧走宽松档、房价侧走严格档——分叉方向不能反。"""
    assert crawler._normalize_name(raw) == normalize_poi_name_loose(raw)
    assert price_svc.normalize_name(raw) == normalize_poi_name(raw)


def test_normalization_rules():
    # 严格档：删括号字符但保留内容，全角半角写法收敛到同一个键
    assert normalize_poi_name("万科城（一期）") == "万科城一期"
    assert normalize_poi_name("万科城(一期)") == "万科城一期"
    assert normalize_poi_name("万科城 一期") == "万科城一期"
    assert normalize_poi_name("招商银行（科技园支行）") == \
        normalize_poi_name(" 招商银行(科技园支行) ")
    # 宽松档：连括号内容一起剥掉，用于「同一实体的不同表述」合并
    assert normalize_poi_name_loose("万科城（一期）") == "万科城"
    assert normalize_poi_name_loose("【深圳】科技园·支行") == "科技园支行"
    # 全角字母/空格经 NFKC 收敛，标点与空白一律去掉，最后小写
    assert normalize_poi_name("ＡＢＣ　ＤＥＦ") == "abcdef"
    assert normalize_poi_name("MiXeD-Name_With.Punct") == "mixednamewithpunct"


def test_dirty_input_never_raises_and_returns_empty():
    """抓取主循环里调用：脏名称只能退化为「不可用」，绝不能让整轮任务崩掉。"""
    for raw in (None, "", "   ", 123, object(), b"bytes"):
        assert normalize_poi_name(raw) == ""
        assert normalize_poi_name_loose(raw) == ""


def test_price_match_hits_halfwidth_variant():
    """此前房价侧没做 NFKC，全角括号的写法会漏配；现在必须命中。"""
    class _Row:
        def __init__(self, name, district):
            self.name = name
            self.district = district
            self.is_active = True
            self.avg_price = None

    row = _Row("万科城（一期）", "龙岗区")
    index = price_svc.build_community_index([row])
    assert price_svc.match_community("万科城(一期)", "龙岗区", index) is row
    assert price_svc.match_community("万科城 一期", "龙岗区", index) is row
    assert price_svc.match_community(" 万科城（一期） ", "龙岗区", index) is row


def test_price_match_must_not_confuse_phases():
    """底线：一期/二期是两个小区，价格可差数千元，绝不能互相匹配（张冠李戴）。

    去重侧会把两者合并成同一键（宽松档），价格侧必须拒绝——这正是两档分叉存在的理由。
    """
    class _Row:
        def __init__(self, name, district):
            self.name = name
            self.district = district
            self.is_active = True
            self.avg_price = None

    phase1 = _Row("万科城（一期）", "龙岗区")
    phase2 = _Row("万科城（二期）", "龙岗区")
    index = price_svc.build_community_index([phase1, phase2])

    assert price_svc.match_community("万科城一期", "龙岗区", index) is phase1
    assert price_svc.match_community("万科城二期", "龙岗区", index) is phase2
    # 无期数的「万科城」两边都不该硬配（不做模糊猜测）
    assert price_svc.match_community("万科城", "龙岗区", index) is None
