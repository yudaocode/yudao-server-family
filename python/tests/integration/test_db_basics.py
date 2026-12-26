"""第一条纵切要实测的三处：MySQL bit(1) 与 PostgreSQL boolean 读成布尔（deleted 为 bit(1)、int2）、零值更新、datetime
列与显式时区。"""

from datetime import datetime

import pytest
from sqlalchemy import select, update

from app.framework.db import not_deleted
from app.framework.tenant import TenantScope
from app.system.models.tables import menu, tenant, users
from app.system.tenant import repository as tenant_repository

from .conftest import SHANGHAI, Env

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


async def test_bit_columns_read_as_bool_and_deleted_filter(env: Env) -> None:
    menu_id = await env.insert(
        "INSERT INTO system_menu (name, permission, type, sort, parent_id, path, icon, status, visible, keep_alive, "
        "always_show) VALUES ('it-bit', 'it:bit', 2, 0, 0, '', '#', 0, "
        f"{env.flag(False)}, {env.flag(True)}, {env.flag(False)})"
    )
    async with env.db.session() as session:
        row = (await session.execute(select(menu).where(menu.c.id == menu_id))).mappings().one()
    assert (row["visible"], row["keep_alive"], row["always_show"], row["deleted"]) == (False, True, False, False)
    await env.sql("UPDATE system_menu SET deleted = 1 WHERE id = :id", id=menu_id)
    async with env.db.session() as session:
        found = (await session.execute(select(menu.c.id).where(not_deleted(menu), menu.c.id == menu_id))).first()
    assert found is None


async def test_zero_value_update_is_written(env: Env) -> None:
    tenant_id = await env.create_tenant()
    user_id = await env.create_user(tenant_id, "itzero" + str(tenant_id), "pass1234", status=1)
    async with env.db.session() as session, session.begin():
        await session.execute(
            update(users).where(TenantScope.of(tenant_id).where(users), users.c.id == user_id).values(status=0)
        )
    assert await env.sql("SELECT status FROM system_users WHERE id = :id", id=user_id) == [(0,)]


async def test_datetime_round_trip_uses_configured_zone(env: Env) -> None:
    tenant_id = await env.create_tenant(expire=datetime(2030, 5, 6, 7, 8, 9))
    async with env.db.session() as session:
        row = await tenant_repository.select_by_id(session, tenant_id)
    assert row is not None
    assert row["expire_time"] == datetime(2030, 5, 6, 7, 8, 9, tzinfo=SHANGHAI)
    # 写入带时区的值时换算到配置的时区再去掉时区
    utc_value = datetime.fromisoformat("2031-01-01T00:00:00+00:00")
    async with env.db.session() as session, session.begin():
        await session.execute(update(tenant).where(tenant.c.id == tenant_id).values(expire_time=utc_value))
    # 不经应用的列类型，直接读驱动返回的值
    rows = await env.sql("SELECT expire_time FROM system_tenant WHERE id = :id", id=tenant_id)
    assert rows == [(datetime(2031, 1, 1, 8),)]
