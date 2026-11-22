"""赛题四：银行/小区 POI 数据模型。

设计要点：
- bank / community 两张主表存 POI 结构化数据，含经纬度（供地图标注与空间查询）
- 统一用 WGS84 坐标（高德 GCJ-02 需注意，本项目高德 API 返回即 GCJ-02，地图也用高德，故保持一致，注释里说明）
- data_version 表记录每次抓取/更新的版本与来源，满足「数据版本管理」
- crawl_task 表记录抓取任务（定时/手动），支持增量与去重
- correction 表承载用户纠错/补充，进入审核队列
- data_edit 表记录管理端人工录入 / 直接编辑的字段级变更留痕（改前改后）
- query_log 表记录用户查询行为，用于优化抓取策略（热门区域优先更新）
- 高德返回的营业时间(opentime2)、服务类型(type)、地址等文本长度不可控，
  易超过 varchar(128) 导致批量 INSERT 抛 StringDataRightTruncation，
  故这类自由文本统一用 Text（无长度上限），仅编码类短字段保留 String(n)
"""
from datetime import datetime, timezone


def _utcnow():
    """naive UTC 时间（替代 Python 3.12+ 已弃用的 datetime.utcnow()）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)

from sqlalchemy import (
    Column,
    String,
    Text,
    DateTime,
    Integer,
    Float,
    Boolean,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.core.database import Base


class Bank(Base):
    """银行网点表。"""
    __tablename__ = "banks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    poi_id = Column(String(64), unique=True, index=True, nullable=False)  # 高德 POI id
    name = Column(Text, nullable=False, index=True)
    address = Column(Text, default="")
    province = Column(String(64), default="", index=True)
    city = Column(String(64), default="", index=True)
    district = Column(String(64), default="", index=True)  # 区县
    lng = Column(Float, nullable=False)  # 经度
    lat = Column(Float, nullable=False)  # 纬度
    bank_type = Column(Text, default="", index=True)  # 银行类型（工商银行/招商银行等）
    service_type = Column(Text, default="")  # 服务类型（营业厅/ATM/自助网点等）
    business_hours = Column(Text, default="")  # 营业时间（opentime2 可能很长）
    phone = Column(Text, default="")  # 可能有多个号码以分号分隔
    tags = Column(JSONB, default=list)  # 附加标签
    pinyin_initials = Column(String(128), default="", index=True)  # 名称拼音首字母索引列
    pinyin_full = Column(String(256), default="", index=True)  # 名称全拼索引列
    source = Column(String(64), default="amap")  # 数据来源
    version_id = Column(Integer, default=0)  # 关联 data_version.id
    revision = Column(Integer, default=1, nullable=False)  # 乐观锁：每次直接编辑 / 停用恢复 +1
    is_active = Column(Boolean, default=True, index=True)  # 是否有效（用户反馈关闭后置 False）
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class Community(Base):
    """小区表。"""
    __tablename__ = "communities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    poi_id = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(Text, nullable=False, index=True)
    address = Column(Text, default="")
    province = Column(String(64), default="", index=True)
    city = Column(String(64), default="", index=True)
    district = Column(String(64), default="", index=True)
    lng = Column(Float, nullable=False)
    lat = Column(Float, nullable=False)
    # 这三列是 list_communities 的区间过滤 / 排序键（avg_price、built_year 的 >=/<=
    # 与 avg_price 排序），price_distribution 还按 avg_price IS NOT NULL 统计。
    # 加 index=True 后由 schema.ensure_indexes 自动对齐到旧库（create_all 不会补索引）。
    built_year = Column(Integer, nullable=True, index=True)  # 建成年代（房产字段，可能缺失）
    avg_price = Column(Float, nullable=True, index=True)  # 均价（元/㎡）
    # 估价的经验波动带与启发式可信度：与 avg_price 同源于 estate_service 预估，
    # user_verified 真值行两者为 NULL（真实价无需区间）。非统计置信区间/置信度。
    price_low = Column(Float, nullable=True)  # 经验波动带下界（元/㎡）
    price_high = Column(Float, nullable=True)  # 经验波动带上界（元/㎡）
    confidence = Column(Float, nullable=True)  # 启发式可信度评分 0~1
    property_fee = Column(Float, nullable=True, index=True)  # 物业费（元/㎡/月）
    facilities = Column(JSONB, default=list)  # 周边配套（学校/医院/地铁等）
    pinyin_initials = Column(String(128), default="", index=True)  # 名称拼音首字母索引列
    pinyin_full = Column(String(256), default="", index=True)  # 名称全拼索引列
    source = Column(String(64), default="amap")
    # ---- 房价来源追溯（三层优先级：user_verified > crawled > estimated）----
    # price_origin 与 source 分开：source 沿用原有「数据行来源」语义并新增
    # crawled 取值（使 estate_service 的 force 重估天然不覆盖真实采集价），
    # price_origin 专门回答「界面上这个均价是哪来的」，避免与 POI 来源混淆。
    price_origin = Column(String(32), default="", index=True)
    price_as_of = Column(String(32), default="")       # 数据期，如 2026-10
    price_ref_url = Column(Text, default="")           # 脱敏后的公开来源页
    price_sample_count = Column(Integer, default=0)   # 挂牌 / 样本套数
    version_id = Column(Integer, default=0)
    revision = Column(Integer, default=1, nullable=False)  # 乐观锁：与 Bank 同语义
    is_active = Column(Boolean, default=True, index=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class DataVersion(Base):
    """数据版本表：记录每次更新的时间、来源、范围。"""
    __tablename__ = "data_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source = Column(String(64), default="amap")  # 来源：amap / user_correction / manual
    category = Column(String(32), default="")  # 类别：bank / community
    city = Column(String(64), default="", index=True)
    keyword = Column(Text, default="")  # 本次抓取关键词/范围描述
    record_count = Column(Integer, default=0)  # 影响记录数
    status = Column(String(32), default="done")  # running / done / failed
    detail = Column(JSONB, default=dict)  # 附加信息
    created_at = Column(DateTime, default=_utcnow, index=True)


class CrawlTask(Base):
    """抓取任务表：定时/手动触发记录。"""
    __tablename__ = "crawl_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    category = Column(String(32), default="bank")  # bank / community
    city = Column(String(64), default="", index=True)
    district = Column(String(64), default="")
    keyword = Column(Text, default="")
    trigger_type = Column(String(32), default="manual")  # manual / scheduled / feedback
    # pending / running / done / failed / cancelled（cancelled 由「停止采集」接口触发）
    status = Column(String(32), default="pending", index=True)
    total_count = Column(Integer, default=0)
    new_count = Column(Integer, default=0)
    updated_count = Column(Integer, default=0)   # 字段级融合命中的既有记录数
    skipped_count = Column(Integer, default=0)   # 人工锁定 / 停用 / 合规跳过的条目数
    cancel_requested = Column(Boolean, default=False)  # 协作式取消标志（每页检查）
    error = Column(Text, default="")
    version_id = Column(Integer, default=0)
    # 数据来源：amap=官方 API / web=合规网页爬虫 / seed=离线演示种子 /
    # manual=人工录入。种子与网页源都显式标注，绝不伪装成官方 API 抓取。
    source = Column(String(64), default="amap")
    source_label = Column(String(128), default="")
    # 抓取过程实时可见：progress 百分比、current_step 当前步骤、
    # items_json 最近抓到的 POI 名称、log_json 合规检查与逐页日志、
    # config_json 本次任务的可配置参数（供评委核对「爬了什么、怎么爬的」）。
    progress = Column(Integer, default=0)
    current_step = Column(Text, default="")
    items_json = Column(Text, default="[]")
    log_json = Column(Text, default="[]")
    config_json = Column(Text, default="{}")
    created_at = Column(DateTime, default=_utcnow, index=True)
    finished_at = Column(DateTime, nullable=True)
    cancelled_at = Column(DateTime, nullable=True)


class CrawlItem(Base):
    """抓取内容明细表：逐页逐条记录「页面上的原始值 → 清洗后入库值」。

    赛题四追问「抓取进度和抓取内容怎么展示」。此前 ``crawl_tasks.items_json``
    只存最近 40 个名称字符串，评委看不到「这一页到底抓了什么、哪些是脏数据、
    哪些被人工编辑锁定而跳过」。本表把粒度下沉到条目：

    - ``action`` = inserted / updated / skipped / invalid，分别对应新增入库、
      字段级融合更新、被保护或去重跳过、清洗后判定为脏数据；
    - ``raw_value`` / ``clean_value`` 保存清洗前后的可读对照（截断防撑库）；
    - ``detail`` 存 JSON，含 ``changes``（字段名 / 改前 / 改后 / 来源）与
      ``reason``，让「人工改过的字段不会被重抓覆盖」也能逐条查证。

    只保留结构化条目与公开来源页，不存整页 HTML、不存任何个人信息。
    """
    __tablename__ = "crawl_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, nullable=False, index=True)
    category = Column(String(32), default="bank", index=True)  # bank / community / price
    page_no = Column(Integer, default=0)
    source = Column(String(64), default="")
    poi_id = Column(String(64), default="", index=True)
    name = Column(Text, default="")
    district = Column(String(64), default="")
    action = Column(String(16), default="inserted", index=True)
    raw_value = Column(Text, default="")
    clean_value = Column(Text, default="")
    source_url = Column(Text, default="")
    detail = Column(Text, default="{}")
    created_at = Column(DateTime, default=_utcnow, index=True)


class Correction(Base):
    """用户纠错/补充表：进入审核队列。

    ai_suggestion 保存 AI/规则引擎给出的审核建议（可选能力，见 ai_service.py）。
    旧库通过 main.py 的幂等迁移补列，create_all 不会修改已存在的表。
    """
    __tablename__ = "corrections"

    id = Column(Integer, primary_key=True, autoincrement=True)
    target_type = Column(String(32), default="bank")  # bank / community / new_bank / new_community
    target_id = Column(Integer, nullable=True)  # 关联 banks.id 或 communities.id
    poi_name = Column(Text, default="")
    field = Column(String(64), default="")  # 纠错字段（必须在 EDITABLE_FIELDS 白名单内）
    old_value = Column(Text, default="")
    new_value = Column(Text, default="")
    note = Column(Text, default="")  # 用户说明
    ai_suggestion = Column(Text, default="")  # AI 辅助审核建议，降级时仍会有规则引擎结论
    status = Column(String(32), default="pending", index=True)  # pending / approved / rejected
    reviewer = Column(String(64), default="")
    created_at = Column(DateTime, default=_utcnow)
    reviewed_at = Column(DateTime, nullable=True)


class QueryLog(Base):
    """用户查询行为日志：用于优化抓取策略。"""
    __tablename__ = "query_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    query_type = Column(String(32), default="list")  # list / map / nearby / filter
    keyword = Column(Text, default="")
    city = Column(String(64), default="", index=True)
    district = Column(String(64), default="", index=True)
    filters = Column(JSONB, default=dict)  # 筛选条件
    result_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=_utcnow, index=True)


class SystemState(Base):
    """跨重启的系统状态键值表（如高德配额冷却截止时间）。

    此前配额冷却只存进程内存 `_quota_block_until`，容器一重启就忘记，
    定时器 6 小时后又去撞已耗尽的配额、继续堆 failed 任务。落库后
    启动时读回，冷却跨重启仍然生效。key 为主键，value 存字符串。
    """
    __tablename__ = "system_state"

    key = Column(String(64), primary_key=True)
    value = Column(Text, default="")
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class PriceQuote(Base):
    """房价采集原始凭证表：每条真实采集价都可追溯到具体公开页面。

    与 ``communities.avg_price`` 的关系是「凭证 → 现价」：主表只保留当前
    生效的一条均价，本表保留历次采集的全部原始记录（含历史数据期、
    未匹配到主表小区的记录），因此价格趋势、来源核对与去重都有据可查。

    合规：只存小区级公开汇总均价，不含任何房源明细 / 业主 / 联系方式；
    ``source_url`` 已脱敏（去掉查询串与 Key）；``signature`` 保证重复
    采集不会产生重复凭证。
    """
    __tablename__ = "price_quotes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    community_id = Column(Integer, nullable=True, index=True)  # 匹配到的 communities.id
    poi_id = Column(String(64), default="", index=True)
    name = Column(Text, nullable=False, index=True)
    city = Column(String(64), default="", index=True)
    district = Column(String(64), default="", index=True)
    avg_price = Column(Float, nullable=False)             # 元/㎡
    price_low = Column(Float, nullable=True)
    price_high = Column(Float, nullable=True)
    listing_count = Column(Integer, nullable=True)        # 挂牌 / 样本套数
    built_year = Column(Integer, nullable=True)
    price_kind = Column(String(32), default="listing")   # listing / transaction / reference
    as_of = Column(String(32), default="", index=True)   # 数据期 YYYY-MM
    source_url = Column(Text, default="")                # 脱敏后的公开来源页
    source_site = Column(String(128), default="")
    source_key = Column(String(32), default="price_web")
    crawl_task_id = Column(Integer, default=0, index=True)
    matched = Column(Boolean, default=False, index=True)  # 是否匹配到主表小区
    applied = Column(Boolean, default=False, index=True)  # 是否已回写主表（人工核实价不覆盖）
    signature = Column(String(64), unique=True, index=True, nullable=False)
    # 原始凭证：只留该条记录对应的页面片段（<tr> 原文，限制长度）与整页摘要，
    # 用于评委逐条核对「页面上的数字 → 清洗后的入库值」，不存整页 HTML、不存个人信息。
    raw_snippet = Column(Text, default="")
    page_sha256 = Column(String(64), default="")
    captured_at = Column(DateTime, default=_utcnow, index=True)


class DataEdit(Base):
    """主表变更审计表：管理端人工录入 / 直接编辑的字段级留痕。

    赛题四宣讲明确追问「每条银行和房产信息能不能编辑、编辑入口在哪里」，
    只靠 ``corrections`` 审核队列不够：那是「用户提议 → 管理员审核」的间接
    路径，且只记录用户声称的新值。本表补上管理端直接写主表的可追溯性：

    - ``action`` 区分 create（人工录入一条新 POI）与 update（改已有 POI）；
    - ``changes_json`` 逐字段保存改前 / 改后与中文名，不含主键/版本等内部列；
    - ``source='manual'`` 与 ``crawl_tasks.source`` 的 amap / web / seed 并列，
      让「这条数据是爬虫来的还是人工录入的」在界面和审计里都能直接回答。

    只存字段名与值，不存操作者 IP / UA 等可识别个人信息；``actor`` 是演示用
    的显示名（默认 admin），便于初赛界面说明「谁改的」。
    """

    __tablename__ = "data_edits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    target_type = Column(String(32), default="bank", index=True)   # bank / community
    target_id = Column(Integer, default=0, index=True)
    poi_name = Column(Text, default="")
    action = Column(String(16), default="update", index=True)      # create / update
    changes_json = Column(Text, default="[]")                     # [{field,label,old,new}]
    reason = Column(Text, default="")                              # 本次修改说明
    actor = Column(String(64), default="admin")
    source = Column(String(32), default="manual", index=True)
    created_at = Column(DateTime, default=_utcnow, index=True)
