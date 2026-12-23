"""数据源配置的真库集成：密码密文不合法的行只能由直接写库产生，用完即物理删除。"""

from __future__ import annotations

import pytest

from .conftest import Env
from .test_system_admin import SYSTEM_ERROR, ok, suffix, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]


async def test_malformed_password_blocks_update_and_delete(env: Env) -> None:
    """Java 更新、删除前的 selectById 会解密密码：密文不合法时按系统异常，行不变；批量删除不读行，照常删除。"""
    admin = await super_admin(env)
    path = "/infra/data-source-config"
    name = "it_ds_" + suffix()
    row_id = await env.insert(
        "INSERT INTO infra_data_source_config (name, url, username, password) "
        "VALUES (:n, 'jdbc:x', 'u', 'not-a-cipher')",
        n=name,
    )
    active = "SELECT name, password FROM infra_data_source_config WHERE id = :id AND deleted = 0"
    try:
        body = {"id": row_id, "name": "改名", "url": "jdbc:x", "username": "u", "password": "p"}
        assert await admin.call("PUT", path + "/update", body) == SYSTEM_ERROR
        assert await admin.call("DELETE", path + "/delete", id=row_id) == SYSTEM_ERROR
        assert [tuple(row) for row in await env.sql(active, id=row_id)] == [(name, "not-a-cipher")]
        assert await admin.call("DELETE", path + "/delete-list", ids=row_id) == ok(True)
        assert await env.sql(active, id=row_id) == []
    finally:
        await env.sql("DELETE FROM infra_data_source_config WHERE id = :id", id=row_id)
