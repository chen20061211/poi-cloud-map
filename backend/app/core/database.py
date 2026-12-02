"""数据库连接与会话管理。"""
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import declarative_base, sessionmaker

from app.core.config import settings

#: ---- 连接池容量：与请求线程池对齐 ----
#: uvicorn 单 worker 跑 FastAPI 的同步路由时用的是 anyio 的 40 线程池，
#: 也就是「同一时刻最多 40 个请求在处理」。SQLAlchemy 默认 pool_size=5 +
#: max_overflow=10 = 15，第 16 个并发请求会卡在 pool_timeout（默认 30 秒）
#: 排队，期间连 /health 这种不碰库的探针也被拖住，表现为整个服务「假死」。
#: 10+10=20 是折中：覆盖演示/中小流量下的并发，又不至于把 PG 的连接数
#: （默认 max_connections=100）一次吃满——容器可能多副本共享一个库。
#: pool_timeout 从 30 秒收到 5 秒：池满时快速失败比长时间挂起更利于定位。
PG_POOL_SIZE = 10
PG_MAX_OVERFLOW = 10
PG_POOL_TIMEOUT = 5
#: 连接复用上限 30 分钟：高于常见 PG/中间件的 idle timeout（通常 5~15 分钟
#: 已有 TCP keepalive），又远低于长连接导致的内存/服务端状态堆积。
PG_POOL_RECYCLE = 1800
#: 语句超时 5 秒：慢查询（例如大表全扫）会一直占着连接不放，几个慢查询就能
#: 把 20 个连接耗尽，再把池排队放大成全局故障。让 PG 端主动杀掉超过 5 秒的
#: 语句，连接能及时归还。注意通过 libpq 的 ``options`` 传给后端，不是 SQLAlchemy 参数。
PG_STATEMENT_TIMEOUT_MS = 5000
#: 空闲事务超时 15 秒：防止异常中断或忘记提交的事务长期处于 idle in transaction，
#: 持续占用行锁、阻塞 VACUUM 并耗尽连接池。
PG_IDLE_IN_TX_TIMEOUT_MS = 15000


def engine_kwargs(url: str) -> dict:
    """按方言给出 ``create_engine`` 参数。

    为什么要分支：SQLite（单测全是内存 SQLite）既不支持连接池参数，也不认
    libpq 的 ``options``——真传进去 psycopg 之外的驱动会直接抛
    ``TypeError: 'options' is an invalid keyword argument``，测试会全线报错。
    所以 SQLite 只保留 pool_pre_ping，其余交给默认值（内存库本来就只有一条连接）。
    """
    backend = make_url(url).get_backend_name()
    if backend != "postgresql":
        return {"pool_pre_ping": True}
    return {
        "pool_size": PG_POOL_SIZE,
        "max_overflow": PG_MAX_OVERFLOW,
        "pool_timeout": PG_POOL_TIMEOUT,
        "pool_recycle": PG_POOL_RECYCLE,
        "pool_pre_ping": True,
        "connect_args": {
            "options": (
                f"-c statement_timeout={PG_STATEMENT_TIMEOUT_MS} "
                f"-c idle_in_transaction_session_timeout={PG_IDLE_IN_TX_TIMEOUT_MS}"
            ),
        },
    }


def build_engine(url: str):
    """按方言创建 engine（抽成函数便于单测不真连库地断言参数）。"""
    return create_engine(url, **engine_kwargs(url))


engine = build_engine(settings.DATABASE_URL)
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
