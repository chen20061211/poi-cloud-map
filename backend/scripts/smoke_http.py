"""HTTP 冒烟：用临时 SQLite 起真实 FastAPI 应用，逐个打关键接口并断言。

为什么单独做一个脚本而不是写成 pytest：它要在「导入 app.main」的前提下跑，
而 ``app.main`` 一导入就会建表 / 做补列迁移 / 起调度器——那是真实部署行为，
不该混进单元测试的进程里（会造成测试顺序耦合与环境变量污染）。做成独立
脚本后，本地一条命令、CI 一条命令都能跑，且与部署后的真实链路一致。

用法（在 backend 目录下）：
    python scripts/smoke_http.py

退出码：0 = 全绿；1 = 有断言失败（CI 直接据此判红）。
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

# 冒烟输出要能一眼看出「哪条断言失败」：httpx 默认每个请求打一行 INFO，
# 会把 30 条断言冲得看不清，这里只保留 WARNING 以上。
logging.getLogger("httpx").setLevel(logging.WARNING)

# Starlette 测试客户端对 httpx 的弃用提示（上游尚未切到 httpx2），
# 属于第三方噪音、与本项目代码无关；精确匹配消息后忽略，其它告警照常暴露。
# 注意：StarletteDeprecationWarning 是自定义类，不一定继承 DeprecationWarning，
# 因此这里按 Warning 大类匹配消息，靠正则保证只拦这一条。
warnings.filterwarnings(
    "ignore",
    message=r".*with `?starlette\.testclient`? is deprecated; install `?httpx2`?.*",
    category=Warning,
)

# 必须在导入 app.* 之前设置：app.core.config 在导入时就把 .env 与进程环境变量
# 读进 Settings，晚一步设置就会连到真实的 PostgreSQL 上。
_TMP = tempfile.mkdtemp(prefix="poi_smoke_")
os.environ["DATABASE_URL"] = (
    "sqlite+pysqlite:///" + os.path.join(_TMP, "smoke.db").replace("\\", "/")
)
os.environ["AMAP_KEY"] = ""
os.environ["SCHEDULE_CRAWL_ENABLED"] = "false"
os.environ["LLM_API_KEY"] = ""
os.environ["SEED_CRAWL_MODE"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.poi import Bank, Community  # noqa: E402

FAILED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  ({detail})" if detail else ""))
    if not ok:
        FAILED.append(name)


def seed() -> None:
    db = SessionLocal()
    db.add_all([
        Bank(poi_id="B1", name="招商银行(科技园支行)", city="深圳市", district="南山区",
             lng=113.94, lat=22.53, address="科技园路1号", bank_type="招商银行",
             service_type="营业厅", business_hours="9-17", phone="0755-1", tags=["金融"],
             is_active=True),
        Bank(poi_id="B2", name="中国工商银行(福田支行)", city="深圳市", district="福田区",
             lng=114.05, lat=22.54, address="深南大道1号", bank_type="工商银行",
             service_type="支行", is_active=True),
        Community(poi_id="C1", name="科苑花园", city="深圳市", district="南山区",
                  lng=113.95, lat=22.52, address="科苑路2号", avg_price=48000.0,
                  built_year=2002, property_fee=2.5, price_low=43200.0,
                  price_high=52800.0, confidence=0.72,
                  facilities=[{"type": "地铁", "name": "科苑站"}],
                  source="amap", price_origin="estimated", is_active=True),
        Community(poi_id="C2", name="梅林新村", city="深圳市", district="福田区",
                  lng=114.06, lat=22.57, address="梅林路3号", avg_price=72000.0,
                  built_year=1998, property_fee=1.8,
                  source="amap", price_origin="estimated", is_active=True),
    ])
    db.commit()
    db.close()


def main() -> int:
    seed()
    client = TestClient(app)

    print("[1] 探活与首页")
    r = client.get("/api/health")
    body = r.json() if r.status_code == 200 else {}
    check("GET /api/health 200", r.status_code == 200, str(r.status_code))
    check("HEAD /api/health 200", client.head("/api/health").status_code == 200)
    check("GET /health 200", client.get("/health").status_code == 200)
    check("health 带 schema_ok", "schema_ok" in body, str(sorted(body)[:6]))
    # schema_ok 为 false 意味着补列迁移没完成，对应写入接口会 500；这条曾经在
    # SQLite 上恒为 false（旧实现把「列已存在」当成失败），所以必须断言为真值。
    check("health schema_ok=true", body.get("schema_ok") is True, repr(body.get("schema_ok")))

    print("[2] 列表查询（已补 response_model）")
    r = client.get("/api/poi/banks")
    check("GET /api/poi/banks 200", r.status_code == 200)
    check("banks 返回 2 条", r.json().get("total") == 2, str(r.json().get("total")))
    check("banks 字段未丢失（bank_type）", "bank_type" in (r.json()["items"][0]))
    r = client.get("/api/poi/communities?price_max=50000")
    check("communities 价格过滤生效", r.json().get("total") == 1, str(r.json().get("total")))
    r = client.get("/api/poi/communities?price_min=60000&price_max=50000")
    check("communities 上下限倒置返回 400", r.status_code == 400, str(r.status_code))

    print("[3] 搜索与一句话查")
    r = client.get("/api/poi/search?keyword=招商&lng=113.94&lat=22.53")
    check("search 命中招行", r.json().get("total") == 1, str(r.json().get("total")))
    check("search 带 distance", r.json()["items"][0].get("distance") is not None)
    r = client.post("/api/poi/search")  # 方法不对，必须 405
    check("search 只接受 GET（405）", r.status_code == 405, str(r.status_code))

    r = client.post("/api/poi/ask", json={"q": "南山区均价5万以下、2000年以后、最便宜的小区"})
    body = r.json()
    check("ask 200", r.status_code == 200, str(r.status_code))
    check("ask 命中科苑花园", body.get("result_count") == 1, str(body.get("result_count")))
    check("ask 回显 interpreted.chips", bool(body.get("interpreted", {}).get("chips")))
    check("ask source=rules（无 Key）", body.get("source") == "rules", str(body.get("source")))

    r = client.post("/api/poi/ask", json={"q": "asdfgh"})
    check("ask 乱码走关键词兜底", r.json().get("fallback") is True)
    r = client.post("/api/poi/ask", json={"q": "南山区的小区", "lng": 114.0})
    check("ask 只给 lng 返回 400", r.status_code == 400, str(r.status_code))

    print("[4] 地图 / 框选 / ETag")
    r = client.get("/api/poi/map")
    check("map 两类都有点位", len(r.json()["banks"]) == 2 and len(r.json()["communities"]) == 2)
    etag = r.headers.get("etag")
    check("map 带 ETag", bool(etag), str(etag)[:12])
    r2 = client.get("/api/poi/map", headers={"If-None-Match": f'W/{etag}'})
    check("map 弱校验命中 304", r2.status_code == 304, str(r2.status_code))
    r = client.get("/api/poi/bounds?min_lng=113.9&min_lat=22.5&max_lng=114.0&max_lat=22.6")
    check("bounds 返回 2 个点位", r.json().get("count") == 2, str(r.json().get("count")))
    r = client.get("/api/poi/bounds?min_lng=114.1&min_lat=22.5&max_lng=114.0&max_lat=22.6")
    check("bounds 边界非法返回 400", r.status_code == 400, str(r.status_code))

    print("[5] 统计与闭环证据")
    for path in ("/api/poi/stats/bank-density", "/api/poi/stats/price-distribution",
                 "/api/poi/stats/hot-regions", "/api/poi/stats/freshness",
                 "/api/poi/stats/closed-loop", "/api/poi/price-baseline"):
        check(f"GET {path} 200", client.get(path).status_code == 200)
    r = client.get("/api/poi/stats/hot-regions")
    check("hot-regions 反映 ask 的区县", r.json()["items"][0]["district"] == "南山区",
          str(r.json()["items"][:1]))

    print("[6] 鉴权 fail-closed")
    # 本地裸跑时 ALLOW_ANONYMOUS_ADMIN 默认 True（部署态由 .env / compose 置 False），
    # 所以这里直接改一次开关来验证「关掉匿名后确实拦得住」，而不是假设部署配置。
    from app.core.config import settings

    check("匿名放行态（本地裸跑默认）可读队列",
          client.get("/api/poi/corrections").status_code == 200)
    old_flag = settings.ALLOW_ANONYMOUS_ADMIN
    settings.ALLOW_ANONYMOUS_ADMIN = False
    try:
        r = client.get("/api/poi/corrections")
        check("关闭匿名后读队列 503", r.status_code == 503, str(r.status_code))
        r = client.post("/api/poi/crawl")
        check("关闭匿名后触发抓取 503", r.status_code in (401, 503), str(r.status_code))
    finally:
        settings.ALLOW_ANONYMOUS_ADMIN = old_flag

    print("[7] OpenAPI 契约")
    spec = app.openapi()
    for path in ("/api/poi/banks", "/api/poi/communities", "/api/poi/search",
                 "/api/poi/map", "/api/poi/bounds", "/api/poi/ask"):
        ref = spec["paths"][path]["post" if path.endswith("ask") else "get"][
            "responses"]["200"]["content"]["application/json"]["schema"].get("$ref", "")
        check(f"{path} 有具名响应模型", bool(ref), ref.split("/")[-1])

    print()
    if FAILED:
        print(f"✗ 冒烟失败 {len(FAILED)} 项：" + "、".join(FAILED))
        return 1
    print("✓ 冒烟全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
