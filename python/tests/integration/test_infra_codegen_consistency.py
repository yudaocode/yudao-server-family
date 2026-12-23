"""代码生成表定义与字段的一致性在真库上（MySQL 与 PostgreSQL）：同步在写事务里重新锁定并核对父表定义，删除、批量
删除、修改按同一顺序先锁父表定义行。用普通的同步、删除操作，在读取表结构之后或持锁期间暂停，核对已删除的表不留下
活动字段、并发同步不产生重复字段、读取期间改了表名时按新定义重读（读取失败时同样先复核）、同一编号的外部数据源被
原地修改或删除时按最新配置重读、同步后旧编辑页保存（同 Java）。另含导入表名契约（字面比较、逗号拆分、空串、Java
equalsIgnoreCase 的逐字符大小写）、PostgreSQL 主键 INCLUDE 附带列不算主键，以及更新接口 columns 的 null 成员与
顶层重复字段的响应顺序。"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest

from app.framework.common.exception import ServiceException
from app.framework.db import MYSQL, POSTGRESQL
from app.framework.web.params import LongList
from app.infra.codegen import repository
from app.infra.codegen.meta import DbTableInfo, MetaReader
from app.infra.codegen.service import DataSourceNotFoundError
from app.infra.datasource.schemas import DataSourceConfigSaveReqVO
from app.infra.datasource.service import master_config
from app.infra.enums import (
    CODEGEN_IMPORT_TABLE_NULL,
    CODEGEN_SUB_COLUMN_NOT_EXISTS,
    CODEGEN_TABLE_EXISTS,
    CODEGEN_TABLE_NOT_EXISTS,
)

from .conftest import Env
from .test_infra_codegen_generated import _codegen
from .test_system_admin import granted_user, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

WAIT = 15

# 当前库的普通表名
_TABLE_NAMES = {
    MYSQL: "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
    "AND TABLE_TYPE = 'BASE TABLE'",
    POSTGRESQL: "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = current_schema()",
}


class Gate:
    """在某个点暂停：到达时置 reached，等 release 后继续。"""

    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.release = asyncio.Event()

    async def pause(self) -> None:
        self.reached.set()
        await asyncio.wait_for(self.release.wait(), WAIT)


def pause_after_read(monkeypatch: pytest.MonkeyPatch, table_name: str, gates: list[Gate]) -> None:
    """读完指定表的表结构后（写事务开始前）依次在 gates 上暂停，用完后不再暂停。"""
    original = MetaReader.get_table

    async def get_table(self: MetaReader, name: str | None) -> DbTableInfo | None:
        info = await original(self, name)
        if name == table_name and gates:
            await gates.pop(0).pause()
        return info

    monkeypatch.setattr(MetaReader, "get_table", get_table)


def pause_after_first_lock(monkeypatch: pytest.MonkeyPatch, gate: Gate) -> None:
    """第一次锁住父表定义行之后（仍在该写事务里、持有行锁）暂停。"""
    original = repository.lock_table
    calls = 0

    async def lock_table(session: Any, table_id: int | None) -> Any:
        nonlocal calls
        row = await original(session, table_id)
        calls += 1
        if calls == 1:
            await gate.pause()
        return row

    monkeypatch.setattr(repository, "lock_table", lock_table)


async def create_table(env: Env, name: str, columns: list[tuple[str, str, str, bool]], key: str = "id") -> None:
    """columns 为（列名、MySQL 类型、PostgreSQL 类型、可空），带表与列注释；key 为主键子句的内容。"""
    if env.db.kind == POSTGRESQL:
        defs = ", ".join(f"{col} {pg} {'NULL' if nullable else 'NOT NULL'}" for col, _, pg, nullable in columns)
        await env.sql(f"CREATE TABLE {name} ({defs}, CONSTRAINT pk_{name} PRIMARY KEY {key})")
        await env.sql(f"COMMENT ON TABLE {name} IS '一致性'")
        for col, *_ in columns:
            await env.sql(f"COMMENT ON COLUMN {name}.{col} IS '字段{col}'")
        return
    defs = ", ".join(
        f"{col} {my} {'NULL' if nullable else 'NOT NULL'} COMMENT '字段{col}'" for col, my, _, nullable in columns
    )
    await env.sql(f"CREATE TABLE {name} ({defs}, PRIMARY KEY {key}) COMMENT = '一致性'")


BASE_COLUMNS = [("id", "bigint", "int8", False), ("name", "varchar(64)", "varchar(64)", False)]


@pytest.fixture
async def tables(env: Env) -> AsyncIterator[Callable[..., Awaitable[str]]]:
    """建业务表（名字带随机后缀），结束后删除。"""
    created: list[str] = []

    async def make(columns: list[tuple[str, str, str, bool]] = BASE_COLUMNS, key: str = "(id)", name: str = "") -> str:
        table = name or "cg_it_" + secrets.token_hex(4)
        await create_table(env, table, columns, key)
        created.append(table)
        return table

    try:
        yield make
    finally:
        for table in created:
            await env.sql(f"DROP TABLE IF EXISTS {table}")


async def active_columns(env: Env, table_id: int) -> list[str]:
    rows = await env.sql(
        "SELECT column_name FROM infra_codegen_column WHERE table_id = :t AND deleted = 0 ORDER BY id", t=table_id
    )
    return [row[0] for row in rows]


async def table_deleted(env: Env, table_id: int) -> bool:
    [[deleted]] = await env.sql("SELECT deleted FROM infra_codegen_table WHERE id = :t", t=table_id)
    return bool(deleted)


def error_code(error: pytest.ExceptionInfo[ServiceException]) -> int:
    return error.value.code


async def test_delete_during_sync_read_leaves_no_active_columns(
    env: Env, tables: Callable[..., Awaitable[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """同步读完表结构、尚未写入时表定义被删除：同步在写事务里锁住父表定义行时发现已删除，报不存在、不写字段。"""
    codegen = _codegen(env)
    table = await tables()
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [table])
    gate = Gate()
    pause_after_read(monkeypatch, table, [gate])
    sync = asyncio.create_task(codegen.sync_codegen_from_db(1, table_id))
    await asyncio.wait_for(gate.reached.wait(), WAIT)
    await codegen.delete_codegen(1, table_id)  # 同步不在事务里，删除不等待
    assert await active_columns(env, table_id) == []
    gate.release.set()
    with pytest.raises(ServiceException) as caught:
        await sync
    assert error_code(caught) == CODEGEN_TABLE_NOT_EXISTS.code
    assert await table_deleted(env, table_id)
    assert await active_columns(env, table_id) == []


@pytest.mark.parametrize("batch", [False, True], ids=["delete", "delete-list"])
async def test_delete_waits_for_sync_lock(
    env: Env, tables: Callable[..., Awaitable[str]], monkeypatch: pytest.MonkeyPatch, batch: bool
) -> None:
    """同步持有父表定义行锁时，删除（单个与批量）先锁同一行而等待；同步提交后再删，连同步新建的字段一起删掉。"""
    codegen = _codegen(env)
    table, other = await tables(), await tables()
    [table_id, other_id] = await codegen.create_codegen_list(1, "it", 0, [table, other])
    gate = Gate()
    pause_after_first_lock(monkeypatch, gate)
    sync = asyncio.create_task(codegen.sync_codegen_from_db(1, table_id))
    await asyncio.wait_for(gate.reached.wait(), WAIT)
    if batch:
        delete = asyncio.create_task(codegen.delete_codegen_list(1, LongList((other_id, table_id))))
    else:
        delete = asyncio.create_task(codegen.delete_codegen(1, table_id))
    await asyncio.sleep(0.5)
    assert not delete.done(), "删除应等待同步持有的父表定义行锁"
    gate.release.set()
    await asyncio.wait_for(sync, WAIT)
    await asyncio.wait_for(delete, WAIT)
    assert await table_deleted(env, table_id)
    assert await active_columns(env, table_id) == []
    if batch:
        assert await table_deleted(env, other_id) and await active_columns(env, other_id) == []
    else:
        assert await active_columns(env, other_id) == ["id", "name"]


async def test_concurrent_syncs_do_not_duplicate_columns(
    env: Env, tables: Callable[..., Awaitable[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个同步都读完表结构后同时进入写事务：在父表定义行锁上串行，后一个按前一个提交后的字段比较，不留重复字段。"""
    codegen = _codegen(env)
    table = await tables()
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [table])
    if env.db.kind == POSTGRESQL:
        await env.sql(f"ALTER TABLE {table} ADD COLUMN remark varchar(32) NULL")
        await env.sql(f"COMMENT ON COLUMN {table}.remark IS '备注'")
    else:
        await env.sql(f"ALTER TABLE {table} ADD COLUMN remark varchar(32) NULL COMMENT '备注'")
    gates = [Gate(), Gate()]
    pause_after_read(monkeypatch, table, list(gates))
    first = asyncio.create_task(codegen.sync_codegen_from_db(1, table_id))
    second = asyncio.create_task(codegen.sync_codegen_from_db(1, table_id))
    await asyncio.wait_for(asyncio.gather(*(gate.reached.wait() for gate in gates)), WAIT)
    for gate in gates:
        gate.release.set()
    await asyncio.wait_for(asyncio.gather(first, second), WAIT)
    assert sorted(await active_columns(env, table_id)) == ["id", "name", "remark"]


async def test_sync_rereads_when_definition_renamed(
    env: Env, tables: Callable[..., Awaitable[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """读取期间表定义改了表名：锁住后发现与读取时不同，本次不写入，按新表名重读后同步。"""
    codegen = _codegen(env)
    table = await tables()
    renamed = await tables([*BASE_COLUMNS, ("title", "varchar(64)", "varchar(64)", True)])
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [table])
    gate = Gate()
    pause_after_read(monkeypatch, table, [gate])
    sync = asyncio.create_task(codegen.sync_codegen_from_db(1, table_id))
    await asyncio.wait_for(gate.reached.wait(), WAIT)
    await env.sql("UPDATE infra_codegen_table SET table_name = :n WHERE id = :t", n=renamed, t=table_id)
    gate.release.set()
    await asyncio.wait_for(sync, WAIT)
    assert sorted(await active_columns(env, table_id)) == ["id", "name", "title"]


def pause_before_read(monkeypatch: pytest.MonkeyPatch, table_name: str, gate: Gate) -> None:
    """读取指定表的表结构之前暂停一次。"""
    original = MetaReader.get_table
    paused = False

    async def get_table(self: MetaReader, name: str | None) -> DbTableInfo | None:
        nonlocal paused
        if name == table_name and not paused:
            paused = True
            await gate.pause()
        return await original(self, name)

    monkeypatch.setattr(MetaReader, "get_table", get_table)


@pytest.mark.parametrize("change", ["rename", "delete", "none"])
async def test_sync_rechecks_definition_when_old_read_fails(
    env: Env, tables: Callable[..., Awaitable[str]], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """按旧表名读取失败（旧表已删）时先锁住复核表定义：读取期间已改名则按新表名重读并同步，已删除报表定义不存在，
    未变才报导入的表不存在。"""
    codegen = _codegen(env)
    old = await tables()
    renamed = await tables([*BASE_COLUMNS, ("title", "varchar(64)", "varchar(64)", True)])
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [old])
    await env.sql(f"DROP TABLE {old}")
    gate = Gate()
    pause_before_read(monkeypatch, old, gate)
    sync = asyncio.create_task(codegen.sync_codegen_from_db(1, table_id))
    await asyncio.wait_for(gate.reached.wait(), WAIT)
    if change == "rename":
        await env.sql("UPDATE infra_codegen_table SET table_name = :n WHERE id = :t", n=renamed, t=table_id)
    elif change == "delete":
        await codegen.delete_codegen(1, table_id)
    gate.release.set()
    if change == "rename":
        await asyncio.wait_for(sync, WAIT)
        assert sorted(await active_columns(env, table_id)) == ["id", "name", "title"]
        return
    with pytest.raises(ServiceException) as caught:
        await asyncio.wait_for(sync, WAIT)
    want = CODEGEN_TABLE_NOT_EXISTS if change == "delete" else CODEGEN_IMPORT_TABLE_NULL
    assert error_code(caught) == want.code
    assert await active_columns(env, table_id) == ([] if change == "delete" else ["id", "name"])


@pytest.mark.parametrize("change", ["update", "delete"])
async def test_sync_rereads_when_same_id_data_source_changed(
    env: Env, tables: Callable[..., Awaitable[str]], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """外部数据源（指向本轮测试库）读完表结构后，同一编号的配置被原地修改连接内容或被删除：锁住复核时发现连接内容与
    读取时不同，本次不写入，按最新配置重读。修改后重读到读取期间新增的列；删除后按数据源配置不存在报错、字段不变。
    修订前只比表名与数据源编号，两种情况都按旧读取结果写入（不含新增列）。"""
    codegen = _codegen(env)
    raw = os.environ["YUDAO_TEST_DATABASE_URL"]
    master = master_config(raw)
    assert master is not None
    password = unquote(urlsplit(raw).password or "")
    config_id = await codegen._data_sources.create_data_source_config(
        1,
        DataSourceConfigSaveReqVO(
            id=None, name="cg-it-" + secrets.token_hex(4), url=master.url, username=master.username, password=password
        ),
    )
    table = await tables()
    [table_id] = await codegen.create_codegen_list(1, "it", config_id, [table])
    gate = Gate()
    pause_after_read(monkeypatch, table, [gate])
    sync = asyncio.create_task(codegen.sync_codegen_from_db(1, table_id))
    await asyncio.wait_for(gate.reached.wait(), WAIT)
    if env.db.kind == POSTGRESQL:
        await env.sql(f"ALTER TABLE {table} ADD COLUMN remark varchar(32) NULL")
        await env.sql(f"COMMENT ON COLUMN {table}.remark IS '备注'")
    else:
        await env.sql(f"ALTER TABLE {table} ADD COLUMN remark varchar(32) NULL COMMENT '备注'")
    if change == "update":
        # 同一库换一种地址写法（多一个不影响连接的参数），编号不变
        url = master.url + ("&" if "?" in master.url else "?") + "cgIt=1"
        await env.sql("UPDATE infra_data_source_config SET url = :u WHERE id = :i", u=url, i=config_id)
    else:
        await codegen._data_sources.delete_data_source_config(1, config_id)
    gate.release.set()
    try:
        if change == "update":
            await asyncio.wait_for(sync, WAIT)
            assert sorted(await active_columns(env, table_id)) == ["id", "name", "remark"]
            return
        with pytest.raises(DataSourceNotFoundError):
            await asyncio.wait_for(sync, WAIT)
        assert await active_columns(env, table_id) == ["id", "name"]
    finally:
        await env.sql("DELETE FROM infra_data_source_config WHERE id = :i", i=config_id)


async def test_import_table_name_unicode_case_like_java(env: Env, tables: Callable[..., Awaitable[str]]) -> None:
    """导入表名按 String#equalsIgnoreCase 逐字符比较：表 …_ı 可用 …_I 导入、表 …_i 可用 …_İ 导入、表 …_ß 可用 …_ẞ
    导入（修订前按 str.lower 三处都判不等）；ß 与 SS 不等。"""
    codegen = _codegen(env)
    bases = ["cg_it_" + secrets.token_hex(4) for _ in range(3)]
    dotless, plain, sharp = (
        await tables(name=bases[0] + "_ı"),
        await tables(name=bases[1] + "_i"),
        await tables(name=bases[2] + "_ß"),
    )
    with pytest.raises(ServiceException) as caught:
        await codegen.create_codegen_list(1, "it", 0, [bases[2].upper() + "_SS"])
    assert error_code(caught) == CODEGEN_IMPORT_TABLE_NULL.code
    names = [bases[0].upper() + "_I", bases[1] + "_İ", bases[2] + "_ẞ"]
    ids = await codegen.create_codegen_list(1, "it", 0, names)
    stored = []
    for table_id in ids:
        [[name]] = await env.sql("SELECT table_name FROM infra_codegen_table WHERE id = :t", t=table_id)
        stored.append(name)
    assert stored == [dotless, plain, sharp]


async def test_stale_editor_save_after_sync_like_java(env: Env, tables: Callable[..., Awaitable[str]]) -> None:
    """同步把字段删除重建（编号全换）后，用同步前打开的编辑页保存：与 Java updateCodegen 相同——子表关联字段只在请求的
    columns 里找（旧编号在请求里，校验通过），表与字段按 updateById 带 deleted = 0 更新，旧编号的字段已删除、更新 0 行
    不报错，返回成功且 sub_join_column_id 保留旧编号；之后生成主表时按子表关联字段不存在报错。重新打开编辑页（取新
    编号）保存后可以生成。"""
    codegen = _codegen(env)
    master, sub = await tables(), await tables([*BASE_COLUMNS, ("master_id", "bigint", "int8", False)])
    [master_id, sub_id] = await codegen.create_codegen_list(1, "it", 0, [master, sub])
    await env.sql("UPDATE infra_codegen_table SET template_type = 10 WHERE id = :t", t=master_id)
    admin = await super_admin(env)

    async def editor() -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        detail = (await admin.call("GET", "/infra/codegen/detail", tableId=sub_id))["data"]
        join = next(column["id"] for column in detail["columns"] if column["columnName"] == "master_id")
        table = {**detail["table"], "parentMenuId": 1, "templateType": 15, "masterTableId": master_id}
        return {**table, "subJoinColumnId": join}, detail["columns"], join

    stale_table, stale_columns, stale_join = await editor()
    await codegen.sync_codegen_from_db(1, sub_id)
    _, _, active_join = await editor()
    assert active_join != stale_join
    saved = await admin.call(
        "PUT",
        "/infra/codegen/update",
        {"table": stale_table, "columns": [{**c, "columnComment": "旧编辑页"} for c in stale_columns]},
    )
    assert saved == {"code": 0, "data": True, "msg": ""}
    [[join]] = await env.sql("SELECT sub_join_column_id FROM infra_codegen_table WHERE id = :t", t=sub_id)
    assert join == stale_join
    # 活动字段与已删除的旧编号字段都没有被这次保存改动（updateById 带 deleted = 0）
    comments = await env.sql("SELECT column_comment FROM infra_codegen_column WHERE table_id = :t", t=sub_id)
    assert len(comments) == 2 * len(stale_columns)
    assert all(row[0] != "旧编辑页" for row in comments)
    with pytest.raises(ServiceException) as caught:
        await codegen.generation_codes(master_id)
    assert error_code(caught) == CODEGEN_SUB_COLUMN_NOT_EXISTS.code

    fresh_table, fresh_columns, _ = await editor()
    saved = await admin.call("PUT", "/infra/codegen/update", {"table": fresh_table, "columns": fresh_columns})
    assert saved["code"] == 0, saved
    # 主子表校验通过后按 MASTER_NORMAL 生成：主表单之外另有子表单组件（模板与 Java 逐字节对照见单测 test_engine_master）
    paths = [file.path for file in await codegen.generation_codes(master_id)]
    assert any("/components/" in path and path.endswith("Form.vue") for path in paths), paths


async def test_import_table_name_contract(env: Env, tables: Callable[..., Awaitable[str]]) -> None:
    """导入的表名按逗号拆开、忽略大小写字面比较（不当正则），多张匹配时取排序后的第一张；前后带空白、正则写法按导入的
    表不存在；null 与空串排除系统表后取第一张，只有逗号时不过滤（同 Java getTableList0）。"""
    codegen = _codegen(env)
    base = "cg_it_" + secrets.token_hex(4)
    first, second = await tables(name=base + "_a"), await tables(name=base + "_b")
    for name in [f" {first}", base + "_.*", base + "_[ab]"]:
        with pytest.raises(ServiceException) as caught:
            await codegen.create_codegen_list(1, "it", 0, [name])
        assert error_code(caught) == CODEGEN_IMPORT_TABLE_NULL.code, name
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [f"{second.upper()},{first},"])
    [[stored]] = await env.sql("SELECT table_name FROM infra_codegen_table WHERE id = :t", t=table_id)
    assert stored == first
    # 排在本库所有表之前的一张；经 HTTP 分别以 null、空串、只有逗号导入，取到的都是它；重复导入报已存在
    head = await tables(name="a0_it_" + secrets.token_hex(4))
    names = [row[0] for row in await env.sql(_TABLE_NAMES[env.db.kind])]
    assert min(names) == head, sorted(names)[:3]
    admin = await super_admin(env)
    for name in (None, "", ","):
        body = {"dataSourceConfigId": 0, "tableNames": [name]}
        created = await admin.call("POST", "/infra/codegen/create-list", body)
        assert created["code"] == 0, (name, created)
        [table_id] = created["data"]
        [[stored]] = await env.sql("SELECT table_name FROM infra_codegen_table WHERE id = :t", t=table_id)
        assert stored == head, name
        again = await admin.call("POST", "/infra/codegen/create-list", body)
        assert again["code"] == CODEGEN_TABLE_EXISTS.code, (name, again)
        await codegen.delete_codegen(1, table_id)


async def test_postgres_primary_key_include_columns_are_not_keys(
    env: Env, tables: Callable[..., Awaitable[str]]
) -> None:
    """PostgreSQL 主键索引 INCLUDE 的附带列不是主键成员（同 pgjdbc getPrimaryKeys 按 conkey）。"""
    if env.db.kind != POSTGRESQL:
        pytest.skip("INCLUDE 主键只有 PostgreSQL 支持")
    codegen = _codegen(env)
    single = await tables(
        [("id", "", "int8", False), ("tenant_code", "", "varchar(32)", False), ("title", "", "varchar(64)", True)],
        key="(id) INCLUDE (tenant_code, title)",
    )
    composite = await tables(
        [("order_id", "", "int8", False), ("line_no", "", "int4", False), ("sku", "", "varchar(32)", True)],
        key="(order_id, line_no) INCLUDE (sku)",
    )
    ids = await codegen.create_codegen_list(1, "it", 0, [single, composite])
    flags = []
    for table_id in ids:
        rows = await env.sql(
            "SELECT column_name, primary_key FROM infra_codegen_column WHERE table_id = :t ORDER BY ordinal_position",
            t=table_id,
        )
        flags.append([(row[0], bool(row[1])) for row in rows])
    assert flags == [
        [("id", True), ("tenant_code", False), ("title", False)],
        [("order_id", True), ("line_no", True), ("sku", False)],
    ]


async def test_update_null_column_members_follow_java_order(env: Env, tables: Callable[..., Awaitable[str]]) -> None:
    """columns 的 null 成员：@Valid 跳过，先过权限、表存在性，再在 service 里随 BeanUtils.toBean 滤掉（成功）。顶层
    重复的 table：前一次的类型错误先报出；后一次为 null 时重置为 null。"""
    codegen = _codegen(env)
    table = await tables()
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [table])
    admin = await super_admin(env)
    detail = (await admin.call("GET", "/infra/codegen/detail", tableId=table_id))["data"]
    table_body = {**detail["table"], "parentMenuId": 1, "remark": "null 成员"}
    columns = [None, *detail["columns"], None]

    reader = await granted_user(env, admin.tenant_id, ("infra:codegen:query",))
    denied = await reader.call("PUT", "/infra/codegen/update", {"table": table_body, "columns": columns})
    assert (denied["code"], denied["msg"]) == (403, "没有该操作权限")
    missing = await admin.call(
        "PUT", "/infra/codegen/update", {"table": {**table_body, "id": 987654321}, "columns": columns}
    )
    assert missing["code"] == CODEGEN_TABLE_NOT_EXISTS.code, missing
    assert await admin.call("PUT", "/infra/codegen/update", {"table": table_body, "columns": columns}) == {
        "code": 0,
        "data": True,
        "msg": "",
    }
    [[remark]] = await env.sql("SELECT remark FROM infra_codegen_table WHERE id = :t", t=table_id)
    assert remark == "null 成员"

    async def raw(body: str) -> dict[str, Any]:
        headers = {"Authorization": "Bearer " + admin.token, "tenant-id": str(admin.tenant_id)}
        headers["Content-Type"] = "application/json"
        response = await env.client.put("/admin-api/infra/codegen/update", content=body.encode(), headers=headers)
        result: dict[str, Any] = response.json()
        return result

    valid_table = json.dumps(table_body, ensure_ascii=False)
    duplicated = await raw(f'{{"table": "abc", "table": {valid_table}, "columns": []}}')
    assert (duplicated["code"], duplicated["msg"]) == (400, "请求参数类型错误:table")
    reset = await raw(f'{{"table": {valid_table}, "table": null, "columns": []}}')
    assert (reset["code"], reset["msg"]) == (400, "请求参数不正确:表定义不能为空")
    reset = await raw(f'{{"columns": [], "table": {valid_table}, "columns": null}}')
    assert (reset["code"], reset["msg"]) == (400, "请求参数不正确:字段定义不能为空")
