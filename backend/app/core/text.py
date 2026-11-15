"""名称归一化：全系统唯一实现（跨源去重与房价匹配共用同一套基础规则）。

为什么必须收敛到一份
--------------------
同一个小区名在两条链路上被用来做判断：

1. ``crawler._find_cross_source``：这条 POI 是不是库里已有的那一条
   （决定「新增一行」还是「按字段融合进既有行」）；
2. ``price_crawl_service.match_community``：这条房价凭证该写到哪个小区
   （决定哪一行的均价被回写、哪一行的实采覆盖率 +1）。

两处各写一份正则，就会出现「两边都觉得自己对、结果互相矛盾」的分歧：采集侧
做了 NFKC 全半角统一，房价侧没做，于是同一个「万科城（一期）」在去重时被判成
A、在房价匹配时被判成 B。这类缺陷从现象（点位重复、价格不更新）几乎追不到根因。

但**不能因此强行合并成一个函数**——两条链路对「括号里的限定信息」有相反的取向：

- 去重偏向「合并」：``万科城（南门）``、``万科城(一期)`` 与 ``万科城`` 大概率是
  同一个实体的不同表述，各建一行会污染列表、地图与统计（用户看到三个万科城）。
- 价格匹配偏向「不配错」：``万科城一期`` 与 ``万科城二期`` 是两个小区、价格可能
  相差数千元。把一期的凭证写到二期头上，就是「房价张冠李戴」——这比匹配不上更糟，
  因为匹配不上只是停留在估算价，配错则是拿错数据冒充实采价。

所以这里提供两档，基础规则完全共用，只在「是否剥离括号内容」这**一步**分叉：

- :func:`normalize_poi_name`（严格）：NFKC → 去括号字符但**保留内容** → 去标点空白 → 小写。
  房价匹配用这一档，``万科城（一期）`` 得到 ``万科城一期``，不会命中 ``万科城``。
- :func:`normalize_poi_name_loose`（宽松）：在严格结果上再剥掉括号及其内容。
  跨源去重用这一档，``万科城（一期）`` 与 ``万科城`` 视为同一实体。

分叉是有意的业务判断，不是实现漂移，因此必须写在同一个文件里对照着看：改口径
只需改这里，两条链路自动同步；若将来决定「一期二期也算不同小区」，只需把去重侧
改成严格档，不必再翻两个模块找正则。

空值 / 非字符串一律返回 ``""``，且**绝不抛异常**：调用方都在抓取主循环里，
一个脏名称不该让整轮采集任务失败（宁可少匹配一条，也不能让任务崩掉）。
"""
import re
import unicodedata

# 括号及其内容：全角（）/ 半角 () / 方括号 [] / 直角括号【】混用都要能吃到内容。
_BRACKET_CONTENT_RE = re.compile(r"[（(\[【][^）)\]】]*[）)\]】]")
# 括号字符本身：严格档只删括号、保留里面的文字（「（一期）」→「一期」）
_BRACKET_CHAR_RE = re.compile(r"[（(\[【）)\]】]")
# 空白 + 中英文标点：只影响书写习惯，不影响实体身份。
_PUNCT_RE = re.compile(r"[\s·・\-—_、,，。.:：'\"“”]")


def _clean(name) -> str:
    """两档共用的基础清洗：NFKC → 去括号字符 → 去标点空白 → 小写。"""
    if not isinstance(name, str) or not name:
        return ""
    try:
        text = unicodedata.normalize("NFKC", name)
        text = _BRACKET_CHAR_RE.sub("", text)
        text = _PUNCT_RE.sub("", text)
        return text.lower()
    except (TypeError, ValueError):  # 理论上不可达：只为保证「绝不抛异常」
        return ""


def normalize_poi_name(name) -> str:
    """严格档：保留括号内的限定信息。房价匹配用。

    ``万科城（一期）`` → ``万科城一期``；``万科城 一期`` → ``万科城一期``（同一键），
    但与 ``万科城`` 不同键——避免把一期价格写进二期。

    非字符串（None、数字、Mock 等）返回空串：调用方会拿 ``getattr(row, "name", "")``
    巡检，让替身对象产生一个「看起来像名字」的字符串反而会造成误匹配。
    """
    return _clean(name)


def normalize_poi_name_loose(name) -> str:
    """宽松档：先剥掉括号及其内容，再走基础清洗。跨源去重用。

    ``万科城（一期）`` → ``万科城``，与 ``万科城`` 同键，避免同一实体重复建行。
    注意实现顺序：必须在「删除括号字符」之前剥内容，否则括号已被删掉、
    内容却留在字符串里，``_BRACKET_CONTENT_RE`` 再也匹配不到。
    已有测试依赖这一行为（``test_name_normalize`` 会锁定两档的差异），不要随手改成严格档。
    """
    if not isinstance(name, str) or not name:
        return ""
    try:
        text = unicodedata.normalize("NFKC", name)
        text = _BRACKET_CONTENT_RE.sub("", text)
        text = _BRACKET_CHAR_RE.sub("", text)
        text = _PUNCT_RE.sub("", text)
        return text.lower()
    except (TypeError, ValueError):
        return ""


__all__ = ["normalize_poi_name", "normalize_poi_name_loose"]
