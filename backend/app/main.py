"""FastAPI 应用入口。"""
import logging
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.core.config import settings
from app.core.database import Base, engine

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("main")

# 启动时自动建表（生产环境建议用 alembic 迁移）
Base.metadata.create_all(bind=engine)

app = FastAPI(title=settings.APP_NAME, version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")


@app.on_event("startup")
def startup_event():
    """应用启动时，在后台线程启动飞书长连接（若已配置密钥）。"""
    if settings.FEISHU_APP_ID and settings.FEISHU_APP_SECRET:
        try:
            from app.connectors.feishu_ws import start_feishu_long_connection

            t = threading.Thread(target=start_feishu_long_connection, daemon=True)
            t.start()
            logger.info("飞书长连接已在后台启动")
        except Exception as e:  # noqa: BLE001
            logger.error("飞书长连接启动失败: %s", e)
    else:
        logger.warning("未配置飞书密钥，跳过长连接")


@app.get("/")
def root():
    return {"app": settings.APP_NAME, "docs": "/docs"}
