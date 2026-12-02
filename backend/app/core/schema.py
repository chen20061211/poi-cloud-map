"""启动期幂等迁移：从 ``main.py`` 抽出来，便于单测直接拿临时引擎跑。

调用方只负责「按顺序跑一遍、失败不阻断启动」，这里保证每一步自身是幂等的：
- 补列前先查列是否存在，存在就跳过——**不再靠捕获 "duplicate column" 报错**
  （旧实现把「列已存在」当成失败，导致 SQLite 上每次启动都打 WARNING 且
  ``/api/health`` 的 ``schema_ok`` 恒为 false）；
- PostgreSQL 上补列用 ``ADD COLUMN IF NOT EXISTS``：判存与加列在服务端原子完成，
  HA 双副本同时启动时后到者不会抛 DuplicateColumn（详见 ``ensure_columns``）；
- 索引以模型元数据为准自动对齐（详见 ``ensure_indexes``），不再依赖手写清单；
- 字段扩容只对仍是 character varying 的列执行；
- 扩展类迁移（pg_trgm / PostGIS）失败即降级，不抛异常给调用方。
"""
import logging

from sqlalchemy import inspect, text

from app.core.database import Base

logger = logging.getLogger("main.schema")

#: 后加的列：表 -> [(列名, 类型与默认值)]
#: 类型写法在 PostgreSQL 与 SQLite 上都成立，因此不必按方言分支。
COLUMN_PATCHES = {
    "corrections": [("ai_suggestion", "TEXT DEFAULT ''")],
    # 乐观锁版本号 + 拼音索引列：旧库补列时自动幂等对齐
    "banks": [
        ("revision", "INTEGER DEFAULT 1"),
        ("pinyin_initials", "VARCHAR(128) DEFAULT ''"),
        ("pinyin_full", "VARCHAR(256) DEFAULT ''"),
    ],
    "communities": [
        ("revision", "INTEGER DEFAULT 1"),
        ("pinyin_initials", "VARCHAR(128) DEFAULT ''"),
        ("pinyin_full", "VARCHAR(256) DEFAULT ''"),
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

#: 手写补充索引清单：(索引名, 表, 列)。
#:
#: 为什么它和「模型元数据自动对齐」并存：模型 ``index=True`` 只能覆盖「当前代码里
#: 声明过的列」，遇到下面两种线上情况就不够了——
#: 1) 某个索引历史上靠手工 SQL 加过，模型里没写（不希望为它改模型语义）；
#: 2) 需要一条模型表达不了的索引（例如后续要加的局部索引 / 特殊 sort 顺序）。
#: 这类索引写在这里即可；与元数据生成的同名索引会去重，不会重复建。
#: 普通列索引现在由 ``ensure_indexes`` 遍历 ``Base.metadata`` 自动生成，
#: 所以本清单只剩「模型里没有、但线上必须补」的兜底职责。
INDEX_PATCHES = [
    ("ix_banks_is_active", "banks", "is_active"),
    ("ix_communities_is_active", "communities", "is_active"),
    ("ix_communities_price_origin", "communities", "price_origin"),
    ("ix_crawl_tasks_created_at", "crawl_tasks", "created_at"),
    ("ix_price_quotes_matched", "price_quotes", "matched"),
    ("ix_price_quotes_applied", "price_quotes", "applied"),
    ("ix_data_versions_created_at", "data_versions", "created_at"),
    ("ix_crawl_items_action", "crawl_items", "action"),
    # 多城市与高频聚合复合索引（覆盖等值过滤 + 区间/时间排序，消除大表全扫）
    ("ix_banks_active_city_district", "banks", ["is_active", "city", "district"]),
    ("ix_communities_active_city_district", "communities", ["is_active", "city", "district"]),
    ("ix_communities_active_city_price", "communities", ["is_active", "city", "avg_price"]),
    ("ix_query_logs_city_district_created", "query_logs", ["city", "district", "created_at"]),
    ("ix_crawl_items_task_action", "crawl_items", ["task_id", "action"]),
    ("ix_price_quotes_city_matched", "price_quotes", ["city", "matched"]),
]


def _metadata_index_specs() -> list[tuple[str, str, list[str], bool]]:
    """从模型元数据生成 ``(索引名, 表, 列清单, 是否唯一)``。

    为什么以元数据为准：``create_all`` 只给新建的表建索引，已存在的旧表不会补；
    而模型的 ``index=True`` 已经散落在四十多个列上（banks.name/city/district、
    price_quotes.captured_at、data_edits.target_id...），手写清单必然追不上。
    改成遍历 ``Base.metadata`` 后，模型加 ``index=True`` 就自动被补齐，不会再有
    「代码里声明了索引、旧库上其实不存在」的静默偏差。

    只产出普通 B-tree：GIN/GiST 这类要走 ``postgresql_using``，它们的建法
    （``gin_trgm_ops``、geography 表达式）由 ``ensure_trgm_index`` /
    ``ensure_postgis`` 单独负责，混进来会生成非法 DDL。
    """
    # 延迟导入：保证所有模型都已注册进 Base.metadata（schema 可能先于 models 被导入）
    import app.models.poi  # noqa: F401

    specs: list[tuple[str, str, list[str], bool]] = []
    for table in Base.metadata.sorted_tables:
        for index in table.indexes:
            if not index.name:
                continue
            using = (getattr(index, "dialect_kwargs", None) or {}).get("postgresql_using")
            if using and using.lower() != "btree":
                continue  # gin / gist / brin 交给各自的扩展迁移
            columns = [getattr(c, "name", None) for c in index.columns]
            if not columns or any(name is None for name in columns):
                continue  # 表达式索引（如 lower(name)）无法按列名重建，跳过
            specs.append((index.name, table.name, list(columns), bool(index.unique)))
    return specs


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

    PostgreSQL 上再加一层 ``IF NOT EXISTS``：``inspect`` 与 ``ALTER`` 之间没有锁，
    HA 双副本同时启动时两边都会看到「列不存在」，后到的 ADD COLUMN 抛
    DuplicateColumn，被 ``main.py`` 吞成 warning 并把 ``schema_ok`` 置 False——
    一个纯属并发的竞态被误报成「库结构不完整」。改成 IF NOT EXISTS 后判存与加列
    在服务端原子完成，两个副本各跑一遍也只有一次真正生效（PG 9.6+ 支持）。
    SQLite 没有该语法，仍走「inspect 先查、缺了才 ALTER」；因为跳过已存在的列，
    重复执行同样不报错。

    「表本身不存在」与「列已存在」必须区分：前者说明库结构不完整（例如连
    ``create_all`` 都没跑成、或用了错库），此时补列无从谈起，如实返回 False
    并告警；后者是正常幂等，静默跳过。早期实现把两者都当成功，``schema_ok``
    对空库也报 true，等于把「写接口必 500」的故障藏起来。
    """
    is_postgres = bind.dialect.name == "postgresql"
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
                        # 已就位：不发任何 DDL。启动时对已有列发 ALTER 会短暂
                        # 取 ACCESS EXCLUSIVE 锁，另一个正在服务的副本会被卡住。
                        continue
                    if_not_exists = "IF NOT EXISTS " if is_postgres else ""
                    conn.execute(text(
                        f'ALTER TABLE "{table}" ADD COLUMN {if_not_exists}"{column}" {ddl_type}'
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
    """幂等补齐普通 B-tree 索引（PostgreSQL / SQLite 通用）。

    ``create_all`` 只对新表建索引，已存在的旧表不会被 ALTER；列表查询、停用清单、
    任务历史、凭证匹配率、小区均价区间筛选都依赖这些列，缺索引时数据一多就全表扫。
    索引清单以模型元数据自动生成（见 ``_metadata_index_specs``），再并上手写的
    ``INDEX_PATCHES`` 兜底，同名去重。

    三个刻意的实现选择：
    1. **每条索引单独开事务**：PG 里一条语句失败会让整个事务进入 aborted 状态，
       后续语句全部报 "current transaction is aborted"——放在同一个事务里就会变成
       「第一条失败，剩下几十条全跳过」。逐条提交才能做到「失败只影响自己」。
    2. **先 inspect 一次拿表/列/索引现状**：已存在的索引直接跳过，正常启动零 DDL；
       缺列（补列没成功）或表缺失时静默跳过，不打无意义的告警。
    3. **DDL 仍带 IF NOT EXISTS**：覆盖 inspect 与 DDL 之间被另一个副本抢先建好的
       竞态，重复执行不会报错。
    """
    # 合并顺序：元数据在前（权威），手写清单在后（仅补模型里没有的）
    specs: dict[str, tuple[str, list[str], bool]] = {}
    for name, table, columns, unique in _metadata_index_specs():
        specs.setdefault(name, (table, columns, unique))
    for name, table, column in INDEX_PATCHES:
        cols = list(column) if isinstance(column, (list, tuple)) else [column]
        specs.setdefault(name, (table, cols, False))

    try:
        with bind.begin() as conn:
            inspector = inspect(conn)
            tables = set(inspector.get_table_names())
            existing_columns = {t: {c["name"] for c in inspector.get_columns(t)} for t in tables}
            existing_indexes = {t: {i["name"] for i in inspector.get_indexes(t)} for t in tables}
    except Exception as exc:  # noqa: BLE001
        # 索引只影响性能，失败不阻断启动、也不影响 schema_ok（写入不依赖它）
        logger.warning("启动补索引未完成（仅影响性能）: %s", exc)
        return False

    created = 0
    failed = 0
    for name, (table, columns, unique) in specs.items():
        if table not in tables:
            logger.debug("跳过索引 %s：表 %s 不存在", name, table)
            continue
        if any(column not in existing_columns[table] for column in columns):
            logger.debug("跳过索引 %s：列未就位（补列未成功）", name)
            continue
        if name in existing_indexes[table]:
            continue
        column_list = ", ".join(f'"{column}"' for column in columns)
        keyword = "CREATE UNIQUE INDEX" if unique else "CREATE INDEX"
        try:
            with bind.begin() as conn:
                conn.execute(text(
                    f'{keyword} IF NOT EXISTS "{name}" ON "{table}" ({column_list})'
                ))
            created += 1
            logger.info("补索引: %s(%s)", name, column_list)
        except Exception as exc:  # noqa: BLE001
            # 单条失败不影响后面的索引，也不阻断启动
            failed += 1
            logger.warning("补索引失败: %s (%s)", name, exc)
    if created or failed:
        logger.info("启动补索引完成：新建 %d 条，失败 %d 条", created, failed)
    return failed == 0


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
