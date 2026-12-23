"""操作日志经 PostCommitTasks 写入的真库集成：业务事务提交后请求被取消（客户端断开），已提交的数据保留，操作日志照常
写入且只写一次；停机排空时等在途的写入结束。经 ASGI 进程内调用路由，取消的是承载该请求的任务。MySQL 与 PostgreSQL
都运行（postgresql 标记）。"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import pytest

from app.framework.operatelog import OperateRecord, OperateRequest
from app.system.logger.operate_log import OperateLogService
from app.system.oauth2.token_service import OAuth2TokenService

from .conftest import Env
from .test_auth_flow import bearer
from .test_system_admin import suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


class Gate:
    """拦住真实的日志写入：记录开始、等放行后再调用原实现。"""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.original = OperateLogService.create_operate_logs

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gate = self

        async def gated(
            service: OperateLogService, tenant_id: int, request: OperateRequest, records: Sequence[OperateRecord]
        ) -> None:
            gate.started.set()
            await gate.release.wait()
            await gate.original(service, tenant_id, request, records)

        monkeypatch.setattr(OperateLogService, "create_operate_logs", gated)


async def role_logs(env: Env, tenant_id: int, code: str) -> list[tuple[object, ...]]:
    rows = await env.sql(
        "SELECT l.sub_type, l.biz_id FROM system_operate_log l JOIN system_role r ON r.id = l.biz_id "
        "WHERE l.tenant_id = :t AND l.type = 'SYSTEM 角色' AND r.code = :c ORDER BY l.id",
        t=tenant_id,
        c=code,
    )
    return [tuple(row) for row in rows]


async def test_log_written_once_after_request_cancelled(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    admin = await super_admin(env)
    gate = Gate()
    gate.install(monkeypatch)
    code = "it_cancel_" + suffix()
    body = {"name": "取消" + code, "code": code, "sort": 1, "status": 0}
    request = asyncio.create_task(
        env.client.post("/admin-api/system/role/create", json=body, headers=bearer(admin.token, admin.tenant_id))
    )
    await asyncio.wait_for(gate.started.wait(), 10)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request

    # 事务已提交：角色在库里；日志还在等放行，尚未写入
    rows = await env.sql("SELECT id FROM system_role WHERE tenant_id = :t AND code = :c", t=admin.tenant_id, c=code)
    assert len(rows) == 1
    role_id = int(rows[0][0])
    assert await role_logs(env, admin.tenant_id, code) == []
    assert env.app.state.post_commit.pending_count == 1

    gate.release.set()
    await env.app.state.post_commit.drain(10)
    assert await role_logs(env, admin.tenant_id, code) == [("创建角色", role_id)]
    assert env.app.state.post_commit.pending_count == 0


async def test_overlong_log_is_lost_without_affecting_business(env: Env) -> None:
    """超出列宽的日志由数据库拒绝，只丢这一条，业务照常成功（Java 不截断，异步写入失败）。"""
    admin = await super_admin(env)
    for length, expected in ((512, 1), (513, 0)):
        code = f"it_long_{length}_" + suffix()
        body = {"name": "超长" + code, "code": code, "sort": 1, "status": 0}
        headers = {**bearer(admin.token, admin.tenant_id), "User-Agent": "a" * length}
        response = await env.client.post("/admin-api/system/role/create", json=body, headers=headers)
        assert response.json()["code"] == 0
        rows = await env.sql("SELECT id FROM system_role WHERE tenant_id = :t AND code = :c", t=admin.tenant_id, c=code)
        assert len(rows) == 1
        assert len(await role_logs(env, admin.tenant_id, code)) == expected


async def test_shutdown_drains_inflight_log(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    admin = await super_admin(env)
    gate = Gate()
    gate.install(monkeypatch)
    code = "it_drain_" + suffix()
    body = {"name": "排空" + code, "code": code, "sort": 1, "status": 0}
    request = asyncio.create_task(
        env.client.post("/admin-api/system/role/create", json=body, headers=bearer(admin.token, admin.tenant_id))
    )
    await asyncio.wait_for(gate.started.wait(), 10)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    # 排空先等在途写入（这里稍后放行），结束后日志恰好一条
    asyncio.get_running_loop().call_later(0.2, gate.release.set)
    await env.app.state.post_commit.drain(10)
    logs = await role_logs(env, admin.tenant_id, code)
    assert [row[0] for row in logs] == ["创建角色"]


async def test_user_delete_log_written_when_cancelled_during_cache_cleanup(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """删除用户提交后先清令牌缓存再写操作日志，两步是同一个提交后任务：请求在清缓存时被取消，日志照样写入一次。"""
    admin = await super_admin(env)
    username = "itdel" + suffix()
    user_id = await env.create_user(admin.tenant_id, username, "Pw" + suffix())
    started, release = asyncio.Event(), asyncio.Event()
    original = OAuth2TokenService.uncache_after_commit

    async def gated(service: OAuth2TokenService, tokens: Sequence[str]) -> None:
        started.set()
        await release.wait()
        await original(service, tokens)

    monkeypatch.setattr(OAuth2TokenService, "uncache_after_commit", gated)
    request = asyncio.create_task(
        env.client.delete(f"/admin-api/system/user/delete?id={user_id}", headers=bearer(admin.token, admin.tenant_id))
    )
    await asyncio.wait_for(started.wait(), 10)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request

    query = (
        "SELECT sub_type, action FROM system_operate_log WHERE tenant_id = :t AND biz_id = :b "
        "AND type = 'SYSTEM 用户' ORDER BY id"
    )
    # deleted：MySQL bit(1) 读成字节，PostgreSQL 是 int2
    deleted = 1 if env.db.kind == "postgresql" else b"\x01"
    assert await env.sql("SELECT deleted FROM system_users WHERE id = :id", id=user_id) == [(deleted,)]
    assert await env.sql(query, t=admin.tenant_id, b=user_id) == []
    release.set()
    await env.app.state.post_commit.drain(10)
    assert [tuple(row) for row in await env.sql(query, t=admin.tenant_id, b=user_id)] == [
        ("删除用户", f"删除了用户【{username}】")
    ]
    assert env.app.state.post_commit.pending_count == 0
