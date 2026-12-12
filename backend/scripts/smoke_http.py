#!/usr/bin/env python3
"""HTTP 冒烟：用临时 SQLite 起「真实应用」跑一遍对外契约。

为什么与 pytest 单测分开：单测刻意不 import ``app.main``（会建表、跑迁移、
起调度器），所以路由装配、中间件、异常处理器、OpenAPI 这几层在单测里是盲区。
本脚本把 app.main 真的装配起来，用 TestClient 走 HTTP，覆盖 30 项契约断言：

1. 探活：GET/HEAD /api/health、GET /health、schema_ok 字段
2. 列表：条数、字段未丢失、价格过滤、上下限倒置 400
3. 搜索与一句话查：命中、distance、405、chips 回显、source=rules、乱码兜底、
   只给 lng 400
4. 地图/框选/ETag：两类点位、ETag、弱校验命中 304、框选条数、边界非法 400
5. 统计与溯源：六个接口 200；hot-regions 反映刚发生的 ask 区县
6. 鉴权：匿名放行态可读队列；关闭匿名后读队列与触发抓取都 503
7. OpenAPI：响应模型是具名 $ref

用法（CI 与本地同一份）：
    cd backend && python scripts/smoke_http.py
退出码 0 = 全绿；任何一条不过即非 0。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# 必须在 import app.main 之前定好环境：临时 SQLite + 关闭调度器与定时抓取。
_TMP = tempfile.mkdtemp(prefix="poi_smoke_")
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP}/smoke.db"
os.environ["SCHEDULE_CRAWL_ENABLED"] = "false"
os.environ["AMAP_KEY"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ.setdefault("ALLOW_ANONYMOUS_ADMIN", "true")
os.environ["CORS_ORIGINS"] = "*"

FAILED: list[str] = []
PASSED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED
    if cond:
        PASSED += 1
    else:
        FAILED.append(f"{name}{(' :: ' + detail) if detail else ''}")


def main() -> int:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.core.database import SessionLocal
    from app.models.poi import Bank, Community

    # 播种：两条银行 + 两个小区（含价），够覆盖列表/地图/统计/周边
    db = SessionLocal()
    try:
        db.add_all([
            Bank(poi_id="SMOKE_B1", name="招商银行(科兴支行)", address="科兴路1号",
                 city="深圳市", district="南山区", lng=113.95, lat=22.54,
                 bank_type="招商银行", service_type="营业厅", phone="0755-00000001",
                 business_hours="周一至周五 09:00-17:00", tags=["测试"], source="amap",
                 is_active=True),
            Bank(poi_id="SMOKE_B2", name="中国银行(科技园支行)", address="科技园南路2号",
                 city="深圳市", district="南山区", lng=113.951, lat=22.541,
                 bank_type="中国银行", service_type="支行", phone="",
                 business_hours="", tags=[], source="amap", is_active=True),
            Community(poi_id="SMOKE_C1", name="科苑小区", address="科苑路3号",
                      city="深圳市", district="南山区", lng=113.949, lat=22.539,
                      avg_price=80000.0, built_year=2005, property_fee=3.5,
                      facilities=[], source="amap", is_active=True),
            Community(poi_id="SMOKE_C2", name="科技园公寓", address="科苑路4号",
                      city="深圳市", district="福田区", lng=114.06, lat=22.55,
                      avg_price=120000.0, built_year=2015, property_fee=6.0,
                      facilities=[], source="amap", is_active=True),
        ])
        db.commit()
    finally:
        db.close()

    c = TestClient(app)

    # ---------- 1. 探活 ----------
    r = c.get("/api/health")
    check("health GET 200", r.status_code == 200, str(r.status_code))
    body = r.json()
    check("health status=ok", body.get("status") == "ok", str(body.get("status")))
    check("health 有 schema_ok 字段", "schema_ok" in body)
    check("health 有 db 字段", body.get("db") in ("ok", "error"))
    check("health HEAD 200", c.head("/api/health").status_code == 200)
    check("/health GET 200", c.get("/health").status_code == 200)

    # ---------- 2. 列表 ----------
    r = c.get("/api/poi/banks", params={"city": "深圳市", "page_size": 10})
    check("banks 200", r.status_code == 200)
    banks = r.json()
    check("banks total>=2", banks.get("total", 0) >= 2, str(banks.get("total")))
    first = (banks.get("items") or [{}])[0]
    for field in ("id", "name", "lng", "lat", "district", "source", "revision"):
        check(f"banks 字段未丢 {field}", field in first)

    r = c.get("/api/poi/communities", params={"price_min": 100000, "page_size": 10})
    items = r.json().get("items", [])
    check("communities 价格过滤生效", all((i.get("avg_price") or 0) >= 100000 for i in items))

    r = c.get("/api/poi/communities", params={"year_min": 2015, "year_max": 2000})
    check("communities 上下限倒置 400", r.status_code == 400, str(r.status_code))

    # ---------- 3. 搜索与一句话查 ----------
    r = c.get("/api/poi/search", params={"keyword": "招商", "limit": 5})
    check("search 200", r.status_code == 200)
    check("search 有命中", r.json().get("total", 0) >= 1)
    r = c.get("/api/poi/search", params={"keyword": "招商", "lng": 113.95, "lat": 22.54})
    hits = r.json().get("items", [])
    check("search 带距离", bool(hits) and hits[0].get("distance") is not None)
    check("search 只给 lng 400",
          c.get("/api/poi/search", params={"keyword": "招商", "lng": 113.95}).status_code == 400)
    check("search 方法不对 405", c.post("/api/poi/search", params={"keyword": "x"}).status_code == 405)

    r = c.post("/api/poi/ask", json={"q": "南山区均价 8 万以下的小区"})
    check("ask 200", r.status_code == 200)
    ask = r.json()
    check("ask 回显 interpreted", isinstance(ask.get("interpreted"), dict),
          str(ask.get("interpreted"))[:60])
    check("ask 有 source 标记", ask.get("source") in ("rules", "llm", "fallback"),
          str(ask.get("source")))
    check("ask 带 latency_ms", isinstance(ask.get("latency_ms"), (int, float)),
          str(ask.get("latency_ms")))

    r = c.post("/api/poi/ask", json={"q": "###乱码###"})
    check("ask 乱码兜底不 5xx", r.status_code in (200, 400, 422), str(r.status_code))

    # ---------- 4. 地图 / 框选 / ETag ----------
    r = c.get("/api/poi/map", params={"city": "深圳市", "layers": "bank,community"})
    check("map 200", r.status_code == 200)
    mp = r.json()
    check("map 两类点位都在", len(mp.get("banks", [])) >= 1 and len(mp.get("communities", [])) >= 1)
    etag = r.headers.get("etag")
    check("map 返回 ETag", bool(etag))
    if etag:
        r2 = c.get("/api/poi/map", params={"city": "深圳市", "layers": "bank,community"},
                   headers={"If-None-Match": etag})
        check("map 弱校验命中 304", r2.status_code == 304, str(r2.status_code))

    r = c.get("/api/poi/bounds", params={"min_lng": 113.9, "min_lat": 22.5,
                                         "max_lng": 114.1, "max_lat": 22.6})
    check("bounds 200", r.status_code == 200)
    check("bounds 有条数", r.json().get("count", 0) >= 1)
    check("bounds 边界非法 400",
          c.get("/api/poi/bounds", params={"min_lng": 114.1, "min_lat": 22.5,
                                           "max_lng": 113.9, "max_lat": 22.6}).status_code == 400)

    # ---------- 5. 统计与溯源 ----------
    for path, params in (
        ("/api/poi/stats/bank-density", {"city": "深圳市"}),
        ("/api/poi/stats/price-distribution", {"city": "深圳市"}),
        ("/api/poi/stats/hot-regions", None),
        ("/api/poi/stats/price-coverage", None),
        ("/api/poi/stats/blank-micro-areas", {"city": "深圳市"}),
        ("/api/poi/stats/district-supply-demand", {"city": "深圳市"}),
    ):
        rr = c.get(path, params=params) if params else c.get(path)
        check(f"{path} 200", rr.status_code == 200, str(rr.status_code))

    hot = c.get("/api/poi/stats/hot-regions").json().get("items", [])
    districts = {h.get("district") for h in hot}
    check("hot-regions 反映刚才 ask 的区县", "南山区" in districts, str(sorted(districts))[:120])

    # ---------- 6. 鉴权三态 ----------
    from app.core.config import settings

    old_allow = settings.ALLOW_ANONYMOUS_ADMIN
    old_token = settings.ADMIN_TOKEN
    try:
        settings.ADMIN_TOKEN = ""
        settings.ALLOW_ANONYMOUS_ADMIN = True
        check("demo 态可读队列", c.get("/api/poi/corrections").status_code == 200)

        settings.ALLOW_ANONYMOUS_ADMIN = False
        check("关闭匿名后读队列 503", c.get("/api/poi/corrections").status_code == 503)
        check("关闭匿名后触发抓取 503",
              c.post("/api/poi/crawl", params={"category": "bank"}).status_code == 503)
    finally:
        settings.ALLOW_ANONYMOUS_ADMIN = old_allow
        settings.ADMIN_TOKEN = old_token

    # ---------- 7. OpenAPI 契约 ----------
    # 注意：应用把文档挂在 /api/ 下（nginx 只反代 /api/），故 openapi 地址是
    # /api/openapi.json 而不是默认的 /openapi.json。
    spec = c.get("/api/openapi.json").json()
    comps = spec.get("components", {}).get("schemas", {})
    check("OpenAPI 可读", bool(spec.get("paths")))
    for path in ("/api/poi/banks", "/api/poi/communities", "/api/poi/search",
                 "/api/poi/map", "/api/poi/bounds"):
        op = spec["paths"].get(path, {}).get("get", {})
        sch = (op.get("responses", {}).get("200", {}).get("content", {})
               .get("application/json", {}).get("schema", {}))
        check(f"OpenAPI {path} 响应为具名 $ref", "$ref" in sch, str(sch)[:60])
    check("OpenAPI components 非空", len(comps) >= 10, str(len(comps)))

    # ---------- 汇总 ----------
    total = PASSED + len(FAILED)
    print(f"HTTP smoke: {PASSED}/{total} 项通过")
    if FAILED:
        print("失败项:")
        for f in FAILED:
            print("  -", f)
        return 1
    print("HTTP smoke: 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())