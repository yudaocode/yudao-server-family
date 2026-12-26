"""Infra 文件模块的真库集成：真实 MySQL 或 PostgreSQL 与 Redis，经 ASGI 进程内调用路由。不切换主配置（用例按配置
编号的测试上传与前端直传登记准备文件），HTTP 全流程（上传、主配置切换、并发持锁）由 e2e/python/test_infra_file.py 覆盖。

覆盖：DB 与 LOCAL 测试上传后免登录、免租户下载（GET 与 HEAD 的响应头一致、流式输出不写 Content-Length），
逻辑删除按 MyBatis-Plus 3.5.18（文件记录、文件配置按编号删除写 updater 与 update_time，DB 内容行按条件删除只改
deleted、updater 不变），批量删除同时清掉 DB 与 LOCAL 两种存储里的内容，下载接口的访问日志按 `/get/**` 记处理器
元数据（含不带路径的 `/get`）。
"""

from __future__ import annotations

import secrets
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from app.framework.db import MYSQL

from .conftest import Env
from .test_system_admin import Admin, ok, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

IMAGE = resources.files("app.infra.file").joinpath("assets/erweima.jpg").read_bytes()
NAMES = ("Content-Type", "Content-Disposition", "X-Content-Type-Options")
OLD = datetime(2000, 1, 1)


async def create_config(admin: Admin, storage: int, config: dict[str, Any]) -> int:
    return await admin.created(
        "/infra/file-config/create", {"name": "it 文件 " + secrets.token_hex(4), "storage": storage, "config": config}
    )


async def config_test_upload(admin: Admin, config_id: int) -> tuple[str, str]:
    """按配置编号测试上传，返回（下载路径, 存储路径）。"""
    body = await admin.call("GET", "/infra/file-config/test", id=config_id)
    assert body["code"] == 0, body
    url: str = body["data"]
    prefix = f"http://it.example/admin-api/infra/file/{config_id}/get/"
    assert url.startswith(prefix), url
    return url[len("http://it.example") :], url[len(prefix) :]


async def register(admin: Admin, config_id: int, path: str) -> int:
    return await admin.created(
        "/infra/file/create",
        # size 不是必填，但 infra_file.size 列 NOT NULL：不传时插入失败按系统异常（与 Java 相同），这里照前端直传的
        # 写法带上
        {
            "configId": config_id,
            "path": path,
            "name": path.rsplit("/", 1)[-1],
            "url": "http://it.example/" + path,
            "size": len(IMAGE),
        },
    )


async def deleted_rows(env: Env, table: str, condition: str, **params: Any) -> list[tuple[Any, ...]]:
    rows = await env.sql(
        f"SELECT deleted + 0, updater, CASE WHEN update_time > :old THEN 1 ELSE 0 END FROM {table} WHERE {condition}",
        old=OLD,
        **params,
    )
    return [tuple(row) for row in rows]


async def age_rows(env: Env, table: str, condition: str, **params: Any) -> None:
    """删除前把更新人、更新时间改成旧值，删除后据此确认这两列由逻辑删除写入。"""
    await env.sql(f"UPDATE {table} SET updater = 'it-old', update_time = :old WHERE {condition}", old=OLD, **params)


async def test_download_db_and_local(env: Env, tmp_path: Path) -> None:
    admin = await super_admin(env)
    db = await create_config(admin, 1, {"domain": "http://it.example"})
    local = await create_config(admin, 10, {"basePath": str(tmp_path), "domain": "http://it.example"})
    for config_id in (db, local):
        path, stored = await config_test_upload(admin, config_id)
        # 免登录、免租户；下载流式输出（不写 Content-Length，同 Java 直接写响应流）
        response = await env.client.get(path)
        assert (response.status_code, response.content) == (200, IMAGE)
        name = stored.rsplit("/", 1)[-1]
        assert [response.headers[header] for header in NAMES] == [
            "image/jpeg",
            f"inline;filename=\"{name}\";filename*=UTF-8''{name}",
            "nosniff",
        ]
        assert "content-length" not in response.headers
        head = await env.client.head(path)
        assert (head.status_code, head.content) == (200, b"")
        assert [head.headers[header] for header in NAMES] == [response.headers[header] for header in NAMES]
        # 下载路径按路径放行、不限方法：匿名 POST 不要求登录，没有 POST 处理器，返回 405（同 Java）
        post = await env.client.post(path)
        assert post.json() == {
            "code": 405,
            "data": None,
            "msg": "请求方法不正确:Request method 'POST' is not supported",
        }
    assert (tmp_path / "public").is_dir()
    missing = await env.client.get(f"/admin-api/infra/file/{local}/get/public/none-{secrets.token_hex(4)}.jpg")
    assert (missing.status_code, missing.content) == (404, b"")


async def test_delete_marks_rows_and_removes_content(env: Env, tmp_path: Path) -> None:
    admin = await super_admin(env)
    db = await create_config(admin, 1, {"domain": "http://it.example"})
    local = await create_config(admin, 10, {"basePath": str(tmp_path), "domain": "http://it.example"})
    db_path, db_stored = await config_test_upload(admin, db)
    local_path, local_stored = await config_test_upload(admin, local)
    db_file, local_file = await register(admin, db, db_stored), await register(admin, local, local_stored)
    await age_rows(env, "infra_file", "id IN (:a, :b)", a=db_file, b=local_file)
    await age_rows(env, "infra_file_content", "config_id = :c AND path = :p", c=db, p=db_stored)
    await age_rows(env, "infra_file_config", "id = :id", id=db)

    assert await admin.call("DELETE", "/infra/file/delete-list", ids=f"{db_file},{local_file}") == ok(True)
    # 文件记录按编号删除（deleteById、deleteByIds）同时写 updater 与 update_time；DB 内容行按条件删除
    # （delete(Wrapper)）只改 deleted（MyBatis-Plus 3.5.18 逻辑删除），updater 不变；update_time 在 MySQL 由列定义的
    # ON UPDATE CURRENT_TIMESTAMP 刷新，其它库的根 SQL 没有对应触发器、保持原值（Java 相同）
    for file_id in (db_file, local_file):
        assert await deleted_rows(env, "infra_file", "id = :id", id=file_id) == [(1, str(admin.user_id), 1)]
    refreshed = 1 if env.db.kind == MYSQL else 0
    assert await deleted_rows(env, "infra_file_content", "config_id = :c AND path = :p", c=db, p=db_stored) == [
        (1, "it-old", refreshed)
    ]
    assert not (tmp_path / local_stored).exists()
    for path in (db_path, local_path):
        assert (await env.client.get(path)).status_code == 404
    # 配置的逻辑删除同样写更新人
    assert await admin.call("DELETE", "/infra/file-config/delete", id=db) == ok(True)
    assert await deleted_rows(env, "infra_file_config", "id = :id", id=db) == [(1, str(admin.user_id), 1)]


async def test_download_access_log_uses_tail_route(env: Env, tmp_path: Path) -> None:
    admin = await super_admin(env)
    local = await create_config(admin, 10, {"basePath": str(tmp_path), "domain": "http://it.example"})
    path, _ = await config_test_upload(admin, local)
    agent = "it-file-" + secrets.token_hex(6)
    for request_path in (path, f"/admin-api/infra/file/{local}/get"):
        await env.client.get(request_path, headers={"User-Agent": agent})
    await env.app.state.api_log_dispatcher.drain()
    rows = await env.sql(
        "SELECT request_url, operate_module, operate_name, result_code, user_id FROM infra_api_access_log "
        "WHERE user_agent = :a ORDER BY request_url",
        a=agent,
    )
    # 访问日志异步写入（同 Java @Async），两条的写入顺序不固定，按地址排序比较
    assert [tuple(row) for row in rows] == [
        (f"/admin-api/infra/file/{local}/get", "管理后台 - 文件存储", "下载文件", 500, 0),
        (path, "管理后台 - 文件存储", "下载文件", 0, 0),
    ]
