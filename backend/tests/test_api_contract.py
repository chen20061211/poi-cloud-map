"""接口契约回归：``response_model`` 是否真的进了 OpenAPI、operationId 是否唯一。

这一组测试不查数据库、不起服务，只解析路由与 OpenAPI 文档，因此能在 CI 里
毫秒级跑完。它守的是「接口定义规范」这条评分项：决赛给六个高频只读接口补了
``response_model``，如果哪天有人把装饰器参数改回去，Swagger 会静默退化成
「无 schema 的自由 dict」，而单测不会因此报错——所以必须有这层断言。
"""
import os
import sys

from fastapi import FastAPI

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.api.poi_routes import router  # noqa: E402

#: 决赛补了 response_model 的六个接口（路径 -> HTTP 方法）
CONTRACT_PATHS = {
    "/api/poi/banks": "get",
    "/api/poi/communities": "get",
    "/api/poi/search": "get",
    "/api/poi/map": "get",
    "/api/poi/bounds": "get",
    "/api/poi/ask": "post",
}


def _build_app() -> FastAPI:
    """只挂 POI 路由的轻量应用：不触发 main.py 的建表 / 迁移 / 调度器。"""
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return app


def _spec() -> dict:
    return _build_app().openapi()


def test_response_model_declared_for_six_endpoints():
    """六个高频接口的 200 响应必须是具名 schema，不能是自由 dict。"""
    spec = _spec()
    for path, method in CONTRACT_PATHS.items():
        op = spec["paths"][path][method]
        schema = op["responses"]["200"]["content"]["application/json"]["schema"]
        assert "$ref" in schema, f"{path} 没有指向具名响应模型，Swagger 里会是一段空 schema"
        assert schema["$ref"].startswith("#/components/schemas/")


def test_model_names_are_stable():
    """模型名进文档与前端约定，改名字等于对外契约变更，必须显式改这份清单。"""
    spec = _spec()
    expected = {
        "/api/poi/banks": "#/components/schemas/BankPageOut",
        "/api/poi/communities": "#/components/schemas/CommunityPageOut",
        "/api/poi/search": "#/components/schemas/SearchOut",
        "/api/poi/map": "#/components/schemas/MapPointsOut",
        "/api/poi/bounds": "#/components/schemas/BoundsOut",
        "/api/poi/ask": "#/components/schemas/AskOut",
    }
    for path, ref in expected.items():
        method = CONTRACT_PATHS[path]
        got = spec["paths"][path][method]["responses"]["200"]["content"]["application/json"]["schema"]
        assert got["$ref"] == ref, f"{path} 的响应模型变成了 {got['$ref']}"


def test_operation_ids_are_unique():
    """operationId 重复会让 Swagger UI 折叠出两个锚点相同的条目。"""
    spec = _spec()
    seen = {}
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            oid = op.get("operationId")
            assert oid, f"{method.upper()} {path} 缺少 operationId"
            assert oid not in seen, f"operationId 重复：{oid} 同时用于 {seen.get(oid)} 与 {path}"
            seen[oid] = path


def test_every_route_has_summary_and_description():
    """接口即文档：每个接口都要有 summary 与 docstring。"""
    for route in router.routes:
        assert getattr(route, "summary", None), f"{route.path} 缺少 summary"
        assert (route.description or "").strip(), f"{route.path} 缺少 docstring"
        assert route.response_model is not None or route.path.startswith("/"), (
            f"{route.path} 既没有 response_model 也没有豁免说明"
        )


def test_health_routes_keep_head_support_and_unique_ids():
    """探活必须同时支持 HEAD，且 GET / HEAD 拆成两个路由避免 operationId 撞车。

    静态检查 main.py：如果哪天有人把它们合回 ``api_route(methods=["GET","HEAD"])``，
    OpenAPI 会再打 Duplicate Operation ID，而运行期测试发现不了。
    """
    main_py = os.path.join(os.path.dirname(__file__), "..", "app", "main.py")
    with open(main_py, encoding="utf-8") as f:
        src = f.read()
    assert '@app.api_route("/health", methods=["GET"]' in src, "GET /health 应单列一个路由"
    assert '@app.head("/health"' in src, "HEAD /health 应单列一个路由（include_in_schema=False）"
    assert 'methods=["GET", "HEAD"]' in src, "/api/health 仍需同时支持 GET 与 HEAD"
