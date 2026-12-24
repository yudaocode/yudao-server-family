"""角色的 data_scope_dept_ids：Java RoleDO 用 JacksonTypeHandler 映射，RoleMapper 的每个查询都在读出整行时解析它。内容
不合法时整个查询失败（系统异常），与接口用不用这一列、角色的数据范围是哪种都无关。这里用标准库 sqlite3 真实执行仓库层
的语句。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple, cast

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.framework.common.exception import ServiceException
from app.framework.db import POSTGRESQL
from app.framework.db.types import TIME_ZONE_ATTR
from app.framework.operatelog import OperateRequest
from app.framework.tenant import TenantScope
from app.framework.web.params import LongList
from app.system.auth.service import AdminAuthService
from app.system.permission.role.service import RoleService
from app.system.permission.schemas import RoleRespVO, RoleSaveReqVO, RoleSimpleRespVO
from app.system.permission.service import PermissionService
from tests.framework import test_db_threaded  # noqa: F401  登记 sqlite+yudao_threaded

SCOPE, OTHER = TenantScope.of(1), TenantScope.of(2)
USER, ROLE, OTHER_ROLE = 9, 5, 6
REQUEST = cast(OperateRequest, SimpleNamespace(user_id=USER))

AUDIT = "creator TEXT, create_time TEXT, updater TEXT, update_time TEXT, deleted INTEGER DEFAULT 0, tenant_id INTEGER"
SCHEMA = (
    "CREATE TABLE system_role (id INTEGER PRIMARY KEY, name TEXT, code TEXT, sort INTEGER, data_scope INTEGER,"
    f" data_scope_dept_ids TEXT, status INTEGER, type INTEGER, remark TEXT, {AUDIT})",
    f"CREATE TABLE system_user_role (id INTEGER PRIMARY KEY, user_id INTEGER, role_id INTEGER, {AUDIT})",
    f"CREATE TABLE system_role_menu (id INTEGER PRIMARY KEY, role_id INTEGER, menu_id INTEGER, {AUDIT})",
    "CREATE TABLE system_menu (id INTEGER PRIMARY KEY, permission TEXT, deleted INTEGER DEFAULT 0)",
    "INSERT INTO system_role (id, name, code, sort, data_scope, status, type, tenant_id) VALUES"
    f" ({ROLE}, '甲', 'a', 1, 1, 0, 2, 1), ({OTHER_ROLE}, '乙', 'b', 1, 1, 0, 2, 2)",
    f"INSERT INTO system_user_role (user_id, role_id, tenant_id) VALUES ({USER}, {ROLE}, 1), ({USER}, {OTHER_ROLE}, 2)",
    f"INSERT INTO system_role_menu (role_id, menu_id, tenant_id) VALUES ({ROLE}, 7, 1), ({OTHER_ROLE}, 7, 2)",
    "INSERT INTO system_menu (id, permission) VALUES (7, 'it:read')",
)


class Env(NamedTuple):
    engine: AsyncEngine
    db: Any
    permissions: PermissionService
    roles: RoleService

    async def store(self, value: str | None) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text("UPDATE system_role SET data_scope_dept_ids = :v WHERE id = :id"), {"v": value, "id": ROLE}
            )

    async def stored(self) -> tuple[Any, ...]:
        async with self.engine.connect() as conn:
            stmt = text("SELECT name, data_scope, data_scope_dept_ids, deleted FROM system_role WHERE id = :id")
            return tuple((await conn.execute(stmt, {"id": ROLE})).one())


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    engine = create_async_engine(f"sqlite+yudao_threaded:///{tmp_path / 'role.db'}")
    async with engine.begin() as conn:
        for statement in SCHEMA:
            await conn.execute(text(statement))
    # 列类型按方言名选取：借 PostgreSQL 的布尔与整数写法，MySQL 的 bit(1) 在 sqlite3 里读不了
    engine.dialect.name = POSTGRESQL
    setattr(engine.dialect, TIME_ZONE_ATTR, UTC)
    db = SimpleNamespace(session=async_sessionmaker(engine), now=lambda: datetime(2026, 1, 1, tzinfo=UTC))
    yield Env(engine, db, PermissionService(cast(Any, db), cast(Any, None)), RoleService(cast(Any, db), None))
    await engine.dispose()


async def _permission_info(env: Env, scope: TenantScope) -> Any:
    async def get_user(*_: Any) -> dict[str, Any]:
        return dict.fromkeys(("nickname", "avatar", "dept_id", "username", "email"), "") | {"id": USER, "dept_id": None}

    async def no_menus(*_: Any) -> list[Any]:
        return []

    service = object.__new__(AdminAuthService)
    service.__dict__.update(_users=SimpleNamespace(get_user=get_user), _permissions=env.permissions)
    env.permissions.get_menu_list = no_menus  # type: ignore[method-assign]
    return await service.get_permission_info(scope, USER)


async def _in_session(env: Env, call: Callable[..., Awaitable[Any]], *args: Any) -> Any:
    async with env.db.session() as session:
        return await call(session, *args)


READS: dict[str, Callable[[Env, TenantScope, int], Awaitable[Any]]] = {
    "权限信息": lambda env, scope, _: _permission_info(env, scope),
    "按权限校验": lambda env, scope, _: env.permissions.has_any_permissions(scope, USER, ["it:read"]),
    "按角色校验": lambda env, scope, _: env.permissions.has_any_roles(scope, USER, ["a", "b"]),
    "数据权限": lambda env, scope, _: env.permissions.get_dept_data_permission(scope, USER),
    "角色的菜单": lambda env, scope, role_id: env.permissions.get_role_menu_ids(scope, role_id),
    "用户的角色": lambda env, scope, _: _in_session(env, env.permissions.user_roles_in, scope, USER),
    "租户的角色": lambda env, scope, _: _in_session(env, env.permissions.all_roles_in, scope),
    "角色详情": lambda env, scope, role_id: env.roles.get_role(scope, role_id),
    "精简列表": lambda env, scope, _: env.roles.get_simple_role_list(scope),
    "校验角色有效": lambda env, scope, role_id: _in_session(env, env.roles.validate_role_list, scope, [role_id]),
}


@pytest.mark.parametrize("name", READS)
async def test_every_role_read_rejects_malformed_column(env: Env, name: str) -> None:
    read = READS[name]
    for value in (None, "", "[]", "[3,null]", "null", "[3] x"):
        await env.store(value)
        await read(env, SCOPE, ROLE)
    for value in ("[{}]", "{}", "not json"):
        await env.store(value)
        with pytest.raises((ValueError, TypeError)):
            await read(env, SCOPE, ROLE)
        # 只影响读到这一行的租户
        await read(env, OTHER, OTHER_ROLE)


async def test_no_role_read_no_failure(env: Env) -> None:
    """没有读到角色时不受影响：权限为空直接通过，用户没有角色时拒绝。"""
    await env.store("[{}]")
    assert await env.permissions.has_any_permissions(SCOPE, USER, []) is True
    assert await env.permissions.has_any_permissions(SCOPE, USER + 1, ["it:read"]) is False


async def test_writes_validate_the_stored_row_first(env: Env) -> None:
    """修改、删除、改数据范围先按主键查角色，新建先查重名：查到不合法的行时系统异常，不写库。"""
    await env.store("[{}]")
    before = await env.stored()
    duplicate = RoleSaveReqVO(name="甲", code="c", sort=1, status=0)
    writes: list[Awaitable[Any]] = [
        env.roles.update_role(SCOPE, REQUEST, RoleSaveReqVO(id=ROLE, name="丙", code="a", sort=1, status=0)),
        env.roles.update_role_data_scope(SCOPE, USER, ROLE, 2, [1]),
        env.roles.delete_role(SCOPE, REQUEST, ROLE),
        env.roles.delete_role_list(SCOPE, USER, LongList((ROLE,))),
        env.roles.create_admin_role(SCOPE, REQUEST, duplicate),
    ]
    for write in writes:
        with pytest.raises((ValueError, TypeError)):
            await write
    assert await env.stored() == before
    await env.store("[]")
    with pytest.raises(ServiceException, match="已经存在名为【甲】的角色"):
        await env.roles.create_admin_role(SCOPE, REQUEST, duplicate)


async def test_round_trip(env: Env) -> None:
    """写入为 HashSet 顺序的紧凑 JSON，null 成员保留；显式 null 不改该列；读出与响应都是列表。"""
    await env.roles.update_role_data_scope(SCOPE, USER, ROLE, 2, [17, None, 1, 17])
    assert (await env.stored())[1:3] == (2, "[null,17,1]")
    row = await env.roles.get_role(SCOPE, ROLE)
    assert row is not None and row["data_scope_dept_ids"] == [None, 17, 1]
    assert RoleRespVO.of(row).data_scope_dept_ids == [None, 17, 1]
    assert RoleSimpleRespVO.of(row).id == ROLE
    await env.roles.update_role_data_scope(SCOPE, USER, ROLE, 1, None)
    assert (await env.stored())[1:3] == (1, "[null,17,1]")
    await env.roles.update_role_data_scope(SCOPE, USER, ROLE, 1, [])
    assert (await env.stored())[2] == "[]"
