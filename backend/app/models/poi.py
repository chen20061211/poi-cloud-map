"""赛题四：银行/小区 POI 数据模型。

设计要点：
- bank / community 两张主表存 POI 结构化数据，含经纬度（供地图标注与空间查询）
- 统一用 WGS84 坐标（高德 GCJ-02 需注意，本项目高德 API 返回即 GCJ-02，地图也用高德，故保持一致，注释里说明）
- data_version 表记录每次抓取/更新的版本与来源，满足「数据版本管理」
- crawl_task 表记录抓取任务（定时/手动），支持增量与去重
- correction 表承载用户纠错/补充，进入审核队列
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
    source = Column(String(64), default="amap")  # 数据来源
    version_id = Column(Integer, default=0)  # 关联 data_version.id
    is_active = Column(Boolean, default=True)  # 是否有效（用户反馈关闭后置 False）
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
    built_year = Column(Integer, nullable=True)  # 建成年代（房产字段，可能缺失）
    avg_price = Column(Float, nullable=True)  # 均价（元/㎡）
    # 估价的经验波动带与启发式可信度：与 avg_price 同源于 estate_service 预估，
    # user_verified 真值行两者为 NULL（真实价无需区间）。非统计置信区间/置信度。
    price_low = Column(Float, nullable=True)  # 经验波动带下界（元/㎡）
    price_high = Column(Float, nullable=True)  # 经验波动带上界（元/㎡）
    confidence = Column(Float, nullable=True)  # 启发式可信度评分 0~1
    property_fee = Column(Float, nullable=True)  # 物业费（元/㎡/月）
    facilities = Column(JSONB, default=list)  # 周边配套（学校/医院/地铁等）
    source = Column(String(64), default="amap")
    version_id = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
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
    created_at = Column(DateTime, default=_utcnow)


class CrawlTask(Base):
    """抓取任务表：定时/手动触发记录。"""
    __tablename__ = "crawl_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    category = Column(String(32), default="bank")  # bank / community
    city = Column(String(64), default="", index=True)
    district = Column(String(64), default="")
    keyword = Column(Text, default="")
    trigger_type = Column(String(32), default="manual")  # manual / scheduled / feedback
    status = Column(String(32), default="pending", index=True)  # pending / running / done / failed
    total_count = Column(Integer, default=0)
    new_count = Column(Integer, default=0)
    error = Column(Text, default="")
    version_id = Column(Integer, default=0)
    # 数据来源：amap=真实高德抓取 / seed=离线演示种子（fixture，与高德响应同构）。
    # 种子模式下任务在列表里显式带 seed 标记，绝不伪装成线上真实抓取。
    source = Column(String(64), default="amap")
    created_at = Column(DateTime, default=_utcnow)
    finished_at = Column(DateTime, nullable=True)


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
