"""数据保留期清理：给「只增不减」的运营表定一个明确的保留窗口。

为什么需要：``query_logs`` 每个列表 / 地图请求都写一行，``crawl_items`` 每个
POI 一行且含原文与清洗文本，``crawl_tasks`` 每次抓取一行。三者都是「过程
证据」，不是业务主数据，长期单调增长会拖慢备份、撑大数据库，也让统计接口
（热点区县、新鲜度）扫描越来越多历史行。

清理口径（本轮只删「过程数据」）：
- ``crawl_items``：超过 ``item_days`` 的明细删除（明细只用于「这一页抓到了
  什么」的过程展示，历史明细可丢弃）；
- ``query_logs``：超过 ``log_days`` 的查询日志删除（热点统计按累计值算，
  保留最近一个季度足够驱动「查询热点 → 定向重抓」的闭环）；
- ``crawl_tasks``：只保留最近 ``keep_tasks`` 个任务，被删除任务的
  ``crawl_items`` 一并删除，避免留下查不到所属任务的孤儿明细；
- ``price_quotes`` / ``data_versions``：**不删**。前者是房价「每一分钱都能
  追溯到公开页面」的原始凭证，后者是数据变更的版本证据，删掉会直接破坏
  项目主打的「数据可追溯」。本轮只在返回值里给出当前行数，供运维观察增长，
  将来要归档时再单独设计冷表导出。

清理任务必须可重入（重复执行只会删得更少）、失败只记日志不影响服务启动，
因此真正的调度入口是 ``run_daily_retention``：它自建 session 并吞掉异常。
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func

from app.core.database import SessionLocal
from app.models.poi import CrawlItem, CrawlTask, DataVersion, PriceQuote, QueryLog

logger = logging.getLogger("retention")

#: 单条 DELETE 里 IN (...) 的 id 数量上限。任务数可能上万，一条超长 SQL
#: 既难读也可能触发数据库的参数个数限制，这里按批删。
_ID_CHUNK = 500


def _utcnow() -> datetime:
    """naive UTC，与 models/poi.py 的 ``_utcnow`` 同口径（表里存的就是 naive UTC）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _delete_tasks(db, doomed_ids: list[int]) -> tuple[int, int]:
    """删除指定任务及其明细，返回 ``(删掉的明细数, 删掉的任务数)``。

    先删明细再删任务：明细表没有外键约束，顺序反了会留下指向已删任务的
    孤儿行，``/crawl/tasks/{id}/items`` 也就再没有归属可查。
    """
    items = 0
    tasks = 0
    for start in range(0, len(doomed_ids), _ID_CHUNK):
        chunk = doomed_ids[start:start + _ID_CHUNK]
        items += db.query(CrawlItem).filter(
            CrawlItem.task_id.in_(chunk)).delete(synchronize_session=False)
        tasks += db.query(CrawlTask).filter(
            CrawlTask.id.in_(chunk)).delete(synchronize_session=False)
    return items, tasks


def purge_old_rows(db=None, *, item_days: int = 90, log_days: int = 90,
                   keep_tasks: int = 50) -> dict:
    """清理过期过程数据，返回各表删除条数与留存表当前行数。

    :param db: 已有会话（测试 / 需要与调用方共享事务时传入）；为 None 时自建
        ``SessionLocal`` 并在结束时关闭。
    :param item_days: ``crawl_items`` 保留天数，<=0 时按 1 天处理（不做「全删」）。
    :param log_days: ``query_logs`` 保留天数，<=0 时按 1 天处理。
    :param keep_tasks: ``crawl_tasks`` 保留最近多少个，至少 1 个——否则一次
        误配置就会把正在执行的任务连同明细全部删掉。

    返回值形如::

        {"crawl_items": 120, "query_logs": 340, "crawl_tasks": 10,
         "crawl_items_expired": 100, "crawl_items_with_purged_tasks": 20,
         "crawl_tasks_kept": 50, "price_quotes": 8123, "data_versions": 640}

    ``crawl_items`` 是两种删除来源的合计（过期 + 被删任务的明细），便于
    运维只盯一个总数；两个分项用于判断增长到底来自抓取量还是日志量。
    """
    own_session = db is None
    if own_session:
        db = SessionLocal()

    item_days = max(1, int(item_days))
    log_days = max(1, int(log_days))
    keep_tasks = max(1, int(keep_tasks))
    now = _utcnow()
    try:
        expired_items = db.query(CrawlItem).filter(
            CrawlItem.created_at < now - timedelta(days=item_days),
        ).delete(synchronize_session=False)
        expired_logs = db.query(QueryLog).filter(
            QueryLog.created_at < now - timedelta(days=log_days),
        ).delete(synchronize_session=False)

        # 只保留 id 最大的 keep_tasks 个任务（id 自增，倒序即「最近」）
        kept_ids = [row[0] for row in db.query(CrawlTask.id)
                    .order_by(CrawlTask.id.desc()).limit(keep_tasks).all()]
        query = db.query(CrawlTask.id)
        if kept_ids:
            query = query.filter(~CrawlTask.id.in_(kept_ids))
        doomed_ids = [row[0] for row in query.all()]
        orphan_items, deleted_tasks = _delete_tasks(db, doomed_ids)

        # 留存表只统计不删：它们是可追溯凭证与版本证据
        quotes_total = int(db.query(func.count(PriceQuote.id)).scalar() or 0)
        versions_total = int(db.query(func.count(DataVersion.id)).scalar() or 0)

        db.commit()

        result = {
            "crawl_items": expired_items + orphan_items,
            "query_logs": expired_logs,
            "crawl_tasks": deleted_tasks,
            "crawl_items_expired": expired_items,
            "crawl_items_with_purged_tasks": orphan_items,
            "crawl_tasks_kept": len(kept_ids),
            "price_quotes": quotes_total,
            "data_versions": versions_total,
        }
        # 逐项 INFO：运维在日志里能直接看出「这次清了多少、留存表涨到多少」
        logger.info("保留期清理：crawl_items 删除 %s 条（过期 %s + 随任务 %s）",
                    result["crawl_items"], expired_items, orphan_items)
        logger.info("保留期清理：query_logs 删除 %s 条（保留 %s 天）",
                    expired_logs, log_days)
        logger.info("保留期清理：crawl_tasks 删除 %s 条（保留最近 %s 个）",
                    deleted_tasks, keep_tasks)
        # 留存表不删，只报数：行数持续上涨时应改用归档而不是直接删
        logger.info("保留期清理：price_quotes %s 行 / data_versions %s 行（仅统计不删除）",
                    quotes_total, versions_total)
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        if own_session:
            db.close()


def run_daily_retention() -> dict:
    """调度入口：自建会话执行一次清理，异常只记日志、绝不上抛。

    背景线程 / 定时任务里的清理失败不允许影响服务可用性，也不允许打断
    24 小时的循环；失败时返回带 ``error`` 的字典，调用方可直接打日志。
    """
    try:
        return purge_old_rows()
    except Exception as e:  # noqa: BLE001
        logger.exception("保留期清理失败（不影响服务运行）: %s", e)
        return {"error": str(e), "crawl_items": 0, "query_logs": 0, "crawl_tasks": 0}
