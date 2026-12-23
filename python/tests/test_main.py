"""app.main 的装配（不连库：引擎与 Redis 客户端都是惰性连接）与 app.lifecycle 的停机顺序。"""

import asyncio
import re

import httpx

from app.config import load_config
from app.framework import redis as redis_support
from app.framework.db import Database
from app.lifecycle import Resources
from app.main import create_app

BASE = {"YUDAO_DATABASE_URL": "mysql://u:p@127.0.0.1:1/db", "YUDAO_REDIS_URL": "redis://127.0.0.1:1/0"}


async def test_create_app_disables_slash_redirect_and_drains_before_close() -> None:
    config = load_config(BASE)
    events: list[str] = []

    class TrackedResources(Resources):
        async def close(self) -> None:
            events.append("close")
            await super().close()

    resources = TrackedResources(
        Database.connect_mysql(config.database_url, config.time_zone, 1), redis_support.connect(config.redis_url)
    )
    app = create_app(config, resources)
    assert app.router.redirect_slashes is False
    assert app.state.route_group.router.redirect_slashes is False

    async def side_effect() -> None:
        await asyncio.sleep(0.05)
        events.append("post-commit")

    tokens = app.state.security_backend._tokens
    runner = asyncio.create_task(tokens.post_commit.run(side_effect()))
    await asyncio.sleep(0)
    runner.cancel()  # 请求被取消，提交后的任务照常执行
    await app.state.shutdown()
    assert events == ["post-commit", "close"]
    assert tokens.post_commit.pending_count == 0


async def test_openapi_documents_custom_bindings_and_access() -> None:
    config = load_config({**BASE, "YUDAO_OPENAPI_ENABLE": "true", "YUDAO_SSE_ENABLE": "true"})
    resources = Resources(
        Database.connect_mysql(config.database_url, config.time_zone, 1), redis_support.connect(config.redis_url)
    )
    try:
        app = create_app(config, resources)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/v3/api-docs")
        assert response.status_code == 200
        doc = response.json()
        paths = doc["paths"]
        login = paths["/admin-api/system/auth/login"]["post"]
        assert login["x-permit-all"] and not login.get("security")
        assert any(p["name"] == "tenant-id" and p["in"] == "header" and p["required"] for p in login["parameters"])
        assert login["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/AuthLoginReqVO")
        schemas = doc["components"]["schemas"]
        assert set(schemas["AuthLoginReqVO"]["required"]) == {"username", "password"}
        assert schemas["AuthLoginRespVO"]["properties"]["expiresTime"]["format"] == "int64"
        # 嵌套的 VO 同样带必填与长度规则，可空时间按毫秒时间戳描述，树形 VO 引用自身
        assert {"tableName", "className"} <= set(schemas["CodegenTableSaveReqVO"]["required"])
        assert schemas["UserSaveReqVO"]["properties"]["nickname"]["maxLength"] == 30
        assert '"date-time"' not in response.text
        assert "MenuVO" in schemas and "$defs" not in response.text
        for reference in re.findall(r'"#/components/schemas/(\w+)"', response.text):
            assert reference in schemas, reference
        refresh = paths["/admin-api/system/auth/refresh-token"]["post"]
        assert any(p["name"] == "refreshToken" and p["in"] == "query" and p["required"] for p in refresh["parameters"])
        page = paths["/admin-api/system/user/page"]["get"]
        assert page["security"] == [{"Authorization": []}]
        assert page["x-permissions"] == ["system:user:query"]
        assert any(p["name"] == "pageNo" and p["in"] == "query" and not p["required"] for p in page["parameters"])
        assert "multipart/form-data" in paths["/admin-api/infra/file/upload"]["post"]["requestBody"]["content"]
        assert paths["/infra/sse/connect"]["get"]["security"] == [{"Authorization": []}]
        for route in app.state.route_group.router.routes:
            if route.include_in_schema:
                assert all(method.lower() in paths[route.path_format] for method in route.methods)
        for operations in paths.values():
            for operation in operations.values():
                params = [(p["name"], p["in"]) for p in operation.get("parameters", [])]
                assert len(params) == len(set(params))
    finally:
        await resources.close()


async def test_openapi_explicitly_disabled() -> None:
    assert load_config(BASE).openapi_enable
    config = load_config({**BASE, "YUDAO_OPENAPI_ENABLE": "false"})
    resources = Resources(
        Database.connect_mysql(config.database_url, config.time_zone, 1), redis_support.connect(config.redis_url)
    )
    try:
        app = create_app(config, resources)
        assert app.openapi_url is None
        assert app.docs_url is None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/v3/api-docs")
        assert "openapi" not in response.json()
    finally:
        await resources.close()
