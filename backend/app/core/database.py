"""数据库连接与会话管理。"""
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.core.config import settings

engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
# 关闭 commit 后自动过期：列表接口会在返回前记录查询日志（写库并 commit），
# 若 ORM 实例被 expire，FastAPI 序列化时字段已清空，接口会返回 [{},{}]。
# 服务层已做显式序列化，这里再加一道底层防线。
SessionLocal = sessionmaker(autocommit=False, autoflush=False, expire_on_commit=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
