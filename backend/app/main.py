"""FastAPI 应用入口：建表 / 幂等迁移 / 定时调度 / 健康检查 / 路由装配。"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.poi_routes import router as poi_router
from app.core.config import settings
from app.core.database import Base, engine
from app.services import search_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("main")


def _migrate_text_columns():
    """兼容旧库：把早期建模的 varchar(n) 自由文本列放宽为 TEXT。

    高德 place/text 返回的 opentime2（营业时间）、type（服务类型）、address 等
    长度不可控，早期 varchar(128) 会让批量 INSERT 抛 StringDataRightTruncation，
    进而导致整个抓取任务被判 failed。create_all 只建表、不改已有列，
    所以这里做一次幂等迁移：仅对仍是 character varying 的列执行 ALTER，
    已迁移过的库直接跳过（不重复重写表）。SQLite 不支持该语法，按方言跳过。
    """
    if engine.dialect.name != "postgresql":
        return
    targets = {
        "banks": ["name", "address", "bank_type", "service_type", "business_hours", "phone"],
        "communities": ["name", "address"],
        "data_versions": ["keyword"],
        "crawl_tasks": ["keyword"],
        "corrections": ["poi_name"],
        "query_logs": ["keyword"],
    }
    with engine.begin() as conn:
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


def _ensure_columns():
    """给存量库补齐后加的列（create_all 不会给已存在的表加列）。

    corrections.ai_suggestion 为 AI 辅助审核建议；缺失时前端按空值处理，
    但后端写入会报错，因此启动阶段必须幂等补列。
    communities 的 price_low / price_high / confidence 为房产估价的经验
    波动带与启发式可信度（estate_service 写入），均为可空列，存量行保持
    NULL 直到下次运行预估（force 重估或补齐缺失）。
    crawl_tasks.source / system_state 分别为「种子模式来源标记」与
    「跨重启系统状态（配额冷却）」——后者由 create_all 建表。
    """
    if engine.dialect.name == "postgresql":
        ddl = "ALTER TABLE corrections ADD COLUMN IF NOT EXISTS ai_suggestion TEXT DEFAULT ''"
        community_ddls = [
            f"ALTER TABLE communities ADD COLUMN IF NOT EXISTS {col} DOUBLE PRECISION"
            for col in ("price_low", "price_high", "confidence")
        ]
        crawl_source_ddl = ("ALTER TABLE crawl_tasks ADD COLUMN IF NOT EXISTS "
                            "source VARCHAR(64) DEFAULT 'amap'")
    else:
        # SQLite 旧版本不支持 IF NOT EXISTS，重复执行报错可安全忽略
        ddl = "ALTER TABLE corrections ADD COLUMN ai_suggestion TEXT DEFAULT ''"
        community_ddls = [
            f"ALTER TABLE communities ADD COLUMN {col} FLOAT"
            for col in ("price_low", "price_high", "confidence")
        ]
        crawl_source_ddl = "ALTER TABLE crawl_tasks ADD COLUMN source VARCHAR(64) DEFAULT 'amap'"
    try:
        with engine.begin() as conn:
            conn.execute(text(ddl))
            for cddl in community_ddls:
                conn.execute(text(cddl))
            conn.execute(text(crawl_source_ddl))
    except Exception as e:  # noqa: BLE001
        # 列缺失会让对应写入接口 500，属于需要人处理的异常，用 warning 而非
        # debug 留痕；/api/health 的 schema_ok 字段同时显式暴露该状态。
        logger.warning("启动补列未完成（列可能已存在，或迁移失败需人工处理）: %s", e)
        return False
    return True


def _ensure_trgm_index():
    """启用 pg_trgm 并给名称/地址建 GIN 索引（PostgreSQL 专用、幂等）。

    搜索栏的中文召回用 ILIKE + pg_trgm 相似度兜错别字；扩展不可用时
    关闭 TRGM_READY，搜索自动退化为纯 ILIKE，不会让接口报错。
    """
    if engine.dialect.name != "postgresql":
        return
    try:
        with engine.begin() as conn:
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


def _ensure_postgis():
    """启用 PostGIS 并给 banks/communities 建空间列与 GiST 索引（幂等、可降级）。

    用于「附近查询」：ST_DWithin + geography(Point,4326) + GiST 空间索引，
    替代应用层逐条 Haversine 全表扫描，几十万点也能毫秒级返回且球面距离精确。
    - CREATE EXTENSION IF NOT EXISTS postgis：扩展不存在时创建；
    - 给两张表各加一个 geography 生成列（从已有 lng/lat 派生，无需回填数据），
      再建 GiST 索引。生成列不占额外存储，但让空间查询能走索引。
    - 任何一步失败（如 postgis 扩展不可用的精简镜像）都只是降级：poi_service
      里检测到空间列不可用时会自动回退到 Python Haversine，接口永远可用。
    """
    if engine.dialect.name != "postgresql":
        return
    try:
        with engine.begin() as conn:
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


# 启动时自动建表 + 幂等迁移（生产环境建议用 alembic）
Base.metadata.create_all(bind=engine)
_schema_ok = True
for _migration in (_migrate_text_columns, _ensure_columns, _ensure_trgm_index,
                   _ensure_postgis):
    try:
        _result = _migration()
        if _migration is _ensure_columns and _result is False:
            _schema_ok = False
    except Exception as e:  # noqa: BLE001
        # 迁移失败不阻断服务启动，但要留日志便于排查
        logger.warning("启动迁移失败 %s: %s", _migration.__name__, e)
        if _migration is _ensure_columns:
            _schema_ok = False

# 启动自愈：① 清洗历史持久化数据里泄露的高德 Key；② 把上次进程遗留的
# pending/running 抓取任务标 failed 并留一条 failed 版本，提示部分数据可能
# 已入库。③ 读回持久化的高德配额冷却（命中 10044 后重启不再失效）。
# 三者都包 try/except，失败只记日志，绝不阻断服务启动。
try:
    from app.core.redaction import scrub_stored_secrets
    scrub_stored_secrets()
except Exception as e:  # noqa: BLE001
    logger.warning("启动密钥清洗失败（不阻断启动）: %s", e)
try:
    from app.services.crawler import recover_interrupted_crawl_tasks
    recover_interrupted_crawl_tasks()
except Exception as e:  # noqa: BLE001
    logger.warning("启动中断任务恢复失败（不阻断启动）: %s", e)
try:
    from app.services.crawler import restore_quota_block
    restore_quota_block()
except Exception as e:  # noqa: BLE001
    logger.warning("启动恢复配额冷却失败（不阻断启动）: %s", e)


async def _scheduled_crawl_loop():
    """定时自动抓取：**stale 区县优先，其次查询热点**（查询驱动的运营闭环）。

    策略：每 6 小时跑一次增量抓取。先用 quality_service 按「距上次成功
    抓取天数（权重 0.7）+ 近 7 天查询热度（权重 0.3）」给区县排序，
    定向重抓前 3 名；每个区县的判定理由会写进日志，可证明查询行为
    真的改变了下一轮抓取区域。全部区县都新鲜且无人查询时回退全城增量；
    新鲜度服务异常时降级为纯查询热点排序，闭环不因统计失败而中断。
    启动留 10 分钟宽限期，避免部署后与手动抓取抢全局串行锁。
    """
    from app.services import crawler
    from app.services import feedback_service
    from app.services import quality_service
    from app.core.database import SessionLocal

    await asyncio.sleep(10 * 60)
    while True:
        try:
            db = SessionLocal()
            try:
                try:
                    priority = quality_service.crawl_priority_regions(
                        db, limit=3, city=settings.AMAP_CITY)
                except Exception as e:  # noqa: BLE001
                    logger.warning("新鲜度优先级计算失败，回退查询热点排序: %s", e)
                    priority = [
                        {"district": r["district"], "priority": 0.0,
                         "reason": "查询热点（新鲜度服务不可用，降级）"}
                        for r in feedback_service.hot_query_regions(db, limit=3)
                    ]
            finally:
                db.close()

            if priority:
                for region in priority:
                    logger.info("定时抓取（%s；priority=%s；%s）",
                                region["district"], region["priority"], region["reason"])
                    crawler.run_crawl("bank", city=settings.AMAP_CITY,
                                      district=region["district"], trigger_type="scheduled")
                    crawler.run_crawl("community", city=settings.AMAP_CITY,
                                      district=region["district"], trigger_type="scheduled")
            else:
                logger.info("定时抓取（各区县均新鲜且无查询热点，走常规全城增量）")
                crawler.run_crawl("bank", city=settings.AMAP_CITY, trigger_type="scheduled")
                crawler.run_crawl("community", city=settings.AMAP_CITY, trigger_type="scheduled")
        except crawler.CrawlBusy as e:  # noqa: BLE001
            # 抓取槽位已满只记录并忽略，不能影响定时调度主流程
            logger.info("定时抓取跳过（已有任务占用抓取槽位）: %s", e)
        except Exception as e:  # noqa: BLE001
            logger.warning("定时抓取异常: %s", e)

        await asyncio.sleep(6 * 3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 高德「基础搜索服务」个人学习减免只有 15 元/月（约 5000 次调用），
    # 额度紧张时把 SCHEDULE_CRAWL_ENABLED 设为 false，避免后台定时任务静默烧额度。
    task = None
    if settings.SCHEDULE_CRAWL_ENABLED:
        task = asyncio.create_task(_scheduled_crawl_loop())
        logger.info("定时抓取调度器已启动")
    else:
        logger.info("定时抓取调度器已关闭（SCHEDULE_CRAWL_ENABLED=false），仅保留手动触发")
    yield
    if task:
        task.cancel()


# 文档路径放在 /api/ 下，才能经前端 nginx 的 /api/ 反代从外部访问
# （nginx 只反代 /api/，/docs 会被 SPA 回退吃掉）
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description=(
        "银行 / 小区 POI 信息采集与查询系统。数据源为高德官方 Web 服务 API，"
        "提供地图式 / 列表式 / 组合关联 / 统计查询，并形成"
        "「抓取 → 查询 → 纠错 → 审核 → 回写 → 再抓取」的完整业务闭环。"
    ),
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

# CORS：通配来源时必须关闭 credentials，否则浏览器会直接拒绝响应
_origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()] or ["*"]
_wildcard = "*" in _origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=not _wildcard,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# gzip 响应压缩：/poi/map 全量点位（约 3900 点、1MB JSON）压缩后约 200KB，
# 首屏加载提速数倍。>=1000 字节才压缩，小响应不浪费 CPU。
app.add_middleware(GZipMiddleware, minimum_size=1000)

app.include_router(poi_router, prefix="/api")


def _health_response() -> JSONResponse:
    """探活实际逻辑：连库校验 + 鉴权三态，返回带状态码的 JSON。

    两个路径共用同一份实现，但各自是独立的处理函数——若直接把两个
    @app.api_route 叠加在同一个函数上，FastAPI 会用同一个函数名生成
    operation_id，OpenAPI 装配时抛 Duplicate Operation ID 警告。
    """
    db_ok = True
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001
        db_ok = False
        logger.warning("健康检查：数据库连接失败 %s", e)
    # 鉴权三态：token=已配置令牌；demo=未配置但允许匿名（离线演示）；
    # locked=未配置且 fail-closed（写接口被禁用）。
    if settings.ADMIN_TOKEN:
        auth_state = "token"
    elif settings.ALLOW_ANONYMOUS_ADMIN:
        auth_state = "demo"
    else:
        auth_state = "locked"
    # 配额冷却剩余（秒）：命中高德 10044 后 >0，演示「失败可观测、自动恢复」
    from app.services.crawler import _quota_block_remaining
    payload = {
        "status": "ok" if db_ok else "degraded",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "db": "ok" if db_ok else "error",
        "ai": "llm" if settings.LLM_API_KEY else "rules",
        "auth": auth_state,
        # 启动幂等迁移是否完成（corrections.ai_suggestion 等补列）；False 时
        # 对应写入接口可能 500，属于需要人工处理的部署异常，探活直接可见
        "schema_ok": _schema_ok,
        "crawl": {
            "mode": "seed" if settings.SEED_CRAWL_MODE else "amap",
            "quota_block_remaining": round(_quota_block_remaining()),
        },
    }
    return JSONResponse(content=payload, status_code=200 if db_ok else 503)


# 显式声明 HEAD：FastAPI 的 @app.get 只注册 GET，不会像 Starlette Route 那样
# 自动补 HEAD，导致 `curl -I /api/health`、部分云监控 / 负载均衡的 HEAD 探测
# 拿到 405，把存活实例误判为故障。探活接口必须同时支持 HEAD。
@app.api_route("/api/health", methods=["GET", "HEAD"], tags=["system"],
               summary="健康检查（经 nginx 反代）", include_in_schema=False)
def health_api():
    return _health_response()


@app.api_route("/health", methods=["GET"], tags=["system"],
               summary="健康检查（容器内部探活）")
def health():
    """探活 + 依赖状态。数据库不可用时返回 503，供 Compose healthcheck / 前端状态灯使用。"""
    return _health_response()


@app.head("/health", tags=["system"], include_in_schema=False)
def health_head():
    """HEAD 探活（不单独进文档）。

    GET 与 HEAD 必须拆成两个路由：FastAPI 给 ``api_route(methods=["GET","HEAD"])``
    的两个方法生成同一个 operationId（``函数名_路径``，不含 method），
    生成 OpenAPI 时会打 ``Duplicate Operation ID`` 警告，Swagger UI 里也会出现
    两个指向同一锚点的折叠项。拆开后 operationId 各自唯一，文档干净。
    """
    return _health_response()


@app.get("/", include_in_schema=False)
def root():
    return {"app": settings.APP_NAME, "version": settings.APP_VERSION,
            "docs": "/api/docs", "health": "/api/health"}
