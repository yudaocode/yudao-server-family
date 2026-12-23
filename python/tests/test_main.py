"""app.main 的装配（不连库：引擎与 Redis 客户端都是惰性连接）与 app.lifecycle 的停机顺序。"""

import asyncio
import re

import httpx
import pytest

from app.config import load_config
from app.framework import redis as redis_support
from app.framework.db import Database
from app.lifecycle import Resources
from app.main import create_app
from tests.framework.test_web_routes import FakeBackend, auth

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
        # 分组与说明取 Java 的 @Tag、@Operation，下载这类结尾是 {path} 的路径也要有
        for path, operations in paths.items():
            if path.startswith(("/admin-api/", "/app-api/")):
                assert all(len(item["tags"]) == 1 and item["tags"][0] for item in operations.values()), path
        download = paths["/admin-api/infra/file/{configId}/get/{path}"]["get"]
        assert (download["tags"], download["summary"]) == (["管理后台 - 文件存储"], "下载文件")
        # 通用返回都写明 data 的结构；验证码不包 CommonResult，其余接口（文件、SSE）不写成 JSON
        others = set()
        for path, operations in paths.items():
            for operation in operations.values():
                content = operation["responses"]["200"].get("content")
                if content is None:
                    others.add(path)
                elif path.startswith("/admin-api/system/captcha/"):
                    assert content["application/json"]["schema"] == {"$ref": "#/components/schemas/ResponseModel"}
                else:
                    assert "data" in content["application/json"]["schema"]["properties"], path
        assert {path for path in others if not path.endswith("/export-excel")} == {
            "/admin-api/system/user/get-import-template",
            "/admin-api/infra/codegen/download",
            "/admin-api/infra/file/{configId}/get",
            "/admin-api/infra/file/{configId}/get/{path}",
            "/infra/sse/connect",
        }
        # 与实际输出同一个模型，字段顺序同 Java 的 ResponseModel、CaptchaVO
        assert list(schemas["ResponseModel"]["properties"]) == ["repCode", "repMsg", "repData", "success"]
        assert "#/components/schemas/CaptchaVO" in str(schemas["ResponseModel"]["properties"]["repData"])
        assert " ".join(schemas["CaptchaVO"]["properties"]) == (
            "captchaId projectCode captchaType captchaOriginalPath captchaFontType captchaFontSize secretKey "
            "originalImageBase64 point jigsawImageBase64 wordList pointList pointJson token result "
            "captchaVerification clientUid ts browserInfo"
        )
        roles = paths["/admin-api/system/role/simple-list"]["get"]["responses"]["200"]["content"]["application/json"]
        assert roles["schema"]["properties"]["data"]["anyOf"][0]["items"]["$ref"].endswith("/RoleRespVO")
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


@pytest.mark.parametrize(("value", "enabled"), [(None, True), ("true", True), ("false", False)])
async def test_websocket_switch(value: str | None, enabled: bool) -> None:
    """yudao.websocket.enable：关闭后没有 /infra/ws，SseController#getSseConfig 返回 websocketEnabled=false。"""
    config = load_config(BASE if value is None else {**BASE, "YUDAO_WEBSOCKET_ENABLE": value})
    resources = Resources(
        Database.connect_mysql(config.database_url, config.time_zone, 1), redis_support.connect(config.redis_url)
    )
    try:
        app = create_app(config, resources)
        app.state.security_backend = FakeBackend()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            body = (await client.get("/admin-api/infra/sse/get-config", headers=auth("admin-t1"))).json()
            handshake = await client.get("/infra/ws", headers=auth("admin-t1"))
        assert (body["code"], body["data"]["websocketEnabled"], body["data"]["sseEnabled"]) == (0, enabled, False)
        # 开启时不带 Upgrade 的请求由握手处理器拒绝；关闭时按没有这个地址返回
        if enabled:
            assert handshake.status_code == 400
        else:
            assert (handshake.status_code, handshake.json()["msg"]) == (200, "请求地址不存在:infra/ws")
    finally:
        await app.state.shutdown()
