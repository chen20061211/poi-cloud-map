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
#:
#: P-F3 · worker 数与池的乘法关系：上面 20 是「每个进程」的上限。uvicorn
#: --workers N 时总连接数 = N × 20（另有定时任务等少量常驻连接），N=5 即
#: 100，刚好吃满 PG 默认 max_connections。worker 数由环境变量
#: ``UVICORN_WORKERS`` 控制（backend/Dockerfile 的 CMD 展开，默认 1，
#: compose 两处同样默认 1）。不要盲目调大：先在压测里确认池排队
#: （pool_timeout 5s 报错）真是瓶颈再动；调大 worker 之前必须先确认三点——
#: ① PG 的 max_connections 够 N×20 + 余量；② 进程内状态（map_cache /
#: stats_cache、限流滑动窗口、抓取 2 槽位信号量）是「每进程一份」，多 worker
#: 下缓存命中率下降、限流按进程分桶、抓取槽位不再全局互斥（HA 双副本已接受
#: 这一取舍，见 docker-compose.ha.yml 文件头）；③ 慢查询先被
#: statement_timeout（5s）杀掉，而不是靠加 worker 兜底。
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
    """按方言创建 engine（抽成函数便于单测不真连库地断言参数）。

    P-F9：默认口令护栏——``config.DATABASE_URL`` 的默认值只是本机 localhost
    开发占位（postgres/postgres@localhost）。如果有人把它原样抄到非本机
    部署（主机不是 localhost/127.0.0.1/db），这里直接抛错、拒绝静默连上
    一个弱口令远端库；想连远端库就必须在环境变量里显式配一个非默认口令。
    SQLite（单测）不受影响。
    """
    parsed = make_url(url)
    if parsed.get_backend_name() == "postgresql":
        host = (parsed.host or "").lower()
        if host not in ("localhost", "127.0.0.1", "db", "") and parsed.password == "postgres":
            raise ValueError(
                "DATABASE_URL 仍用默认口令 postgres 却指向非本机主机 "
                f"({parsed.host})：默认口令只允许 localhost 开发用；"
                "请在 .env 里把 POSTGRES_PASSWORD / DATABASE_URL 改成随机强口令"
            )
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
