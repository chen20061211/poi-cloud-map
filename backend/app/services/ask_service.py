"""自然语言「一句话查」：把中文口语需求解析成结构化筛选条件（决赛批次 2）。

为什么单独建一层，而不是直接在路由里调大模型
----------------------------------------
评分表「核心功能实现质量 · 边界情况」要的是：模型出错时系统不能崩、也不能
乱查。因此这里把链路切成四段，每段都可独立失败、独立降级：

    一句话 → [① 大模型解析 | ② 本地规则解析] → ③ Pydantic 白名单校验
           → ④ 复用 /poi/banks 与 /poi/communities 的服务层函数 → 结果 + interpreted

三条硬约束（答辩时可直接照读）：
1. **大模型没有 SQL 权限**。它只把话变成候选条件，条件必须落进 ``AskPlan``
   这个白名单模型；不认识的字段被丢弃，越界数值被夹住或剔除，排序字段只在
   两张表真实存在的列里选。模型再怎么说也不会拼出 SQL，注入无从谈起。
2. **每一层失败都往下一层走，不往用户抛**。无 Key / 超时 / 非 JSON / 校验不过
   → 规则解析；规则解析也没抓到任何条件 → 关键词检索兜底。接口永远返回结果。
3. **理解结果必须显式回传**。响应里的 ``interpreted``（filters + chips + notes）
   就是系统「听懂成了什么」，前端原样展示；用户能看见自己被理解错了，而不是
   面对一堆莫名其妙的数据。这既是可用性，也是 AI 应用的可解释性证据。

与 ai_service 的分工
--------------------
``ai_service`` 服务于「管理员审核纠错」，输入是结构化字段；本模块服务于
「用户查询」，输入是自由文本、输出必须可执行。两者共用同一套 ``LLM_*``
配置与「失败即降级」的约定，但不共享提示词与解析逻辑。
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, field_validator

from app.core.config import settings
from app.services import poi_service, search_service

logger = logging.getLogger(__name__)

# ============ 白名单常量 ============
# 区县清单直接复用抓取引擎的 adcode 表：抓得到的地方才查得到，两处口径不允许漂移。
# 大鹏新区没有独立 adcode，高德把它的 POI 归到龙岗区，因此这里也并入龙岗。
DISTRICTS: tuple[str, ...] = (
    "罗湖区", "福田区", "南山区", "宝安区", "龙岗区",
    "盐田区", "龙华区", "坪山区", "光明区",
)


def _supported_districts() -> tuple[str, ...]:
    """汇总全部已注册城市的区县白名单（深圳 9 区 + 多城市注册表），长名优先。"""
    seen: dict[str, None] = {d: None for d in DISTRICTS}
    try:
        from app.data.cities import CITIES
        for meta in CITIES.values():
            for d in meta.get("districts") or ():
                if d:
                    seen.setdefault(d, None)
    except Exception:  # noqa: BLE001
        pass
    return tuple(sorted(seen.keys(), key=len, reverse=True))

# 银行全称（长名优先匹配，避免「工商银行」把「中国工商银行」截成两段）
BANK_NAMES: tuple[str, ...] = (
    "中国工商银行", "中国建设银行", "中国农业银行", "中国邮政储蓄银行",
    "中国银行", "招商银行", "交通银行", "中信银行", "平安银行", "浦发银行",
    "民生银行", "兴业银行", "光大银行", "广发银行", "华夏银行",
    "邮政储蓄银行", "邮储银行", "深圳农商银行", "北京银行", "上海银行",
    # 省掉「中国」前缀的日常说法也要能认出来，否则「工商银行」会落到关键词里
    "工商银行", "建设银行", "农业银行",
)

# 排序字段白名单：只允许两张主表真实存在的列以及空间距离，且按意图再收窄。
# both 取交集，保证同一个 sort_by 能同时喂给 banks 与 communities 两个查询。
SORTABLE: dict[str, set[str]] = {
    "bank": {"name", "district", "bank_type", "updated_at", "created_at", "distance"},
    "community": {"name", "district", "built_year", "avg_price",
                  "property_fee", "updated_at", "created_at", "distance"},
    "both": {"name", "district", "updated_at", "created_at", "distance"},
}

# 数值边界：均价 30 万/㎡、建成年代 1900~2100、空间半径 100~50000 米
PRICE_CEIL = 300_000.0
YEAR_LO, YEAR_HI = 1900, 2100
RADIUS_LO, RADIUS_HI = 100, 50_000
LIMIT_LO, LIMIT_HI = 1, 20

# 意图关键词
BANK_HINTS = ("银行", "网点", "ATM", "atm", "营业厅", "柜台", "取款", "存款")
COMMUNITY_HINTS = ("小区", "楼盘", "住宅", "房价", "均价", "物业", "花园",
                   "新村", "二手房", "房子", "买房")

INTENT_LABEL = {"bank": "银行网点", "community": "住宅小区", "both": "银行 + 小区"}
SORT_LABEL = {
    "avg_price": "均价", "built_year": "建成年代", "property_fee": "物业费",
    "name": "名称", "district": "区县", "updated_at": "更新时间",
    "created_at": "入库时间", "distance": "距离",
}


# ============ 解析结果模型（唯一的结构化出口）============
class AskPlan(BaseModel):
    """一句话解析后的结构化条件。

    ``extra="ignore"``：模型多吐出来的字段（比如它自作主张加的 ``sql``、
    ``table``）直接丢弃，不进任何查询路径。所有字段都再经 ``_normalize``
    做一次白名单与数值边界校验，模型与规则两种来源共用同一套收口。
    """

    model_config = ConfigDict(extra="ignore")

    intent: Literal["bank", "community", "both"] = "both"
    city: str | None = None
    district: str | None = None
    bank_type: str | None = None
    keyword: str | None = None
    price_min: float | None = None
    price_max: float | None = None
    year_min: int | None = None
    year_max: int | None = None
    radius_m: int | None = None
    sort_by: str | None = None
    order: Literal["asc", "desc"] = "asc"
    limit: int = 10

    @field_validator("intent", mode="before")
    @classmethod
    def _default_intent(cls, v):
        return "both" if v is None or v == "" else v

    @field_validator("order", mode="before")
    @classmethod
    def _default_order(cls, v):
        return "asc" if v is None or v == "" else v

    @field_validator("limit", mode="before")
    @classmethod
    def _default_limit(cls, v):
        return 10 if v is None or v == "" else v


# ============ 大模型解析 ============
_LLM_SYSTEM_PROMPT = """你是「POI 云图」的查询意图解析器。把用户一句中文需求解析成 JSON 查询条件，只输出一个 JSON 对象，不要解释、不要 markdown 代码块。

字段与取值（没有把握的一律填 null，禁止编造）：
- intent: "bank"（银行/网点/ATM） | "community"（小区/楼盘/房价/均价） | "both"（同时查两类或泛地点/跨城咨询）
- city: 当用户明确提到任意中国城市名时填写标准城市名（如 "北京"、"上海"、"杭州"、"成都"、"青岛"），未提或只说本地填 null
- district: 用户提到的行政区/县名（如 "南山区"、"浦东新区"、"西湖区"、"朝阳区"），没有就 null
- bank_type: 银行全称，如 "招商银行"；仅银行相关时有意义
- keyword: 名称或地址里的关键词（街道、商圈、地标、花园、新村、大厦等），没有就 null
- price_min / price_max: 小区均价区间，单位元/㎡（用户说「5万」要换算成 50000）
- year_min / year_max: 建成年代区间，四位年份
- sort_by: "avg_price"|"built_year"|"property_fee"|"name"|null
- order: "asc"|"desc"
- limit: 1~20 的整数，用户没说就给 10

示例：{"intent":"community","city":null,"district":"南山区","bank_type":null,"keyword":null,"price_min":null,"price_max":50000,"year_min":null,"year_max":null,"sort_by":"avg_price","order":"asc","limit":10}
"""

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def _extract_json(content: str) -> dict | None:
    """从模型回复里抠出 JSON 对象；抠不出来返回 None（由调用方降级）。"""
    text = (content or "").strip()
    if not text:
        return None
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    lo, hi = text.find("{"), text.rfind("}")
    if lo < 0 or hi <= lo:
        return None
    try:
        data = json.loads(text[lo:hi + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _llm_parse(text: str) -> dict | None:
    """调用 OpenAI 兼容大模型做意图解析；异常往上抛，由 ask() 统一降级。"""
    base = settings.LLM_BASE_URL.rstrip("/")
    payload = {
        "model": settings.LLM_MODEL,
        "messages": [
            {"role": "system", "content": _LLM_SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "temperature": 0.0,
        "max_tokens": settings.LLM_MAX_TOKENS,
        "stream": False,
    }
    # 与 ai_service 同因：V4 系列默认开 thinking，思考链会吃掉 token 预算，
    # 正式回答变成空串，表现为「模型不可用」而误降级。
    if settings.LLM_DISABLE_THINKING:
        payload["thinking"] = {"type": "disabled"}
    host = (urlsplit(base).hostname or "").lower()
    is_local = host in ("127.0.0.1", "localhost", "::1")
    with httpx.Client(timeout=settings.LLM_TIMEOUT, trust_env=not is_local) as client:
        resp = client.post(
            f"{base}/chat/completions",
            headers={
                "Authorization": f"Bearer {settings.LLM_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        content = (resp.json()["choices"][0]["message"]["content"] or "").strip()
    return _extract_json(content)


# ============ 本地规则解析（零依赖兜底）============
_FULL2HALF = str.maketrans("０１２３４５６７８９．", "0123456789.")

# 价格区间：先试「5到8万」，再试单个「N万」并按上下文判定上下限
_PRICE_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*万?\s*[到至~\-—]\s*(\d+(?:\.\d+)?)\s*万")
_PRICE_SINGLE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*万")
_PRICE_MAX_WORDS = ("以下", "以内", "之内", "不到", "低于", "不超过", "小于",
                    "不高于", "最多", "封顶", "预算", "内")
_PRICE_MIN_WORDS = ("以上", "起", "高于", "超过", "大于", "不低于", "至少")
_PRICE_AROUND_WORDS = ("左右", "约", "大概", "上下")

# 建成年代
_YEAR_RANGE_RE = re.compile(r"((?:19|20)\d{2})\s*年?\s*[到至\-—~]\s*((?:19|20)\d{2})\s*年")
_YEAR_AFTER_RE = re.compile(r"((?:19|20)\d{2})\s*年?\s*(?:以后|之后|后|起|及以后)")
_YEAR_BEFORE_RE = re.compile(r"((?:19|20)\d{2})\s*年?\s*(?:以前|之前|前)")
_DECADE_RE = re.compile(r"(\d{2})\s*年代")
_NEAR_YEARS_RE = re.compile(r"(?:近|最近|过去)\s*(\d+)\s*年|(\d+)\s*年(?:以内|内)")

# 空间距离半径（如「附近 1 公里」「周围 500 米」「2km 以内」）
_RADIUS_RE = re.compile(
    r"(?:附近|周边|周围|方圆|距离|离我)?\s*(\d+(?:\.\d+)?)\s*(公里|千米|km|米|m)(?:以内|之内|内|范围)?",
    re.IGNORECASE,
)

# 排序意图
_SORT_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("离我最近", "距离最近", "最近的", "由近到远", "就近"), "distance", "asc"),
    (("最便宜", "价格最低", "最低价", "便宜", "低价", "实惠", "划算"), "avg_price", "asc"),
    (("最贵", "价格最高", "最高价", "贵", "高价", "高端"), "avg_price", "desc"),
    (("最新建成", "最新建", "较新", "新房", "次新", "最新"), "built_year", "desc"),
    (("最旧", "最老", "老旧", "较老", "老破小"), "built_year", "asc"),
)

# 关键词里的地名 / 楼盘名特征词：命中才当关键词，避免把「两居室」这类
# 本系统没有的字段当成名称去过滤，反而把结果查成 0 条。
_PLACE_HINTS = ("路", "街", "大道", "道", "花园", "新村", "苑", "城", "村",
                "站", "广场", "大厦", "中心", "湾", "园", "府", "阁", "庭",
                "轩", "居", "里", "区")

# 口语虚词 / 动作词：切片前先抹掉，避免拼出「帮我找的南山区」这种关键词
_STOPWORDS = (
    "帮我", "帮忙", "我想", "我要", "想要", "想找", "找一下", "找", "查一下",
    "查", "看看", "看", "有没有", "推荐", "一下", "的", "在", "附近", "周边",
    "深圳", "深圳市", "要", "一个", "几个", "哪些", "什么", "多少", "还有",
    "以及", "或者", "和", "与", "吗", "呢", "啊", "吧", "那", "这", "些",
    "价格", "均价", "单价", "总价", "每平米", "平米", "平方", "元", "条件",
    "房源", "信息", "左右", "大概", "约", "请", "给我", "列出", "显示",
    # 意图词本身不是检索词：否则「…的小区」会把「小区」留成关键词，
    # 拿它去 LIKE 名称，几乎必然把结果查成 0 条。
    "小区", "银行", "网点", "楼盘", "住宅", "房子", "房价", "二手房",
    "营业厅", "ATM",
    # 方位 / 客套 / 寒暄：留着只会把句子碎片带成关键词
    "上的", "里面", "你好", "谢谢", "请问", "嗨",
    # 价格方向词：已经用在上限/下限判定里，绝不能沦为关键词
    "不低于", "不高于", "不超过", "以内", "之内", "以上", "以下", "不到",
    "低于", "高于", "小于", "大于", "超过", "最多", "封顶", "至少", "上下",
    # 机构层级 / 建造动作 / 泛化名词：都是「限定语」，不是名称或地名
    "分行", "支行", "总行", "建成", "新建", "建成年份", "年份", "豪宅",
    "列表", "清单", "排名", "排行", "数据", "所有", "全部", "一些",
    # 量词：粘在句子里会把「找个环境好的」切出「个环境好」这种脏关键词
    "个", "条", "家", "套",
)

# 本系统字段不支持的居住属性：落到这些词上说明用户想按户型 / 楼层等筛选，
# 而两张表里没有对应字段。宁可如实忽略（并在 notes 里说明），也不能拿
# 「两居室」去 LIKE 小区名——那会把结果查成 0 条，用户以为系统没数据。
_UNSUPPORTED_ATTRS = (
    "两居", "三居", "一居", "四居", "户型", "居室", "面积", "平方米",
    "学区", "学位", "地铁", "停车", "车位", "楼层", "电梯", "装修",
    "朝向", "朝南", "南北通透", "毛坯", "精装", "首付", "月供",
)

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fa5]{2,}")


def _norm_text(text: str) -> str:
    """归一化口语文本：全角数字转半角、万元合并成「万」、压空白、限长。"""
    t = (text or "").translate(_FULL2HALF)
    t = t.replace("萬元", "万").replace("万元", "万").replace("萬", "万")
    t = re.sub(r"\s+", " ", t).strip()
    return t[:120]


def _parse_price(text: str) -> tuple[float | None, float | None, tuple[int, int] | None]:
    """从文本里提价格区间，单位换算成元/㎡。返回 (下限, 上限, 命中位置)。"""
    m = _PRICE_RANGE_RE.search(text)
    if m:
        a, b = sorted((float(m.group(1)), float(m.group(2))))
        return a * 10000, b * 10000, m.span()

    single = None
    for m in _PRICE_SINGLE_RE.finditer(text):
        val = float(m.group(1))
        # 看「万」前后 10 个字判断是上限、下限还是「左右」
        window = text[max(0, m.start() - 10): m.end() + 10]
        has_max = any(w in window for w in _PRICE_MAX_WORDS)
        has_min = any(w in window for w in _PRICE_MIN_WORDS)
        # 否定式只指向一个方向，但它同时包含另一侧的字面：
        # 「不超过」里有「超过」、「不低于」里有「低于」，两个标记会一起命中，
        # 若不在前面判死，就会两边都为真而被当成「没说明方向」白白丢掉。
        if "不超过" in window or "不高于" in window:
            has_max, has_min = True, False
        elif "不低于" in window:
            has_max, has_min = False, True
        if has_max and not has_min:
            single = (None, val * 10000, m.span())
            break
        if has_min and not has_max:
            single = (val * 10000, None, m.span())
            break
        if any(w in window for w in _PRICE_AROUND_WORDS):
            # 「5万左右」→ ±10%，这是用户口语约定的模糊区间，写进 notes 说明
            single = (val * 0.9 * 10000, val * 1.1 * 10000, m.span())
            break
    if single:
        return single
    return None, None, None


def _parse_years(text: str, now_year: int) -> tuple[int | None, int | None, list[tuple[int, int]]]:
    """从文本里提建成年代区间，返回 (下限, 上限, 命中位置列表)。"""
    spans: list[tuple[int, int]] = []
    lo = hi = None

    # 先试「1995年到2005年」这种整区间：它和最下面的「N年以后」是互斥句式，
    # 先判区间可以避免前半段被「以后」规则吃掉、后半段沦为关键词「年到」。
    m = _YEAR_RANGE_RE.search(text)
    if m:
        a, b = sorted((int(m.group(1)), int(m.group(2))))
        return a, b, [m.span()]

    m = _YEAR_AFTER_RE.search(text)
    if m:
        lo = int(m.group(1))
        spans.append(m.span())
    m = _YEAR_BEFORE_RE.search(text)
    if m:
        hi = int(m.group(1))
        spans.append(m.span())
    m = _DECADE_RE.search(text)
    if m and lo is None and hi is None:
        head = int(m.group(1))
        base = 1900 + head if head >= 50 else 2000 + head
        lo, hi = base, base + 9
        spans.append(m.span())
    m = _NEAR_YEARS_RE.search(text)
    if m and lo is None and hi is None:
        n = int(m.group(1) or m.group(2))
        if 1 <= n <= 40:
            lo = now_year - n
            spans.append(m.span())
    return lo, hi, spans


def _blank_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """把已识别的片段替换成空格，剩下的才是候选关键词。"""
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for i in range(max(0, start), min(len(chars), end)):
            chars[i] = " "
    return "".join(chars)


def _pick_keyword(text: str, spans: list[tuple[int, int]], notes: list[str]) -> str | None:
    """从抹掉已知片段后的剩余文本里挑一个地名 / 楼盘名当关键词。

    优先挑带地名特征词（路 / 街 / 花园 / 新村 / 苑…）的片段；没有特征词时
    退一步取最长的剩余片段——用户往往直接说小区名（「科苑花园」）或片区
    （「香蜜湖」），这些词本身不通过任何词表也能当 LIKE 条件用。

    只有落到「本系统没有的字段」上（户型 / 楼层 / 学区…）才明确放弃，
    并把原因写进 notes：错的关键词会把结果直接查成 0 条，用户会以为没数据。
    """
    leftover = _blank_spans(text, spans)
    # 长词先抹：否则「不低于」会被「低于」先吃掉，留下一个孤零零的「不」字
    for word in sorted(_STOPWORDS, key=len, reverse=True):
        leftover = leftover.replace(word, " ")
    runs = _CJK_RUN_RE.findall(leftover)
    usable = [r for r in runs if not any(u in r for u in _UNSUPPORTED_ATTRS)]
    ignored = [r for r in runs if any(u in r for u in _UNSUPPORTED_ATTRS)]
    if ignored:
        notes.append(f"「{ignored[0]}」需要的字段本系统没有，已忽略该条件")
    if not usable:
        return None
    hits = [r for r in usable if any(h in r for h in _PLACE_HINTS)]
    return (max(hits, key=len) if hits else max(usable, key=len))[:60]


def _rules_plan(text: str, notes: list[str], now_year: int | None = None) -> AskPlan:
    """本地规则解析：不需要网络与密钥，靠词表 + 正则把常见说法落到结构化条件。

    覆盖的是真实用户最常说的几种句式（区县 / 银行 / 价格区间 / 建成年代 /
    排序 / 地名），更口语、条件更多的说法交给大模型；规则只做兜底，
    不追求覆盖率，追求「不瞎猜、不乱查」。
    """
    now_year = now_year or datetime.now().year
    spans: list[tuple[int, int]] = []

    # ---- 城市：先匹配已注册多城市（深圳除外，深圳为默认不限），再兜底匹配「XX市」
    city = None
    try:
        from app.data.cities import CITIES
        for cname, meta in CITIES.items():
            if cname == "深圳":
                continue
            forms = sorted({cname, *(meta.get("aliases") or ())}, key=len, reverse=True)
            for form in forms:
                idx = text.find(form)
                if idx >= 0:
                    city = cname
                    spans.append((idx, idx + len(form)))
                    break
            if city:
                break
    except Exception:  # noqa: BLE001
        pass
    if city is None:
        cm = re.search(r"([\u4e00-\u9fa5]{2,4})市", text)
        if cm and cm.group(1) not in ("深圳", "全市", "本市", "上市", "夜市", "超市", "集市", "菜市"):
            city = cm.group(1)
            spans.append(cm.span())

    # ---- 区县：允许「南山」这种省略「区」的写法
    district = None
    if "大鹏" in text or "大鹏新区" in text:
        district = "龙岗区"
        idx = text.find("大鹏")
        spans.append((idx, idx + 2))
        notes.append("大鹏新区没有独立 adcode，按抓取口径并入龙岗区")
    if district is None:
        for d in _supported_districts():
            forms = (d, d[:-1]) if d.endswith(("区", "县")) and len(d) >= 3 else (d,)
            for form in forms:
                idx = text.find(form)
                if idx >= 0:
                    district = d
                    spans.append((idx, idx + len(form)))
                    break
            if district:
                break

    # ---- 银行全称 / 简称
    bank_type = None
    for name in sorted(BANK_NAMES, key=len, reverse=True):
        idx = text.find(name)
        if idx >= 0:
            bank_type = name
            spans.append((idx, idx + len(name)))
            break
    if bank_type is None:
        for short, full in search_service.BANK_ALIASES.items():
            idx = text.find(short)
            if idx >= 0:
                bank_type = full
                spans.append((idx, idx + len(short)))
                break

    # ---- 价格 / 年代
    price_min, price_max, price_span = _parse_price(text)
    if price_span:
        spans.append(price_span)
        if price_min is not None and price_max is not None:
            notes.append(f"价格按 {price_min / 10000:.1f}~{price_max / 10000:.1f} 万/㎡ 解析")
    elif _PRICE_SINGLE_RE.search(text):
        notes.append("提到了价格但没说明是上限还是下限，已忽略该条件")
        spans.append(_PRICE_SINGLE_RE.search(text).span())

    year_min, year_max, year_spans = _parse_years(text, now_year)
    spans += year_spans

    # ---- 空间距离半径（如「附近 1 公里」「500 米以内」）
    radius_m = None
    rm = _RADIUS_RE.search(text)
    if rm:
        val = float(rm.group(1))
        unit = rm.group(2).lower()
        radius_m = int(round(val * 1000)) if unit in ("公里", "千米", "km") else int(round(val))
        spans.append(rm.span())

    # ---- 意图：银行词 / 小区词都出现就是 both
    has_bank = any(k in text for k in BANK_HINTS)
    has_comm = any(k in text for k in COMMUNITY_HINTS)
    if bank_type:
        has_bank = True
    if has_bank and has_comm:
        intent: Literal["bank", "community", "both"] = "both"
    elif has_bank:
        intent = "bank"
    elif has_comm:
        intent = "community"
    else:
        intent = "both"

    # ---- 排序
    sort_by = None
    order: Literal["asc", "desc"] = "asc"
    for words, field, direction in _SORT_RULES:
        hit = next((w for w in words if w in text), None)
        if hit:
            sort_by, order = field, direction  # type: ignore[assignment]
            idx = text.find(hit)
            spans.append((idx, idx + len(hit)))
            break
    # 「价格最低的小区」已经由措辞带出意图，补一次小区判定
    if sort_by == "avg_price" and not has_bank:
        intent = "community"

    keyword = _pick_keyword(text, spans, notes)

    return AskPlan(
        intent=intent, city=city, district=district, bank_type=bank_type,
        keyword=keyword, price_min=price_min, price_max=price_max,
        year_min=year_min, year_max=year_max, radius_m=radius_m,
        sort_by=sort_by, order=order, limit=10,
    )


# ============ 白名单校验（两种来源共用）============
def _normalize(plan: AskPlan, notes: list[str], *, has_coord: bool = True) -> AskPlan:
    """把模型 / 规则给出的条件逐项收进白名单与数值边界。

    这里假设输入一定不可信：模型可能吐出「西湖区」「price=1」「sort_by=sql」，
    规则解析也可能被奇怪的句子带偏。所有非法值只做「剔除 + 说明」，从不抛异常，
    因为对用户来说「少一个条件」永远比「整个查询失败」好。
    """
    # ---- 城市：多城市注册表（见 app/data/cities.py）；深圳是默认城市，
    #      显式提及深圳等价于“不限城市”，故归一为 None；其它城市保留原值。
    if plan.city:
        c = plan.city.strip()
        plan.city = None if c in ("深圳", "深圳市", "440300", "深圳市市") else c[:32]

    # ---- 区县
    if plan.district:
        d = plan.district.strip()
        if d in ("大鹏新区", "大鹏"):
            d = "龙岗区"
            notes.append("大鹏新区没有独立 adcode，按抓取口径并入龙岗区")
        all_districts = set(_supported_districts())
        if d and not d.endswith("区") and d + "区" in all_districts:
            d += "区"
        if d and d not in all_districts:
            notes.append(f"「{d}」不在已支持城市区县清单内，已忽略该地区条件")
            d = ""
        plan.district = d or None

    # ---- 银行：统一成全称，认不出来就不当银行过滤条件
    if plan.bank_type:
        bt = plan.bank_type.strip()
        full = next((n for n in sorted(BANK_NAMES, key=len, reverse=True) if n in bt), None)
        if full is None:
            full = search_service.BANK_ALIASES.get(bt)
        if full is None and "银行" in bt:
            full = bt[:64]  # 「XX银行」这种自定义写法交给 LIKE 模糊匹配
        if full is None:
            notes.append(f"「{bt}」不是可识别的银行名称，已忽略该条件")
        plan.bank_type = full

    # ---- 关键词
    if plan.keyword:
        kw = plan.keyword.strip()
        plan.keyword = kw[:60] or None

    # ---- 数值边界与上下限倒置
    if plan.price_min is not None:
        plan.price_min = max(0.0, min(float(plan.price_min), PRICE_CEIL))
    if plan.price_max is not None:
        plan.price_max = max(0.0, min(float(plan.price_max), PRICE_CEIL))
    if plan.price_min is not None and plan.price_max is not None \
            and plan.price_min > plan.price_max:
        plan.price_min, plan.price_max = plan.price_max, plan.price_min
        notes.append("价格上下限倒置，已自动交换")

    for attr in ("year_min", "year_max"):
        v = getattr(plan, attr)
        if v is not None:
            try:
                v = int(v)
            except (TypeError, ValueError):
                setattr(plan, attr, None)
                continue
            if not (YEAR_LO <= v <= YEAR_HI):
                notes.append(f"建成年代 {v} 超出合理区间，已忽略该条件")
                v = None
            setattr(plan, attr, v)
    if plan.year_min is not None and plan.year_max is not None \
            and plan.year_min > plan.year_max:
        plan.year_min, plan.year_max = plan.year_max, plan.year_min
        notes.append("年代上下限倒置，已自动交换")

    # ---- 银行网点没有价格 / 年代字段：带着这两个条件去查只会全空
    if plan.intent == "bank" and any(
            v is not None for v in (plan.price_min, plan.price_max,
                                    plan.year_min, plan.year_max)):
        plan.price_min = plan.price_max = None
        plan.year_min = plan.year_max = None
        notes.append("银行网点没有价格 / 建成年代字段，已忽略这两类条件")

    # ---- 空间距离半径校验
    if plan.radius_m is not None:
        try:
            r_val = int(plan.radius_m)
            plan.radius_m = max(RADIUS_LO, min(r_val, RADIUS_HI))
        except (TypeError, ValueError):
            plan.radius_m = None

    # ---- 排序白名单（按意图收窄）
    if plan.sort_by:
        sb = plan.sort_by.strip()
        if sb not in SORTABLE[plan.intent]:
            notes.append(f"「{sb}」不是可排序字段，已回退默认排序")
            sb = ""
        plan.sort_by = sb or None

    # 未提供定位坐标时，距离筛选与距离排序无法计算：友好忽略并说明
    if not has_coord and (plan.radius_m is not None or plan.sort_by == "distance"):
        plan.radius_m = None
        if plan.sort_by == "distance":
            plan.sort_by = None
        notes.append("未提供当前位置坐标，已忽略距离筛选/排序条件")

    if plan.order not in ("asc", "desc"):
        plan.order = "asc"

    # ---- 条数
    try:
        plan.limit = int(plan.limit)
    except (TypeError, ValueError):
        plan.limit = 10
    plan.limit = max(LIMIT_LO, min(plan.limit, LIMIT_HI))
    return plan


def _filters(plan: AskPlan) -> dict:
    """只回传真正生效的条件：没设的字段不出现，前端 chips 才不会被 null 刷屏。"""
    out: dict = {"intent": plan.intent}
    for key in ("city", "district", "bank_type", "keyword", "radius_m",
                "sort_by", "order", "limit",
                "price_min", "price_max", "year_min", "year_max"):
        value = getattr(plan, key)
        if value is not None:
            out[key] = value
    return out


def _price_text(v: float | None) -> str:
    return f"{v / 10000:.1f}万/㎡" if v is not None else "—"


def _chips(plan: AskPlan) -> list[str]:
    """把结构化条件翻成给人看的中文标签，前端直接渲染成 chips。"""
    chips = [INTENT_LABEL[plan.intent]]
    if plan.city:
        chips.append(plan.city)
    if plan.district:
        chips.append(plan.district)
    if plan.bank_type:
        chips.append(plan.bank_type)
    if plan.price_min is not None and plan.price_max is not None:
        chips.append(f"均价 {_price_text(plan.price_min)}~{_price_text(plan.price_max)}")
    elif plan.price_min is not None:
        chips.append(f"均价 ≥ {_price_text(plan.price_min)}")
    elif plan.price_max is not None:
        chips.append(f"均价 ≤ {_price_text(plan.price_max)}")
    if plan.year_min is not None and plan.year_max is not None:
        chips.append(f"建成 {plan.year_min}~{plan.year_max} 年")
    elif plan.year_min is not None:
        chips.append(f"建成 ≥ {plan.year_min} 年")
    elif plan.year_max is not None:
        chips.append(f"建成 ≤ {plan.year_max} 年")
    if plan.keyword:
        chips.append(f"关键词「{plan.keyword}」")
    if plan.radius_m is not None:
        r_label = f"{plan.radius_m / 1000:.1f}km" if plan.radius_m >= 1000 else f"{plan.radius_m}m"
        chips.append(f"半径 ≤ {r_label}")
    if plan.sort_by:
        direction = "降序" if plan.order == "desc" else "升序"
        chips.append(f"按{SORT_LABEL.get(plan.sort_by, plan.sort_by)}{direction}")
    chips.append(f"最多 {plan.limit} 条")
    return chips


def _has_condition(plan: AskPlan) -> bool:
    """是否抓到了任何可用于筛选的条件（intent 本身不算）。"""
    return any((
        plan.city, plan.district, plan.bank_type, plan.keyword, plan.sort_by,
        plan.radius_m is not None,
        plan.price_min is not None, plan.price_max is not None,
        plan.year_min is not None, plan.year_max is not None,
    ))


# ============ 复用现有查询（不另起 SQL）============
def _execute(db, plan: AskPlan, lng: float | None, lat: float | None) -> dict:
    """把校验后的条件喂给已有的列表查询，不再自己拼查询语句；支持按坐标距离过滤/排序。

    ``total`` 口径（P2-8）：非空间模式为“满足筛选条件的全量记录数”
    （``list_*`` 的 ``total``，不受 ``limit`` 截断）；空间模式为“半径
    过滤后、候选池（500 条）内的命中数”，因为距离过滤发生在取回候选
    池之后，全量半径内数量无法在不拉全表的情况下得知。两者定义不同，
    故空间模式额外返回 ``total_is_lower_bound``：候选池取满 500 条且
    列表侧仍有更多匹配时为 True（此时 total 是下界，不是全量）。
    """
    has_coord = lng is not None and lat is not None
    spatial_mode = has_coord and (plan.radius_m is not None or plan.sort_by == "distance")
    # 空间筛选/排序模式下扩大候选池，确保按距离过滤与排序后结果完整准确
    fetch_limit = 500 if spatial_mode else (
        plan.limit if plan.intent in ("bank", "community") else max(1, plan.limit // 2)
    )
    sql_sort = "id" if plan.sort_by == "distance" else (plan.sort_by or "id")
    items: list[dict] = []
    total = 0
    pool_exhausted = False
    if plan.intent in ("bank", "both"):
        res = poi_service.list_banks(
            db, plan.city, plan.district, plan.bank_type, plan.keyword,
            1, fetch_limit, sql_sort, plan.order, log_query=False,
        )
        total += int(res["total"])
        if len(res["items"]) >= fetch_limit and int(res["total"]) > fetch_limit:
            pool_exhausted = True
        items += [{**x, "type": "bank"} for x in res["items"]]
    if plan.intent in ("community", "both"):
        res = poi_service.list_communities(
            db, plan.city, plan.district,
            plan.price_min, plan.price_max, plan.year_min, plan.year_max,
            plan.keyword, 1, fetch_limit, sql_sort, plan.order, log_query=False,
        )
        total += int(res["total"])
        if len(res["items"]) >= fetch_limit and int(res["total"]) > fetch_limit:
            pool_exhausted = True
        items += [{**x, "type": "community"} for x in res["items"]]

    if spatial_mode:
        enriched: list[dict] = []
        for item in items:
            i_lng, i_lat = item.get("lng"), item.get("lat")
            if i_lng is None or i_lat is None or (i_lng == 0 and i_lat == 0):
                continue
            dist = round(poi_service._haversine(lng, lat, float(i_lng), float(i_lat)), 1)
            if plan.radius_m is not None and dist > plan.radius_m:
                continue
            enriched.append({**item, "distance": dist})
        if plan.sort_by == "distance" or plan.sort_by is None:
            enriched.sort(key=lambda x: x["distance"], reverse=(plan.order == "desc"))
        return {"total": len(enriched), "items": enriched[:plan.limit],
                "total_is_lower_bound": bool(pool_exhausted)}

    return {"total": total, "items": items[:plan.limit]}


# ============ 二级兜底：在线高德实时检索（非本地城市 / 本地无匹配时）============
_AMAP_TEXT_URL = "https://restapi.amap.com/v3/place/text"
_AMAP_ONLINE_TIMEOUT = 6.0
_SAFE_PLACE_RE = re.compile(r"^[\u4e00-\u9fa5A-Za-z0-9·\-]{1,32}$")

_LLM_ANSWER_SYSTEM_PROMPT = (
    "你是「POI 云图」的智能地理与选址咨询助手。用户提出了一个本地数据库暂未覆盖的查询或咨询。\n"
    "请用简洁清晰的中文给出 80~180 字的参考回答（可分 2~3 条简短要点，不要使用 Markdown 标题或表格）。\n"
    "若提供了高德在线实时检索到的点位列表，请结合这些真实点位做简短导览总结；"
    "若未提供点位，请基于通用地理与城市常识提供客观参考。\n"
    "严格遵守：禁止编造不存在的具体门牌号、实时挂牌单价或虚假经纬度；"
    "涉及房价或网点营业情况时，提醒用户以最新核实信息为准。"
)


def _sanitize_place_token(val: str | None) -> str | None:
    """只保留合法的中英文地名片段，用于在线地图参数（防止脏串进入外调）。"""
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s or not _SAFE_PLACE_RE.match(s):
        return None
    return s


def _infer_online_type(poi: dict, intent: str) -> str:
    """根据高德 typecode / type 文本推断前端展示类别：bank / community / place。"""
    typecode = str(poi.get("typecode") or "")
    ptype = str(poi.get("type") or "")
    if typecode.startswith("1601") or "银行" in ptype or "ATM" in ptype:
        return "bank"
    if typecode.startswith("1203") or "住宅" in ptype or "小区" in ptype:
        return "community"
    if intent in ("bank", "community"):
        return intent
    return "place"


def _amap_str(val) -> str:
    """高德 API 空字段常返回空列表 []，统一转为去空白字符串。"""
    if isinstance(val, list):
        return "; ".join(str(x).strip() for x in val if x)
    return str(val).strip() if val is not None else ""


def _online_map_search(
    text: str,
    plan: AskPlan,
    raw_city: str | None,
    raw_district: str | None,
    lng: float | None,
    lat: float | None,
) -> list[dict]:
    """本地查不到时，实时调用一次高德 place/text 拉取 1 页（最多 10 条）非本地点位。

    不入库、不消耗抓取队列；任何网络/配额异常都静默返回空列表，绝不影响主流程。
    """
    if not settings.AMAP_KEY:
        return []

    parts: list[str] = []
    if raw_district:
        parts.append(raw_district)
    if plan.bank_type:
        parts.append(plan.bank_type)
    if plan.keyword:
        parts.append(plan.keyword)
    if not parts:
        kw = text
    else:
        if plan.intent == "bank" and not plan.bank_type:
            parts.append("银行")
        elif plan.intent == "community" and not plan.keyword:
            parts.append("小区")
        kw = " ".join(parts)

    params: dict[str, str | int] = {
        "key": settings.AMAP_KEY,
        "keywords": kw[:80],
        "offset": max(1, min(plan.limit, 10)),
        "page": 1,
        "extensions": "base",
    }
    # 仅在用户语句显式提到城市时限定 citylimit；否则全国检索，避免被当前城市锁死
    if raw_city:
        params["city"] = raw_city
        params["citylimit"] = "true"
    if plan.intent == "bank":
        params["types"] = "160100"
    elif plan.intent == "community":
        params["types"] = "120300"

    try:
        with httpx.Client(timeout=_AMAP_ONLINE_TIMEOUT) as client:
            resp = client.get(_AMAP_TEXT_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:  # noqa: BLE001
        logger.warning("一句话查：在线高德实时检索失败（忽略并降级）：%s", e)
        return []

    if str(data.get("status")) != "1":
        logger.warning("一句话查：高德返回非成功状态 infocode=%s info=%s",
                       data.get("infocode"), data.get("info"))
        return []

    has_coord = lng is not None and lat is not None
    out: list[dict] = []
    for p in data.get("pois") or []:
        loc = _amap_str(p.get("location"))
        if "," not in loc:
            continue
        try:
            p_lng, p_lat = (float(x) for x in loc.split(",", 1))
        except ValueError:
            continue
        name = _amap_str(p.get("name"))
        if not name:
            continue
        poi_type = _infer_online_type(p, plan.intent)
        city_name = _amap_str(p.get("cityname"))
        district_name = _amap_str(p.get("adname"))
        address = _amap_str(p.get("address"))
        if city_name and address and city_name not in address:
            full_addr = f"{city_name}{district_name}{address}" if district_name not in address else f"{city_name}{address}"
        else:
            full_addr = address or f"{city_name}{district_name}"
        raw_id = _amap_str(p.get("id"))
        category = _amap_str(p.get("type")).split(";")[0] if _amap_str(p.get("type")) else ""
        item: dict = {
            "id": None,
            "poi_id": f"online:{raw_id}" if raw_id else f"online:{len(out)}",
            "type": poi_type,
            "name": name,
            "city": city_name,
            "district": district_name,
            "address": full_addr,
            "phone": _amap_str(p.get("tel")),
            "lng": p_lng,
            "lat": p_lat,
            "online": True,
            "source": "amap_online",
            "category": category,
        }
        if poi_type == "bank":
            item["bank_type"] = plan.bank_type or category or "银行网点"
        if has_coord:
            item["distance"] = round(poi_service._haversine(lng, lat, p_lng, p_lat), 1)
        out.append(item)
    return out


# ============ 三级兜底：DeepSeek 智能扩展回答 / 总结 ============
def _llm_answer(text: str, online_items: list[dict] | None = None) -> str | None:
    """当本地无匹配或命中在线外部点位时，调用 DeepSeek 生成简短参考回答。"""
    if not settings.LLM_API_KEY:
        return None
    base = settings.LLM_BASE_URL.rstrip("/")
    if online_items:
        lines = [
            f"- {it.get('name')}（{it.get('city', '')}{it.get('district', '')}，{it.get('address', '')}）"
            for it in online_items[:6]
        ]
        user_content = (
            f"用户问题：{text}\n\n"
            f"高德在线实时检索到 {len(online_items)} 个非本地点位（节选）：\n"
            + "\n".join(lines)
            + "\n\n请结合以上真实点位，给用户一段简短导览总结与实用提示。"
        )
    else:
        user_content = (
            f"用户问题：{text}\n\n"
            "说明：本地数据库与在线地图均未直接检索到对应点位，请基于通用知识给用户简短、客观的参考回答。"
        )

    payload = {
        "model": settings.LLM_MODEL,
        "messages": [
            {"role": "system", "content": _LLM_ANSWER_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.3,
        "max_tokens": min(max(int(settings.LLM_MAX_TOKENS), 240), 360),
        "stream": False,
    }
    if settings.LLM_DISABLE_THINKING:
        payload["thinking"] = {"type": "disabled"}

    host = (urlsplit(base).hostname or "").lower()
    is_local = host in ("127.0.0.1", "localhost", "::1")
    try:
        with httpx.Client(timeout=min(settings.LLM_TIMEOUT, 12.0),
                          trust_env=not is_local) as client:
            resp = client.post(
                f"{base}/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.LLM_API_KEY}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            resp.raise_for_status()
            content = (resp.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception as e:  # noqa: BLE001
        logger.warning("一句话查：大模型扩展回答不可用（忽略）：%s", e)
        return None
    return content[:600] or None


# ============ 对外唯一入口 ============
def ask(db, q: str, lng: float | None = None, lat: float | None = None,
        city: str | None = None, engine: Literal["auto", "rules"] = "auto") -> dict:
    """一句话查询：解析 → 校验 → 本地优先 → 在线地图实时兜底 → DeepSeek 参考总结。

    返回结构与 ``AskOut`` 一致：
    ``source`` 表明这次理解是谁做的（llm / rules），``degraded`` 表明是否
    从大模型掉到规则引擎，``fallback`` 表明是否连条件都没抓到、走了关键词，
    ``result_source`` 表明结果来自 local / online / ai_only。
    ``engine='rules'`` 时严格停留在本地规则解析，不发起任何外部大模型请求。
    """
    t0 = time.perf_counter()
    text = _norm_text(q)
    notes: list[str] = []
    plan: AskPlan | None = None
    source: Literal["llm", "rules"] = "rules"
    degraded = False
    raw_city: str | None = None
    raw_district: str | None = None
    force_rules = engine == "rules"

    has_coord = lng is not None and lat is not None
    if force_rules:
        notes.append("已按选择使用本地规则解析（零数据外发）")
    elif text and settings.LLM_API_KEY:
        try:
            raw = _llm_parse(text)
            if raw:
                candidate = AskPlan.model_validate(raw)
                raw_city = _sanitize_place_token(candidate.city)
                raw_district = _sanitize_place_token(candidate.district)
                plan = _normalize(candidate, notes, has_coord=has_coord)
                source = "llm"
            else:
                degraded = True
                logger.warning("一句话查：大模型返回空内容或非 JSON，降级规则解析")
        except Exception as e:  # noqa: BLE001 - 任何异常都必须降级而不是抛给用户
            degraded = True
            logger.warning("一句话查：大模型不可用，降级规则解析：%s", e)

    if plan is None:
        candidate = _rules_plan(text, notes)
        raw_city = _sanitize_place_token(candidate.city)
        raw_district = _sanitize_place_token(candidate.district)
        plan = _normalize(candidate, notes, has_coord=has_coord)
        source = "rules"

    # 若 raw_city 是深圳别名，视为本地查询而非外地
    if raw_city in ("深圳", "深圳市", "440300"):
        raw_city = None

    effective_city = plan.city or (city.strip() if isinstance(city, str) and city.strip() else None)
    if not text:
        fallback = True
        notes.insert(0, "输入为空或不含可检索字符")
        results = {"total": 0, "items": []}
    elif not _has_condition(plan):
        # 规则/模型都没抓到条件：把整句话当关键词，走本地模糊 + 拼音 + 别名检索。
        # 这是「解析失败也要给结果」的最后一道兜底，也是 NL 解析价值的对照组。
        fallback = True
        notes.insert(0, "未识别出结构化条件，已按整句关键词在名称 / 地址中检索")
        res = search_service.search_pois(db, text, None, lng, lat, plan.limit,
                                         log_query=False, city=effective_city)
        results = {"total": int(res["total"]), "items": res["items"]}
    else:
        fallback = False
        if not plan.city and effective_city:
            plan.city = effective_city
        results = _execute(db, plan, lng, lat)

    result_source: Literal["local", "online", "ai_only"] = "local"
    ai_answer: str | None = None

    # 二级兜底：本地库命中为 0 时，尝试高德在线实时检索（可跨城定位）
    if text and len(results["items"]) == 0 and settings.AMAP_KEY:
        online_items = _online_map_search(text, plan, raw_city, raw_district, lng, lat)
        if online_items:
            results = {"total": len(online_items), "items": online_items}
            result_source = "online"
            notes.insert(0, "本地库暂无匹配记录，已通过高德地图实时检索外部位置（非本地入库数据）")

    # 三级兜底：非本地在线命中或仍无点位时，由 DeepSeek 生成简洁参考摘要/回答
    # 若用户显式选择 engine='rules'，则禁止任何外部大模型调用（零数据外发）
    if not force_rules and text and settings.LLM_API_KEY and not degraded and (
        len(results["items"]) == 0 or result_source == "online"
    ):
        ai_answer = _llm_answer(
            text, results["items"] if result_source == "online" else None
        )
        if ai_answer and len(results["items"]) == 0:
            result_source = "ai_only"
            notes.insert(0, "本地与在线地图均未命中具体点位，已由大模型生成参考回答")

    latency_ms = int(round((time.perf_counter() - t0) * 1000))
    # 查询日志只记一条（list_* / search 内部写入已关闭），口径统一为 ask / ask_fallback，
    # 既能在热点分析里按区县聚合，也能事后统计「一句话查里有多少次没被理解」。
    poi_service._log_query(
        db, "ask_fallback" if fallback else "ask", text, effective_city or "",
        plan.district or "",
        {"source": source, "degraded": degraded, "fallback": fallback,
         "result_source": result_source, "interpreted": _filters(plan)},
        len(results["items"]),
    )

    return {
        "query": q.strip(),
        "source": source,
        "degraded": degraded,
        "fallback": fallback,
        "result_source": result_source,
        "ai_answer": ai_answer,
        "interpreted": {
            "intent": plan.intent,
            "filters": _filters(plan),
            "chips": _chips(plan),
            "notes": notes[:5],
        },
        "results": results,
        "result_count": len(results["items"]),
        "latency_ms": latency_ms,
    }
