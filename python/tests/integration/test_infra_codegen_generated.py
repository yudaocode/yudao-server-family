"""代码生成的生成物在真库上运行：在本轮专用库建表，经 CodegenService 导入与预览生成 Python 后端，把生成的包放进临时
目录挂到 app 包下导入，再用生成的 service 对这张表做增删改查与分页（多选字段的 JSON 数组、BigDecimal、布尔（MySQL
bit(1)、PostgreSQL boolean）、时间与各种查询条件、租户隔离、NOT_NULL 更新与不存在报错）。MySQL 与 PostgreSQL 都运行
（PostgreSQL 的表按 yudao 脚本的写法：主键没有默认值、另建 `<表名>_seq` 序列，表与列都有注释）。"""

from __future__ import annotations

import dataclasses
import importlib
import os
import secrets
import sys
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import app
from app.config import load_config
from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam
from app.framework.db import POSTGRESQL
from app.framework.tenant import TenantScope
from app.framework.web.body import decode_object
from app.framework.web.request import field_types
from app.infra.codegen.service import CodegenService
from app.infra.datasource.service import DataSourceConfigService

from .conftest import SHANGHAI, Env

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

MODULE = "pygen"


@pytest.fixture
def generated_root(tmp_path: Path) -> Iterator[Path]:
    """临时目录挂到 app.__path__，结束后摘掉并清理导入过的生成模块。"""
    root = tmp_path / "ext"
    (root / MODULE).mkdir(parents=True)
    (root / MODULE / "__init__.py").write_text("")
    app.__path__.append(str(root))
    try:
        yield root
    finally:
        app.__path__.remove(str(root))
        for name in [name for name in sys.modules if name == f"app.{MODULE}" or name.startswith(f"app.{MODULE}.")]:
            del sys.modules[name]


def _codegen(env: Env) -> CodegenService:
    config = load_config(
        {
            "YUDAO_DATABASE_URL": os.environ["YUDAO_TEST_DATABASE_URL"],
            "YUDAO_REDIS_URL": os.environ["YUDAO_TEST_REDIS_URL"],
        }
    )
    return CodegenService(env.db, DataSourceConfigService(env.db, config.encryptor, config.database_url))


def _page(module: ModuleType, klass: str, **values: Any) -> Any:
    page_type = getattr(module, klass + "PageReqVO")
    defaults = {
        item.name: (None, None) if "TimeRange" in str(item.type) else None for item in dataclasses.fields(page_type)
    }
    return page_type(**{**defaults, "page": PageParam(), **values})


# PostgreSQL 的同一张表：(列, 类型, 注释)
_PG_COLUMNS = [
    ("id", "int8 NOT NULL", "编号"),
    ("name", "varchar(64) NOT NULL", "名字"),
    ("sex", "int4 NULL", "性别"),
    ("score", "numeric(10, 2) NULL", "分数"),
    ("enabled", "bool NULL", "是否启用"),
    ("birthday", "timestamp NULL", "生日"),
    ("tags", "varchar(255) NULL", "标签"),
    ("ref_ids", "varchar(255) NULL", "关联编号"),
    ("creator", "varchar(64) NULL DEFAULT ''", "创建者"),
    ("create_time", "timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP", "创建时间"),
    ("updater", "varchar(64) NULL DEFAULT ''", "更新者"),
    ("update_time", "timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP", "更新时间"),
    ("deleted", "int2 NOT NULL DEFAULT 0", "是否删除"),
    ("tenant_id", "int8 NOT NULL DEFAULT 0", "租户编号"),
]


async def _create_postgres_table(env: Env, table_name: str) -> None:
    defs = ", ".join(f"{name} {type_}" for name, type_, _ in _PG_COLUMNS)
    await env.sql(f"CREATE TABLE {table_name} ({defs}, PRIMARY KEY (id))")
    await env.sql(f"CREATE SEQUENCE {table_name}_seq START 1")
    await env.sql(f"COMMENT ON TABLE {table_name} IS '生成物验收'")
    for name, _, comment in _PG_COLUMNS:
        await env.sql(f"COMMENT ON COLUMN {table_name}.{name} IS '{comment}'")


async def test_generated_python_runs_on_real_database(env: Env, generated_root: Path) -> None:
    table_name = "pygen_it_" + secrets.token_hex(4)
    business = "it" + secrets.token_hex(3)
    if env.db.kind == POSTGRESQL:
        await _create_postgres_table(env, table_name)
    else:
        await _create_mysql_table(env, table_name)
    try:
        await _run(env, generated_root, table_name, business)
    finally:
        await env.sql(f"DROP TABLE IF EXISTS {table_name}")
        if env.db.kind == POSTGRESQL:
            await env.sql(f"DROP SEQUENCE IF EXISTS {table_name}_seq")
        await env.sql("UPDATE infra_codegen_table SET deleted = 1 WHERE table_name = :n", n=table_name)


async def _create_mysql_table(env: Env, table_name: str) -> None:
    await env.sql(
        f"CREATE TABLE {table_name} ("
        "id bigint NOT NULL AUTO_INCREMENT COMMENT '编号',"
        "name varchar(64) NOT NULL COMMENT '名字',"
        "sex int NULL COMMENT '性别',"
        "score decimal(10, 2) NULL COMMENT '分数',"
        "enabled bit(1) NULL COMMENT '是否启用',"
        "birthday datetime NULL COMMENT '生日',"
        "tags varchar(255) NULL COMMENT '标签',"
        "ref_ids varchar(255) NULL COMMENT '关联编号',"
        "creator varchar(64) DEFAULT '' COMMENT '创建者',"
        "create_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',"
        "updater varchar(64) DEFAULT '' COMMENT '更新者',"
        "update_time datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',"
        "deleted bit(1) NOT NULL DEFAULT b'0' COMMENT '是否删除',"
        "tenant_id bigint NOT NULL DEFAULT 0 COMMENT '租户编号',"
        "PRIMARY KEY (id)) COMMENT = '生成物验收'"
    )


async def _run(env: Env, generated_root: Path, table_name: str, business: str) -> None:
    codegen = _codegen(env)
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [table_name])
    await env.sql(
        "UPDATE infra_codegen_table SET module_name = :m, business_name = :b, class_name = 'PygenItem' WHERE id = :id",
        m=MODULE,
        b=business,
        id=table_id,
    )
    conditions = {
        "name": ("LIKE", None, None),
        "sex": ("=", None, None),
        "score": (">=", None, None),
        "enabled": ("=", None, None),
        "birthday": ("BETWEEN", None, None),
        "tags": ("=", "checkbox", None),
        "ref_ids": ("!=", "checkbox", "Long"),
    }
    for column, (condition, html_type, java_type) in conditions.items():
        await env.sql(
            "UPDATE infra_codegen_column SET list_operation = TRUE, list_operation_condition = :c,"
            " html_type = COALESCE(:h, html_type), java_type = COALESCE(:j, java_type)"
            " WHERE table_id = :t AND column_name = :n",
            c=condition,
            h=html_type,
            j=java_type,
            t=table_id,
            n=column,
        )
    files = await codegen.generation_codes(table_id)
    package = generated_root / MODULE / business
    package.mkdir()
    for file in files:
        if file.path.startswith(f"python/app/{MODULE}/{business}/"):
            (package / Path(file.path).name).write_text(file.code, encoding="utf-8")
    assert sorted(path.name for path in package.iterdir()) == [
        "__init__.py",
        "error_code.py",
        "models.py",
        "repository.py",
        "router.py",
        "schemas.py",
        "service.py",
    ]
    schemas = importlib.import_module(f"app.{MODULE}.{business}.schemas")
    service_module = importlib.import_module(f"app.{MODULE}.{business}.service")
    importlib.import_module(f"app.{MODULE}.{business}.router")
    service = service_module.ItemService(env.db)
    save = schemas.ItemSaveReqVO
    tenant_id, other_tenant = await env.create_tenant(), await env.create_tenant()
    scope = TenantScope.of(tenant_id)
    birthday = datetime(2000, 1, 2, 3, 4, 5, tzinfo=SHANGHAI)

    row_id = await service.create_item(
        scope,
        7,
        save.model_validate(
            {
                "name": "张三",
                "sex": 1,
                "score": "12.50",
                "enabled": True,
                "birthday": birthday,
                "tags": ["a", "b"],
                "refIds": [1, 2],
            }
        ),
    )
    raw = await env.sql(
        f"SELECT name, sex, score, enabled = TRUE, birthday, tags, ref_ids, creator, tenant_id, deleted + 0 "
        f"FROM {table_name} WHERE id = :id",
        id=row_id,
    )
    assert raw == [
        ("张三", 1, Decimal("12.50"), 1, datetime(2000, 1, 2, 3, 4, 5), '["a","b"]', "[1,2]", "7", tenant_id, 0)
    ]

    found = await service.get_item(scope, row_id)
    resp = schemas.ItemRespVO.of(found)
    assert (resp.id, resp.name, resp.score, resp.tags, resp.ref_ids) == (
        row_id,
        "张三",
        Decimal("12.50"),
        ["a", "b"],
        [1, 2],
    )
    assert await service.get_item(TenantScope.of(other_tenant), row_id) is None

    # 分页：各种条件命中与不命中；多选字段按「包含该元素」，!= 为不包含
    match = {
        "name": "张",
        "sex": 1,
        "score": Decimal("12"),
        "enabled": True,
        "birthday": (datetime(1999, 1, 1, tzinfo=SHANGHAI), datetime(2001, 1, 1, tzinfo=SHANGHAI)),
        "tags": "b",
        "ref_ids": 3,
    }
    result = await service.get_item_page(scope, _page(schemas, "Item", **match))
    assert (result.total, [item["id"] for item in result.items]) == (1, [row_id])
    for miss in ({"name": "李"}, {"score": Decimal("13")}, {"tags": "c"}, {"ref_ids": 2}, {"enabled": False}):
        result = await service.get_item_page(scope, _page(schemas, "Item", **{**match, **miss}))
        assert result.total == 0, miss
    assert (await service.get_item_page(TenantScope.of(other_tenant), _page(schemas, "Item"))).total == 0

    # 更新只写非 null 的字段；不存在、删除后报不存在
    await service.update_item(scope, 8, save.model_validate({"id": row_id, "name": "李四", "score": "1e1"}))
    raw = await env.sql(f"SELECT name, score, tags, updater FROM {table_name} WHERE id = :id", id=row_id)
    assert raw == [("李四", Decimal("10.00"), '["a","b"]', "8")]
    with pytest.raises(ServiceException) as caught:
        await service.update_item(scope, 8, save.model_validate({"id": row_id + 1000, "name": "x"}))
    assert caught.value.msg == "生成物验收不存在"
    # 非法的 BigDecimal 在请求体绑定时报错（JavaDecimal），不进 service
    with pytest.raises(ServiceException) as caught:
        decode_object(f'{{"id":{row_id},"name":"x","score":"abc"}}'.encode(), field_types(save), SHANGHAI)
    assert caught.value.msg == "请求参数类型错误:abc"
    await service.delete_item_list(scope, 9, [row_id])
    assert await env.sql(f"SELECT deleted + 0, updater FROM {table_name} WHERE id = :id", id=row_id) == [(1, "9")]
    with pytest.raises(ServiceException):
        await service.delete_item(scope, 9, row_id)
