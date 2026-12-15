"""PostgreSQL 原样导入后的租户序列与部署步骤 `python/deploy/postgresql-after-import.sql`。

03ec584 独立验收：原样导入首次经接口创建租户取到 167，与种子角色的租户编号冲突报 1_002_002_001；执行同样的推进后创建
173 成功。把 system_tenant_seq 摆回原样导入的状态（last_value 167、is_called f）：首次创建报 1_002_002_001，租户、
用户与角色都不留，序列前移到 167；执行部署脚本后序列推到已用的最大编号，下一次创建成功且编号紧随其后，种子里租户
167～172 的角色逐列不变；再执行一次两条序列都不变；序列已超前时不回退；末尾的核对单独执行时，序列落后报错。脚本经
asyncpg 的简单查询协议整体执行（同 psql -f 的多语句，前一段失败时不执行后面的）。MySQL 的租户表自增从 173 开始（根
SQL 的 AUTO_INCREMENT），跳过。服务启动不改序列由 HTTP E2E `e2e/python/test_tenant_sequence.py --raw-import` 核对。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg
import pytest

from app.framework.db import POSTGRESQL

from .conftest import Env
from .test_system_admin import error, suffix, super_admin
from .test_system_tenant import create_menu, tenant_body

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "postgresql-after-import.sql"
SEQUENCES = ("system_tenant_seq", "system_oauth2_access_token_seq")
SEED_ROLES = "SELECT * FROM system_role WHERE tenant_id BETWEEN 167 AND 172 ORDER BY id"


async def _run_script(env: Env, sql: str | None = None) -> None:
    async with env.db.engine.connect() as conn:
        raw = await conn.get_raw_connection()
        text = SCRIPT.read_text(encoding="utf-8") if sql is None else sql
        await raw.driver_connection.execute(text)  # type: ignore[union-attr]


async def _sequences(env: Env) -> list[tuple[Any, ...]]:
    return [tuple((await env.sql(f"SELECT last_value, is_called FROM {name}"))[0]) for name in SEQUENCES]


async def _used_tenant_max(env: Env) -> int:
    """system_tenant 与当前 schema 里整数 tenant_id 列的最大编号（同脚本的候选表）。"""
    tables = await env.sql(
        "SELECT CAST(c.relname AS text) FROM pg_catalog.pg_class c"
        " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
        " JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid"
        " WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') AND NOT c.relispartition"
        " AND a.attname = 'tenant_id' AND a.attnum > 0 AND NOT a.attisdropped"
        " AND a.atttypid IN ('bigint'::regtype, 'integer'::regtype, 'smallint'::regtype)"
    )
    used = int((await env.sql("SELECT COALESCE(MAX(id), 0) FROM system_tenant"))[0][0])
    for (table,) in tables:
        used = max(used, int((await env.sql(f'SELECT COALESCE(MAX(tenant_id), 0) FROM "{table}"'))[0][0]))
    return used


async def test_raw_import_tenant_sequence_and_after_import_script(env: Env) -> None:
    if env.db.kind != POSTGRESQL:
        pytest.skip("MySQL 的 system_tenant 自增从 173 开始，没有序列")
    assert SCRIPT.is_file()
    admin = await super_admin(env)
    tag = suffix()
    menu = await create_menu(env, f"it:{tag}:seq")
    package_id = await admin.created(
        "/system/tenant-package/create", {"name": "it 序列套餐 " + tag, "status": 0, "menuIds": [menu]}
    )
    seed_roles = [tuple(row) for row in await env.sql(SEED_ROLES)]
    assert len(seed_roles) == 6 and {row[2] for row in seed_roles} == {"tenant_admin"}

    # 原样导入的状态：下一次取号 167
    await env.sql("SELECT setval('system_tenant_seq', 167, false)")
    body = tenant_body("it-seq-" + tag, package_id)
    (last_role,) = (await env.sql("SELECT COALESCE(MAX(id), 0) FROM system_role"))[0]
    assert await admin.call("POST", "/system/tenant/create", body) == error(
        1_002_002_001, "已经存在名为【租户管理员】的角色"
    )
    assert await env.sql("SELECT id FROM system_tenant WHERE name = :n", n=body["name"]) == []
    assert await env.sql("SELECT id FROM system_users WHERE username = :u", u=body["username"]) == []
    assert await env.sql("SELECT id FROM system_role WHERE id > :id", id=last_role) == []
    assert (await _sequences(env))[0] == (167, True)  # 序列不随事务回滚

    used = await _used_tenant_max(env)
    assert used >= 172
    token_before = (await _sequences(env))[1]
    await _run_script(env)
    after = await _sequences(env)
    assert after[0] == (used, True)
    assert after[1] == token_before  # 两张令牌表都没有越过访问令牌序列：不变
    check = await env.sql(
        "SELECT s.last_value, s.is_called, (SELECT MAX(tenant_id) FROM system_role) FROM system_tenant_seq s"
    )
    assert check[0][0] >= check[0][2] and check[0][1] is True

    tenant_id = await admin.created("/system/tenant/create", body)
    assert tenant_id == used + 1
    assert [tuple(row) for row in await env.sql(SEED_ROLES)] == seed_roles
    roles = await env.sql("SELECT name FROM system_role WHERE tenant_id = :t AND code = 'tenant_admin'", t=tenant_id)
    assert [row[0] for row in roles] == ["租户管理员"]

    # 重复执行：两条序列都不变
    settled = await _sequences(env)
    await _run_script(env)
    assert await _sequences(env) == settled
    # 序列已超前（例如别的实例已取过号）：不回退
    ahead = tenant_id + 1000
    await env.sql(f"SELECT setval('system_tenant_seq', {ahead})")
    await _run_script(env)
    assert (await _sequences(env))[0] == (ahead, True)
    # 已取过号的令牌序列落后于表里的编号时推到最大编号（修订前按表名取刷新令牌序列写过的库）
    (token_max,) = (
        await env.sql(
            "SELECT GREATEST((SELECT COALESCE(MAX(id), 0) FROM system_oauth2_access_token),"
            " (SELECT COALESCE(MAX(id), 0) FROM system_oauth2_refresh_token))"
        )
    )[0]
    if token_max > 1:
        await env.sql("SELECT setval('system_oauth2_access_token_seq', 1)")
        await _run_script(env)
        assert (await _sequences(env))[1] == (token_max, True)
    # 末尾的核对单独执行：序列被推回到已用编号之下时报错、不改序列；整份脚本再执行一次恢复
    script = SCRIPT.read_text(encoding="utf-8")
    check = script[script.index("-- 核对") :]
    used = await _used_tenant_max(env)
    await env.sql("SELECT setval('system_tenant_seq', 10)")
    behind = f"system_tenant_seq 的下一个值 11 不大于已用的租户编号 {used}"
    with pytest.raises(asyncpg.exceptions.RaiseError, match=behind):
        await _run_script(env, check)
    assert (await _sequences(env))[0] == (10, True)
    await _run_script(env)
    assert (await _sequences(env))[0] == (used, True)
