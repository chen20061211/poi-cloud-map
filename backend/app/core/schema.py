"""启动期幂等迁移：从 ``main.py`` 抽出来，便于单测直接拿临时引擎跑。

调用方只负责「按顺序跑一遍、失败不阻断启动」，这里保证每一步自身是幂等的：
- 补列前先查列是否存在，存在就跳过——**不再靠捕获 "duplicate column" 报错**
  （旧实现把「列已存在」当成失败，导致 SQLite 上每次启动都打 WARNING 且
  ``/api/health`` 的 ``schema_ok`` 恒为 false）；
- 字段扩容只对仍是 character varying 的列执行；
- 扩展类迁移（pg_trgm / PostGIS）失败即降级，不抛异常给调用方。
"""
import logging

from sqlalchemy import inspect, text

logger = logging.getLogger("main.schema")

#: 后加的列：表 -> [(列名, 类型与默认值)]
#: 类型写法在 PostgreSQL 与 SQLite 上都成立，因此不必按方言分支。
COLUMN_PATCHES = {
    "corrections": [("ai_suggestion", "TEXT DEFAULT ''")],
    # 乐观锁版本号：旧库补列时给 DEFAULT 1，已有行从 1 开始，不会与界面冲突。
    "banks": [("revision", "INTEGER DEFAULT 1")],
    "communities": [
        ("revision", "INTEGER DEFAULT 1"),
        ("price_low", "FLOAT"),
        ("price_high", "FLOAT"),
        ("confidence", "FLOAT"),
        # 房价来源追溯：真实采集价 / 数据期 / 来源页 / 样本数
        ("price_origin", "VARCHAR(32) DEFAULT ''"),
        ("price_as_of", "VARCHAR(32) DEFAULT ''"),
        ("price_ref_url", "TEXT DEFAULT ''"),
        ("price_sample_count", "INTEGER DEFAULT 0"),
    ],
    # 多源采集与「抓取过程可见」新增列：旧库靠 ensure_columns 幂等补齐，
    # create_all 不会修改已存在的表，因此这里必须与 models/poi.py 同步。
    "crawl_tasks": [
        ("source", "VARCHAR(64) DEFAULT 'amap'"),
        ("source_label", "VARCHAR(128) DEFAULT ''"),
        ("progress", "INTEGER DEFAULT 0"),
        ("current_step", "TEXT DEFAULT ''"),
        ("items_json", "TEXT DEFAULT '[]'"),
        ("log_json", "TEXT DEFAULT '[]'"),
        ("config_json", "TEXT DEFAULT '{}'"),
        # 过程可控与分类计数：停止采集标志、字段级更新数、合规/人工保护跳过数
        ("updated_count", "INTEGER DEFAULT 0"),
        ("skipped_count", "INTEGER DEFAULT 0"),
        ("cancel_requested", "BOOLEAN DEFAULT FALSE"),
        ("cancelled_at", "TIMESTAMP NULL"),
    ],
    # 原始凭证新增：页面片段与整页摘要，供逐条核对「页面数字 → 入库值」
    "price_quotes": [
        ("raw_snippet", "TEXT DEFAULT ''"),
        ("page_sha256", "VARCHAR(64) DEFAULT ''"),
    ],
}

#: 高频过滤列的普通索引。旧库靠 create_all 不会补索引，这里幂等补齐；
#: 名字与模型 ``index=True`` 生成的默认名一致，新库会被 IF NOT EXISTS 跳过。
INDEX_PATCHES = [
    ("ix_banks_is_active", "banks", "is_active"),
    ("ix_communities_is_active", "communities", "is_active"),
    ("ix_communities_price_origin", "communities", "price_origin"),
    ("ix_crawl_tasks_created_at", "crawl_tasks", "created_at"),
    ("ix_price_quotes_matched", "price_quotes", "matched"),
    ("ix_price_quotes_applied", "price_quotes", "applied"),
    ("ix_data_versions_created_at", "data_versions", "created_at"),
    ("ix_crawl_items_action", "crawl_items", "action"),
]


def migrate_text_columns(bind):
    """兼容旧库：把早期建模的 varchar(n) 自由文本列放宽为 TEXT。

    高德 place/text 返回的 opentime2（营业时间）、type（服务类型）、address 等
    长度不可控，早期 varchar(128) 会让批量 INSERT 抛 StringDataRightTruncation，
    进而导致整个抓取任务被判 failed。create_all 只建表、不改已有列，
    所以这里做一次幂等迁移：仅对仍是 character varying 的列执行 ALTER，
    已迁移过的库直接跳过（不重复重写表）。SQLite 不支持该语法，按方言跳过。
    """
    if bind.dialect.name != "postgresql":
        return
    targets = {
        "banks": ["name", "address", "bank_type", "service_type", "business_hours", "phone"],
        "communities": ["name", "address"],
        "data_versions": ["keyword"],
        "crawl_tasks": ["keyword"],
        "corrections": ["poi_name"],
        "query_logs": ["keyword"],
    }
    with bind.begin() as conn:
        for table, columns in targets.items():
            rows = conn.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=:t "
                "AND data_type='character varying'"
            ), {"t": table}).fetchall()
            varchar_cols = {r[0] for r in rows}
            for col in columns:
                if col in varchar_cols:
                    conn.execute(text(f'ALTER TABLE "{table}" ALTER COLUMN "{col}" TYPE TEXT'))
                    logger.info("字段扩容: %s.%s -> TEXT", table, col)


def ensure_columns(bind):
    """补齐后加的列；返回 True 表示目标列全部就位（缺一列或整表缺失即 False）。

    幂等靠「先查存在性」而不是「先执行再吃报错」：``inspect`` 拿到的列清单是
    当前库的事实，列已存在时直接跳过，因此重复启动不会产生任何报错日志，
    ``schema_ok`` 也只在真的缺列时才为 False。

    「表本身不存在」与「列已存在」必须区分：前者说明库结构不完整（例如连
    ``create_all`` 都没跑成、或用了错库），此时补列无从谈起，如实返回 False
    并告警；后者是正常幂等，静默跳过。早期实现把两者都当成功，``schema_ok``
    对空库也报 true，等于把「写接口必 500」的故障藏起来。
    """
    missing_tables: list[str] = []
    try:
        with bind.begin() as conn:
            inspector = inspect(conn)
            tables = set(inspector.get_table_names())
            for table, patches in COLUMN_PATCHES.items():
                if table not in tables:
                    # 表还没建（例如裁剪过的测试库）时跳过补列，但记下来——
                    # 整表缺失是「库结构不完整」，不能当成功。
                    missing_tables.append(table)
                    continue
                existing = {c["name"] for c in inspector.get_columns(table)}
                for column, ddl_type in patches:
                    if column in existing:
                        continue
                    conn.execute(text(
                        f'ALTER TABLE "{table}" ADD COLUMN "{column}" {ddl_type}'
                    ))
                    logger.info("补列: %s.%s", table, column)
    except Exception as exc:  # noqa: BLE001
        # 列缺失会让对应写入接口 500，属于需要人处理的异常，用 warning 而非
        # debug 留痕；/api/health 的 schema_ok 字段同时显式暴露该状态。
        logger.warning("启动补列未完成（需人工处理）: %s", exc)
        return False
    if missing_tables:
        logger.warning("启动补列未完成：以下表不存在，库结构不完整（需人工处理）: %s",
                       ", ".join(missing_tables))
        return False
    return True


def ensure_indexes(bind):
    """幂等补齐高频过滤列的普通索引（PostgreSQL / SQLite 通用）。

    ``create_all`` 只对新表建索引，已存在的旧表不会被 ALTER。列表查询、
    停用清单、任务历史、凭证匹配率都依赖这些列，缺索引时数据一多就全表扫。
    索引名与模型 ``index=True`` 的默认名一致，新库会被 IF NOT EXISTS 跳过。
    """
    try:
        with bind.begin() as conn:
            inspector = inspect(conn)
            tables = set(inspector.get_table_names())
            for name, table, column in INDEX_PATCHES:
                if table not in tables:
                    continue
                columns = {c["name"] for c in inspector.get_columns(table)}
                if column not in columns:
                    continue
                existing = {i["name"] for i in inspector.get_indexes(table)}
                if name in existing:
                    continue
                conn.execute(text(
                    f'CREATE INDEX IF NOT EXISTS "{name}" ON "{table}" ("{column}")'
                ))
                logger.info("补索引: %s", name)
    except Exception as exc:  # noqa: BLE001
        # 索引只影响性能，失败不阻断启动、也不影响 schema_ok（写入不依赖它）
        logger.warning("启动补索引未完成（仅影响性能）: %s", exc)
        return False
    return True


def ensure_trgm_index(bind, search_service=None):
    """启用 pg_trgm 并给名称/地址建 GIN 索引（PostgreSQL 专用、幂等）。

    搜索栏的中文召回用 ILIKE + pg_trgm 相似度兜错别字；扩展不可用时
    关闭 TRGM_READY，搜索自动退化为纯 ILIKE，不会让接口报错。
    """
    if bind.dialect.name != "postgresql":
        return
    if search_service is None:
        from app.services import search_service as _search_service
        search_service = _search_service
    try:
        with bind.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            for table in ("banks", "communities"):
                for column in ("name", "address"):
                    conn.execute(text(
                        f'CREATE INDEX IF NOT EXISTS "ix_{table}_{column}_trgm" '
                        f'ON "{table}" USING gin ("{column}" gin_trgm_ops)'
                    ))
        search_service.TRGM_READY = True
        logger.info("pg_trgm 搜索索引就绪")
    except Exception as exc:  # noqa: BLE001
        logger.warning("pg_trgm 不可用，搜索退化为 ILIKE：%s", exc)


def ensure_postgis(bind):
    """启用 PostGIS 并给 banks/communities 建空间列与 GiST 索引（幂等、可降级）。

    用于「附近查询」：ST_DWithin + geography(Point,4326) + GiST 空间索引，
    替代应用层逐条 Haversine 全表扫描，几十万点也能毫秒级返回且球面距离精确。
    - CREATE EXTENSION IF NOT EXISTS postgis：扩展不存在时创建；
    - 给两张表各加一个 geography 生成列（从已有 lng/lat 派生，无需回填数据），
      再建 GiST 索引。生成列不占额外存储，但让空间查询能走索引。
    - 任何一步失败（如 postgis 扩展不可用的精简镜像）都只是降级：poi_service
      里检测到空间列不可用时会自动回退到 Python Haversine，接口永远可用。
    """
    if bind.dialect.name != "postgresql":
        return
    try:
        with bind.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
            for table in ("banks", "communities"):
                conn.execute(text(
                    f'ALTER TABLE "{table}" ADD COLUMN IF NOT EXISTS location '
                    f'geography(Point,4326) GENERATED ALWAYS AS '
                    f'(ST_SetSRID(ST_MakePoint(lng, lat), 4326)::geography) STORED'
                ))
                conn.execute(text(
                    f'CREATE INDEX IF NOT EXISTS "ix_{table}_location_gist" '
                    f'ON "{table}" USING gist (location)'
                ))
        import app.services.poi_service as poi_service
        poi_service.POSTGIS_READY = True
        logger.info("PostGIS 空间索引就绪")
    except Exception as exc:  # noqa: BLE001
        logger.warning("PostGIS 不可用，附近查询回退 Haversine：%s", exc)
