"""FastAPI 应用入口。"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.poi_routes import router as poi_router
from app.core.config import settings
from app.core.database import Base, engine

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


# 启动时自动建表（生产环境建议用 alembic 迁移）
Base.metadata.create_all(bind=engine)
try:
    _migrate_text_columns()
except Exception as e:  # noqa: BLE001
    # 迁移失败不阻断服务启动，但要留日志便于排查
    logger.warning("字段扩容迁移失败: %s", e)


async def _scheduled_crawl_loop():
    """定时自动抓取：按查询热点动态调整抓取频率（查询驱动的运营闭环）。

    策略：每 6 小时跑一次默认抓取；若某区域查询热度高，则在下一轮优先抓取该区域。
    """
    from app.services import crawler
    from app.services import feedback_service
    from app.core.database import SessionLocal

    # 启动宽限期：部署后通常马上会手动触发一轮抓取，
    # 若调度器 30 秒后又自动开一轮，会叠加 QPS 触发高德 10021 限流并产生重复任务。
    await asyncio.sleep(10 * 60)
    while True:
        try:
            # 1. 统计查询热点，优先抓取热门区域
            db = SessionLocal()
            try:
                hot = feedback_service.hot_query_regions(db, limit=3)
            finally:
                db.close()

            if hot:
                for region in hot:
                    logger.info("定时抓取（热门区域 %s）", region["district"])
                    crawler.run_crawl("bank", city=settings.AMAP_CITY,
                                      district=region["district"], trigger_type="scheduled")
                    crawler.run_crawl("community", city=settings.AMAP_CITY,
                                      district=region["district"], trigger_type="scheduled")
            else:
                # 无热点时做一次常规增量更新
                logger.info("定时抓取（常规增量）")
                crawler.run_crawl("bank", city=settings.AMAP_CITY, trigger_type="scheduled")
                crawler.run_crawl("community", city=settings.AMAP_CITY, trigger_type="scheduled")
        except Exception as e:  # noqa: BLE001
            logger.warning("定时抓取异常: %s", e)

        await asyncio.sleep(6 * 3600)  # 6 小时一轮


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_scheduled_crawl_loop())
    logger.info("定时抓取调度器已启动")
    yield
    task.cancel()


# 文档路径放在 /api/ 下，才能经前端 nginx 的 /api/ 反代从外部访问
# （nginx 只反代 /api/，/docs 会被 SPA 回退吃掉）
app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(poi_router, prefix="/api")


@app.get("/")
def root():
    return {"app": settings.APP_NAME, "docs": "/api/docs"}
