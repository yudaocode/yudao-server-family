"""代码生成的生成物经真实 HTTP 运行（MySQL 与 PostgreSQL）：在本轮专用库建普通业务表，经 CodegenService 导入与生成，
把生成的包挂到 app 包下，按包说明登记路由与 API 日志元数据，再用超级管理员调用生成的接口。

- 业务主键 inventory_no、没有租户、审计与 deleted 列的表：新增（PostgreSQL 取 `<表名>_seq`）、详情、分页、修改、物理
  删除与批量删除；原生 DATE、TIME 的响应为 `[年,月,日]`、`[时,分,秒]`，DECIMAL 的 JSON 数字原文保留末尾零；日期区间、
  时间与日期时间的非区间比较、Decimal 与 Double 条件、空的 Decimal 条件忽略、字符串多选的 null 成员、以下划线开头的
  属性名；Vue3 页面的行主键用 inventoryNo；按查询条件导出 Excel。
- id 主键、带租户、审计与 deleted 列的表：DATE 相等、TIME 区间与日期时间相等的条件，跨租户不可见，逻辑删除写删除人。
- 同样的表在字段编辑里改了 tenant_id、deleted、create_time 的 Java 属性名：仍按物理列带租户条件、逻辑删除。
- 必填 DECIMAL、DOUBLE、FLOAT：缺省、null、空白（含两个空格）按「不能为空」，不写库。
- LocalDateTime 的纳秒按 JDBC 四舍五入到微秒（含跨午夜），Double、Float 的上溢、NaN、Infinity、1e100 与单精度舍入，
  POST、PUT 写库读回与详情响应对照固定 Java 两库实跑。
"""

from __future__ import annotations

import importlib
import io
import json
import math
import re
import secrets
import sys
import zipfile
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import app
from app.framework.apilog.routes import lookup_route, register_routes
from app.framework.db import POSTGRESQL
from app.framework.excel import read as read_excel
from app.framework.web.routing import RouteGroup
from app.system.dict.service import DictService

from .conftest import SHANGHAI, Env
from .test_infra_codegen_generated import _codegen
from .test_system_admin import Admin, super_admin

pytestmark = [pytest.mark.integration, pytest.mark.postgresql]

MODULE = "pyrun"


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


# (列名, MySQL 类型, PostgreSQL 类型, 注释)
Column = tuple[str, str, str, str]
BASE: list[Column] = [
    ("creator", "varchar(64) DEFAULT ''", "varchar(64) DEFAULT ''", "创建者"),
    ("create_time", "datetime NOT NULL DEFAULT CURRENT_TIMESTAMP", "timestamp NOT NULL DEFAULT now()", "创建时间"),
    ("updater", "varchar(64) DEFAULT ''", "varchar(64) DEFAULT ''", "更新者"),
    ("update_time", "datetime NOT NULL DEFAULT CURRENT_TIMESTAMP", "timestamp NOT NULL DEFAULT now()", "更新时间"),
    ("deleted", "bit(1) NOT NULL DEFAULT b'0'", "int2 NOT NULL DEFAULT 0", "是否删除"),
    ("tenant_id", "bigint NOT NULL DEFAULT 0", "int8 NOT NULL DEFAULT 0", "租户编号"),
]


async def _create_table(env: Env, name: str, pk: str, columns: list[Column]) -> None:
    """建表（PostgreSQL 另建 `<表名>_seq` 序列、写表与列注释，主键没有默认值，同 yudao 的 PostgreSQL 脚本）。"""
    if env.db.kind == POSTGRESQL:
        defs = ", ".join(f"{column} {pg}" for column, _, pg, _ in columns)
        await env.sql(f"CREATE TABLE {name} ({pk} int8 NOT NULL, {defs}, PRIMARY KEY ({pk}))")
        await env.sql(f"CREATE SEQUENCE {name}_seq START 1")
        await env.sql(f"COMMENT ON TABLE {name} IS '生成物运行'")
        await env.sql(f"COMMENT ON COLUMN {name}.{pk} IS '编号'")
        for column, _, _, comment in columns:
            await env.sql(f"COMMENT ON COLUMN {name}.{column} IS '{comment}'")
        return
    defs = ", ".join(f"{column} {mysql} COMMENT '{comment}'" for column, mysql, _, comment in columns)
    await env.sql(
        f"CREATE TABLE {name} ({pk} bigint NOT NULL AUTO_INCREMENT COMMENT '编号', {defs}, PRIMARY KEY ({pk}))"
        " COMMENT = '生成物运行'"
    )


async def _drop_table(env: Env, name: str) -> None:
    await env.sql(f"DROP TABLE IF EXISTS {name}")
    if env.db.kind == POSTGRESQL:
        await env.sql(f"DROP SEQUENCE IF EXISTS {name}_seq")
    await env.sql("UPDATE infra_codegen_table SET deleted = :d WHERE table_name = :n", d=1, n=name)


async def _generate(
    env: Env, root: Path, table_name: str, business: str, columns: dict[str, dict[str, Any]]
) -> tuple[Any, dict[str, str]]:
    """导入并生成：按 columns 改字段的查询条件、显示类型与 Java 属性名，生成的包写进临时目录后按包说明挂载。"""
    codegen = _codegen(env)
    [table_id] = await codegen.create_codegen_list(1, "it", 0, [table_name])
    await env.sql(
        "UPDATE infra_codegen_table SET module_name = :m, business_name = :b, class_name = :c WHERE id = :id",
        m=MODULE,
        b=business,
        c="Pyrun" + business.capitalize(),
        id=table_id,
    )
    for column_name, changes in columns.items():
        sets = ", ".join(f"{key} = :{key}" for key in changes)
        await env.sql(
            f"UPDATE infra_codegen_column SET {sets} WHERE table_id = :t AND column_name = :n",
            **changes,
            t=table_id,
            n=column_name,
        )
    return await _mount(env, root, table_id, business)


async def _save_and_generate(
    env: Env, admin: Admin, root: Path, table_name: str, business: str, columns: dict[str, dict[str, Any]]
) -> tuple[Any, dict[str, str], list[dict[str, Any]]]:
    """导入后照前端「修改生成配置」：经 HTTP 取 `/infra/codegen/detail`，按 columns（列名 → JSON 名的改动）改字段，
    再经 `/infra/codegen/update` 保存，然后生成并挂载。返回导入时（修改前）的字段定义。"""
    [table_id] = await _codegen(env).create_codegen_list(1, "it", 0, [table_name])
    _, detail = await _ok(admin, "GET", "/infra/codegen/detail", tableId=table_id)
    table = {**detail["table"], "moduleName": MODULE, "businessName": business, "parentMenuId": 1}
    table["className"] = "Pyrun" + business.capitalize()
    saved = [{**column, **columns.get(column["columnName"], {})} for column in detail["columns"]]
    body = json.dumps({"table": table, "columns": saved}, ensure_ascii=False)
    await _ok(admin, "PUT", "/infra/codegen/update", body)
    router, files = await _mount(env, root, table_id, business)
    return router, files, detail["columns"]


async def _mount(env: Env, root: Path, table_id: int, business: str) -> tuple[Any, dict[str, str]]:
    """生成的包写进临时目录后按包说明挂载。"""
    codegen = _codegen(env)
    files = {file.path: file.code for file in await codegen.generation_codes(table_id)}
    package = root / MODULE / business
    package.mkdir()
    for path, code in files.items():
        if path.startswith(f"python/app/{MODULE}/{business}/"):
            (package / Path(path).name).write_text(code, encoding="utf-8")
    router = importlib.import_module(f"app.{MODULE}.{business}.router")
    service = importlib.import_module(f"app.{MODULE}.{business}.service")
    routes = RouteGroup()
    klass = "Pyrun" + business.capitalize()
    klass = klass.removeprefix("Pyrun")  # 类名去掉模块名前缀（CodegenEngine 的 simpleClassName）
    router.register(routes, getattr(service, klass + "Service")(env.db), DictService(env.db))
    register_routes(router.API_ROUTES)
    env.app.include_router(routes.router)
    env.app.state.route_group.models.update(routes.models)  # 另建的路由组，接口文档要用到它的模型
    return router, files


def _listed(condition: str, **extra: Any) -> dict[str, Any]:
    return {"list_operation": True, "list_operation_condition": condition, **extra}


async def _call(admin: Admin, method: str, path: str, body: str | None = None, **params: Any) -> tuple[str, Any]:
    """调用接口，返回响应原文与解析结果（小数按 Decimal 解析，保留 JSON 里的数字写法）。"""
    headers = {"Authorization": "Bearer " + admin.token, "tenant-id": str(admin.tenant_id)}
    if body is not None:
        headers["Content-Type"] = "application/json"
    response = await admin.env.client.request(
        method, "/admin-api" + path, params=params or None, content=body, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.text, json.loads(response.text, parse_float=Decimal)


async def _ok(admin: Admin, method: str, path: str, body: str | None = None, **params: Any) -> tuple[str, Any]:
    text, result = await _call(admin, method, path, body, **params)
    assert result["code"] == 0, text
    return text, result["data"]


async def test_generated_business_key_table_over_http(env: Env, generated_root: Path) -> None:
    table_name = "pyrun_inv_" + secrets.token_hex(4)
    business = "inv" + secrets.token_hex(3)
    double = "double precision" if env.db.kind == POSTGRESQL else "double"
    await _create_table(
        env,
        table_name,
        "inventory_no",
        [
            ("name", "varchar(64) NOT NULL", "varchar(64) NOT NULL", "名字"),
            ("birthday", "date NULL", "date NULL", "生日"),
            ("alarm", "time NULL", "time NULL", "提醒时间"),
            ("amount", "decimal(12, 2) NULL", "numeric(12, 2) NULL", "金额"),
            ("ratio", f"{double} NULL", f"{double} NULL", "比例"),
            ("checked_at", "datetime NULL", "timestamp NULL", "盘点时间"),
            ("tags", "varchar(255) NULL", "varchar(255) NULL", "标签"),
            ("secret_note", "varchar(64) NULL", "varchar(64) NULL", "备注"),
        ],
    )
    try:
        router, files = await _generate(
            env,
            generated_root,
            table_name,
            business,
            {
                "name": _listed("LIKE"),
                "birthday": _listed("BETWEEN"),
                "alarm": _listed(">="),
                "amount": _listed("="),
                "ratio": _listed(">="),
                "checked_at": _listed("<="),
                "tags": _listed("=", html_type="checkbox"),
                "secret_note": {"java_field": "_secret"},
            },
        )
        base = f"/{MODULE}/{business}"
        vue = files[next(path for path in files if path.endswith("/index.vue"))]
        # Vue3 列表的行主键、编辑、删除与多选都取 inventoryNo；详情与删除的请求参数仍是 id（同 Java 控制器）
        assert 'row-key="inventoryNo"' in vue and "scope.row.inventoryNo)" in vue
        assert "item.inventoryNo!)" in vue and "scope.row.id" not in vue
        api = files[next(path for path in files if path.endswith(f"/api/{MODULE}/{business}/index.ts"))]
        assert "inventoryNo: number" in api and "/get?id=" in api
        models = files[f"python/app/{MODULE}/{business}/models.py"]
        assert all(f'Column("{name}"' not in models for name in ("tenant_id", "deleted", "creator", "update_time"))
        # 生成的接口在 API 访问日志里按导出记录。
        assert lookup_route("GET", f"/admin-api{base}/page") == router.API_ROUTES[f"GET /admin-api{base}/page"]
        metadata = lookup_route("GET", f"/admin-api{base}/export-excel")
        assert metadata is not None and metadata.operate_type == 5
        admin = await super_admin(env)
        checked_at = datetime(2000, 1, 2, 3, 4, 5, tzinfo=SHANGHAI)
        millis = int(checked_at.timestamp() * 1000)
        body = (
            '{"name":"张三","birthday":"2000-01-02","alarm":"03:04:05","amount":12.30,"ratio":0.5,'
            f'"checkedAt":{millis},"tags":["a",null,"b"],"_secret":"s1"}}'
        )
        _, row_id = await _ok(admin, "POST", base + "/create", body)
        exported = await env.client.get(
            f"/admin-api{base}/export-excel",
            params={"name": "张三", "pageSize": 1},
            headers={"Authorization": "Bearer " + admin.token, "tenant-id": str(admin.tenant_id)},
        )
        [record] = read_excel(exported.content)
        assert record.long("编号") == row_id
        assert record.string("名字") == "张三"
        assert record.string("标签") == '["a",null,"b"]'
        assert Decimal(record.string("金额")) == Decimal("12.30")
        _, invalid = await _call(admin, "GET", base + "/export-excel", pageNo=0)
        assert invalid["code"] == 400
        raw = await env.sql(
            f"SELECT name, birthday, alarm, amount, tags, secret_note FROM {table_name} WHERE inventory_no = :id",
            id=row_id,
        )
        assert len(raw) == 1 and raw[0][0] == "张三" and raw[0][3] == Decimal("12.30")
        assert str(raw[0][1]) == "2000-01-02" and str(raw[0][2]) in ("03:04:05", "3:04:05")
        assert (raw[0][4], raw[0][5]) == ('["a",null,"b"]', "s1")
        if env.db.kind == POSTGRESQL:
            assert row_id == (await env.sql(f"SELECT last_value FROM {table_name}_seq"))[0][0]

        text, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert data == {
            "inventoryNo": row_id,
            "name": "张三",
            "birthday": [2000, 1, 2],
            "alarm": [3, 4, 5],
            "amount": Decimal("12.30"),
            "ratio": Decimal("0.5"),
            "checkedAt": millis,
            "tags": ["a", None, "b"],
            "_secret": "s1",
        }
        assert '"amount":12.30,' in text and '"birthday":[2000,1,2],' in text and '"alarm":[3,4,5],' in text

        hit = {
            "name": "张",
            "birthday": "2000-01-01 00:00:00,2000-01-31 23:59:59",
            "alarm": "03:04",
            "amount": "12.3",
            "ratio": " 0.5 ",
            "checkedAt": "2000-01-02T03:04:05",
            "tags": "b",
        }
        text, data = await _ok(admin, "GET", base + "/page", **hit)
        assert data["total"] == 1 and [item["inventoryNo"] for item in data["list"]] == [row_id]
        assert '"amount":12.30,' in text
        _, data = await _ok(admin, "GET", base + "/page", **{**hit, "amount": ""})
        assert data["total"] == 1  # 清空的 Decimal 条件按 null 忽略
        for miss in (
            {"birthday": "2001-01-01 00:00:00,2001-01-31 23:59:59"},
            {"alarm": "03:04:06"},
            {"amount": "12.31"},
            {"ratio": "0.6"},
            {"checkedAt": "2000-01-02T03:04:04"},
            {"tags": "c"},
        ):
            _, data = await _ok(admin, "GET", base + "/page", **{**hit, **miss})
            assert data["total"] == 0, miss
        # 非区间的 LocalDateTime 没有 @DateTimeFormat：只认 ISO（Spring 6.2.19 实测），文案带生成 VO 的 @Schema；
        # BigDecimal 按 new BigDecimal
        _, result = await _call(admin, "GET", base + "/page", checkedAt="2000-01-02 03:04:05")
        assert result == {
            "code": 400,
            "data": None,
            "msg": "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type "
            "'java.time.LocalDateTime' for property 'checkedAt'; Failed to convert from type [java.lang.String] to "
            "type [@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime] for value "
            "[2000-01-02 03:04:05]",
        }
        _, result = await _call(admin, "GET", base + "/page", amount="abc")
        assert result == {
            "code": 400,
            "data": None,
            "msg": "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type "
            "'java.math.BigDecimal' for property 'amount'; Character a is neither a decimal digit number, decimal "
            'point, nor "e" notation exponential mark.',
        }
        _, result = await _call(admin, "POST", base + "/create", '{"name":"x","birthday":"2000/01/02"}')
        assert (result["code"], result["msg"]) == (400, "请求参数类型错误:2000/01/02")

        # 修改只写非 null 字段（name 有 @NotEmpty，同 Java）；没有审计列也能更新；数组写法的日期与时间
        update = f'{{"inventoryNo":{row_id},"name":"王五","amount":"1e1","birthday":[2000,2,3],"alarm":[23,59]}}'
        await _ok(admin, "PUT", base + "/update", update)
        text, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert (data["name"], data["birthday"], data["alarm"]) == ("王五", [2000, 2, 3], [23, 59])
        assert (data["tags"], data["_secret"], data["checkedAt"]) == (["a", None, "b"], "s1", millis)
        assert '"amount":10.00,' in text

        # 没有 deleted 列：物理删除
        _, second = await _ok(admin, "POST", base + "/create", '{"name":"李四"}')
        await _ok(admin, "DELETE", base + "/delete", id=row_id)
        await _ok(admin, "DELETE", base + "/delete-list", ids=f"{second},{second + 1000}")
        assert await env.sql(f"SELECT COUNT(*) FROM {table_name}") == [(0,)]
        _, result = await _call(admin, "DELETE", base + "/delete", id=row_id)
        assert result["code"] != 0
    finally:
        await _drop_table(env, table_name)


async def test_generated_tenant_table_over_http(env: Env, generated_root: Path) -> None:
    table_name = "pyrun_ten_" + secrets.token_hex(4)
    business = "ten" + secrets.token_hex(3)
    await _create_table(
        env,
        table_name,
        "id",
        [
            ("name", "varchar(64) NOT NULL", "varchar(64) NOT NULL", "名字"),
            ("ship_day", "date NULL", "date NULL", "发货日"),
            ("open_at", "time NULL", "time NULL", "开门时间"),
            ("checked_at", "datetime NULL", "timestamp NULL", "盘点时间"),
            *BASE,
        ],
    )
    try:
        await _generate(
            env,
            generated_root,
            table_name,
            business,
            {"ship_day": _listed("="), "open_at": _listed("BETWEEN"), "checked_at": _listed("=")},
        )
        base = f"/{MODULE}/{business}"
        admin, other = await super_admin(env), await super_admin(env)
        millis = int(datetime(2000, 1, 2, 3, 4, 5, tzinfo=SHANGHAI).timestamp() * 1000)
        body = f'{{"name":"甲","shipDay":"2000-01-02","openAt":"08:30","checkedAt":{millis}}}'
        _, row_id = await _ok(admin, "POST", base + "/create", body)
        assert await env.sql(f"SELECT tenant_id, creator FROM {table_name} WHERE id = :id", id=row_id) == [
            (admin.tenant_id, str(admin.user_id))
        ]
        _, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert (data["shipDay"], data["openAt"], data["checkedAt"]) == ([2000, 1, 2], [8, 30], millis)
        hit = {"shipDay": "2000-01-02", "openAt": "2000-01-01 08:00:00,2000-01-01 09:00:00"}
        hit["checkedAt"] = "2000-01-02T03:04:05"
        _, data = await _ok(admin, "GET", base + "/page", **hit)
        assert data["total"] == 1
        for miss in ({"shipDay": "2000-01-03"}, {"openAt": "2000-01-01 09:00:00,2000-01-01 10:00:00"}):
            _, data = await _ok(admin, "GET", base + "/page", **{**hit, **miss})
            assert data["total"] == 0, miss
        # 跨租户不可见
        _, data = await _ok(other, "GET", base + "/get", id=row_id)
        assert data is None
        _, data = await _ok(other, "GET", base + "/page")
        assert data["total"] == 0
        # 逻辑删除写删除人
        await _ok(admin, "DELETE", base + "/delete", id=row_id)
        deleted = await env.sql(f"SELECT deleted + 0, updater FROM {table_name} WHERE id = :id", id=row_id)
        assert deleted == [(1, str(admin.user_id))]
        _, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert data is None
    finally:
        await _drop_table(env, table_name)


async def test_generated_renamed_base_fields_keep_tenant_over_http(env: Env, generated_root: Path) -> None:
    """字段编辑里把 tenant_id、deleted、create_time 的 Java 属性名改成 tenantNo、removed、createdAt：生成物仍按物理列
    带租户条件（跨租户不可见、不能改删别的租户的行）、逻辑删除写删除人，响应用改过的 JSON 名。修订前按属性名判定，
    这张表生成的代码不按租户过滤、删除是物理删除。"""
    table_name = "pyrun_ren_" + secrets.token_hex(4)
    business = "ren" + secrets.token_hex(3)
    await _create_table(
        env, table_name, "id", [("name", "varchar(64) NOT NULL", "varchar(64) NOT NULL", "名字"), *BASE]
    )
    try:
        # tenant_id、deleted 默认不在响应里（同 Java 的 listOperationResult 默认值），这里打开以核对改过的 JSON 名
        renamed = {
            "tenant_id": {"java_field": "tenantNo", "list_operation_result": True},
            "deleted": _listed("=", java_field="removed", list_operation_result=True),
            "create_time": {"java_field": "createdAt"},
        }
        _, files = await _generate(env, generated_root, table_name, business, renamed)
        repository = files[f"python/app/{MODULE}/{business}/repository.py"]
        assert "return [scope.where(table), not_deleted(table)]" in repository
        base = f"/{MODULE}/{business}"
        admin, other = await super_admin(env), await super_admin(env)
        _, row_id = await _ok(admin, "POST", base + "/create", '{"name":"甲"}')
        _, other_id = await _ok(other, "POST", base + "/create", '{"name":"乙"}')
        rows = await env.sql(f"SELECT id, tenant_id FROM {table_name} ORDER BY id")
        assert rows == [(row_id, admin.tenant_id), (other_id, other.tenant_id)]
        _, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert (data["tenantNo"], data["removed"], isinstance(data["createdAt"], int)) == (admin.tenant_id, False, True)
        # deleted 照 Java RespVO 的类型：MySQL bit(1) 为 Boolean（false），PostgreSQL int2 为 Short（0）
        assert type(data["removed"]) is (int if env.db.kind == POSTGRESQL else bool)
        if env.db.kind == POSTGRESQL:
            _, data = await _ok(admin, "GET", base + "/page", removed=0)
            assert [item["id"] for item in data["list"]] == [row_id]
            _, result = await _call(admin, "GET", base + "/page", removed=32768)
            assert result["code"] == 400 and "32768" in result["msg"], result
        # 跨租户：看不到、改不到、删不到
        _, data = await _ok(admin, "GET", base + "/get", id=other_id)
        assert data is None
        _, data = await _ok(admin, "GET", base + "/page")
        assert [item["id"] for item in data["list"]] == [row_id]
        _, result = await _call(admin, "PUT", base + "/update", f'{{"id":{other_id},"name":"改"}}')
        assert result["code"] != 0
        await _ok(admin, "DELETE", base + "/delete-list", ids=f"{row_id},{other_id}")
        assert await env.sql(f"SELECT id, deleted + 0, name FROM {table_name} ORDER BY id") == [
            (row_id, 1, "甲"),
            (other_id, 0, "乙"),
        ]
        assert await env.sql(f"SELECT updater FROM {table_name} WHERE id = :id", id=row_id) == [(str(admin.user_id),)]
        _, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert data is None
        _, data = await _ok(other, "GET", base + "/get", id=other_id)
        assert data["name"] == "乙"
    finally:
        await _drop_table(env, table_name)


async def test_generated_byte_short_query_bounds_over_http(env: Env, generated_root: Path) -> None:
    """生成后走真实分页接口：Byte、Short 用 Spring 的有符号范围，超界不能静默按 Integer 查询。"""
    table_name = "pyrun_narrow_" + secrets.token_hex(4)
    business = "narrow" + secrets.token_hex(3)
    columns = [("level_no", "smallint", "int2", "等级"), ("rank_no", "smallint", "int2", "序号")]
    await _create_table(env, table_name, "id", columns)
    try:
        admin = await super_admin(env)
        config = {
            "level_no": {"javaType": "Byte", "listOperation": True, "listOperationCondition": "="},
            "rank_no": {"javaType": "Short", "listOperation": True, "listOperationCondition": "="},
        }
        await _save_and_generate(env, admin, generated_root, table_name, business, config)
        base = f"/{MODULE}/{business}"
        _, upper = await _ok(admin, "POST", base + "/create", '{"levelNo":127,"rankNo":32767}')
        # Jackson 的 Byte 可以接收 128，写入有符号的 -128。Spring 的查询参数不接受 128。
        _, lower = await _ok(admin, "POST", base + "/create", '{"levelNo":128,"rankNo":-32768}')
        for name, low, high in (("levelNo", -128, 127), ("rankNo", -32768, 32767)):
            for value, row_id in ((low, lower), (high, upper)):
                _, page = await _ok(admin, "GET", base + "/page", **{name: value})
                assert [item["id"] for item in page["list"]] == [row_id]
            for value in (low - 1, high + 1):
                _, result = await _call(admin, "GET", base + "/page", **{name: value})
                assert result["code"] == 400 and str(value) in result["msg"], result
    finally:
        await _drop_table(env, table_name)


async def test_generated_duplicate_json_name_and_default_float_over_http(env: Env, generated_root: Path) -> None:
    """两列共用 JSON 名时分别检查物理列，再比较 float/real 默认的 Double 与显式 Float 绑定。"""
    business = "dupe" + secrets.token_hex(3)
    table_name = "pyrun_" + business
    columns = [
        ("v_one", "varchar(36)", "varchar(36)", "第一列"),
        ("v_two", "varchar(36)", "varchar(36)", "第二列"),
        ("weight", "float", "real", "默认类型"),
        ("ratio", "double", "double precision", "显式单精度"),
    ]
    await _create_table(env, table_name, "id", columns)
    try:
        admin = await super_admin(env)
        edits = {"v_one": {"javaField": "same"}, "v_two": {"javaField": "same"}, "ratio": {"javaType": "Float"}}
        _, _, imported = await _save_and_generate(env, admin, generated_root, table_name, business, edits)
        assert {c["columnName"]: c["javaType"] for c in imported if c["columnName"] in ("weight", "ratio")} == {
            "weight": "Double",
            "ratio": "Double",
        }
        base = f"/{MODULE}/{business}"
        _, row_id = await _ok(admin, "POST", base + "/create", '{"same":"ONE","weight":0.1,"ratio":0.1}')
        select = f"SELECT v_one, v_two FROM {table_name}"
        assert await env.sql(select) == [("ONE", "ONE")]
        await env.sql(f"UPDATE {table_name} SET v_one='LEFT', v_two='RIGHT'")
        _, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert data["same"] == "RIGHT"
        await _ok(admin, "PUT", base + "/update", json.dumps({"id": row_id, "same": "UPDATED"}))
        assert await env.sql(select) == [("UPDATED", "UPDATED")]
        # 单精度列里的 0.1 与查询的 Double 0.1 不完全相等。记录实测差异，不为近似数引入容差。
        _, page = await _ok(admin, "GET", base + "/page", weight="0.1")
        assert page["total"] == 0
        _, page = await _ok(admin, "GET", base + "/page", ratio="0.1")
        assert [item["id"] for item in page["list"]] == [row_id]
    finally:
        await _drop_table(env, table_name)


async def test_generated_table_without_declared_pk_over_http(env: Env, generated_root: Path) -> None:
    """数据库没有主键约束，导入时按 id 推断主键，生成的详情接口仍能按该列查找。"""
    business = "nopk" + secrets.token_hex(3)
    table_name = "pyrun_" + business
    if env.db.kind == POSTGRESQL:
        await env.sql(f"CREATE TABLE {table_name} (id bigint, title varchar(40))")
        await env.sql(f"COMMENT ON TABLE {table_name} IS '无主键'")
        await env.sql(f"COMMENT ON COLUMN {table_name}.id IS '编号'")
        await env.sql(f"COMMENT ON COLUMN {table_name}.title IS '标题'")
    else:
        await env.sql(
            f"CREATE TABLE {table_name} (id bigint COMMENT '编号', title varchar(40) COMMENT '标题') COMMENT='无主键'"
        )
    try:
        admin = await super_admin(env)
        _, _, imported = await _save_and_generate(env, admin, generated_root, table_name, business, {})
        assert [c["columnName"] for c in imported if c["primaryKey"]] == ["id"]
        await env.sql(f"INSERT INTO {table_name}(id, title) VALUES(123, 'ABC')")
        _, data = await _ok(admin, "GET", f"/{MODULE}/{business}/get", id=123)
        assert data == {"id": 123, "title": "ABC"}
    finally:
        await _drop_table(env, table_name)


async def test_generated_required_decimal_fields_over_http(env: Env, generated_root: Path) -> None:
    """必填（NOT NULL）的 BigDecimal、Double、Float：请求体里缺省、null、空白与 "null" 在绑定时成为 null，按 @NotNull 报
    「请求参数不正确:xx不能为空」，不写库（同 Java 9be291b8 生成的 saveReqVO 经 MockMvc 实跑，
    tests/framework/fixtures/decimal_notnull_java_probe.tsv）；修订前空白通过校验、到 service 才成为 None 被丢掉，新增
    按库的 NOT NULL 失败。非法写法与布尔按「请求参数类型错误」，正常值写库。导入时 float/real 列按 MyBatis-Plus
    Generator 映射成 Double，当前数据库不会生成 Float；ratio 在字段编辑里手工改成 Float（同探针的 Float 字段）。"""
    table_name = "pyrun_req_" + secrets.token_hex(4)
    business = "req" + secrets.token_hex(3)
    double, single = ("double precision", "real") if env.db.kind == POSTGRESQL else ("double", "float")
    await _create_table(
        env,
        table_name,
        "id",
        [
            ("price", "decimal(10, 2) NOT NULL", "numeric(10, 2) NOT NULL", "价格"),
            ("rate", f"{double} NOT NULL", f"{double} NOT NULL", "比率"),
            ("ratio", f"{single} NOT NULL", f"{single} NOT NULL", "系数"),
        ],
    )
    try:
        _, files = await _generate(env, generated_root, table_name, business, {"ratio": {"java_type": "Float"}})
        java_types = await env.sql(
            "SELECT c.column_name, c.java_type FROM infra_codegen_column c"
            " JOIN infra_codegen_table t ON t.id = c.table_id"
            " WHERE t.table_name = :t AND c.column_name IN ('rate', 'ratio') ORDER BY c.column_name",
            t=table_name,
        )
        assert [tuple(row) for row in java_types] == [("rate", "Double"), ("ratio", "Float")]
        schemas = files[f"python/app/{MODULE}/{business}/schemas.py"]
        assert 'price: Annotated[Decimal | None, JavaDecimal, NotNull("价格不能为空")] = None' in schemas
        base = f"/{MODULE}/{business}"
        admin = await super_admin(env)
        valid = {"price": '"1.50"', "rate": "2.5", "ratio": "3.5"}

        def body(**changes: str | None) -> str:
            members = {**valid, **changes}
            return "{" + ",".join(f'"{k}":{v}' for k, v in members.items() if v is not None) + "}"

        not_null = {"price": "价格不能为空", "rate": "比率不能为空", "ratio": "系数不能为空"}
        for field, message in not_null.items():
            # 两个空格：37e1a72 复核实测 Java MVC 400、生成模块 500（当时请求按 str 校验后才转换）
            for value in (None, "null", '""', '" "', '"  "', '"\\t"', '"null"', '" null "'):
                _, result = await _call(admin, "POST", base + "/create", body(**{field: value}))
                assert (result["code"], result["msg"]) == (400, "请求参数不正确:" + message), (field, value)
        for value, message in (('"abc"', "abc"), ('" abc "', "abc"), ('"NULL"', "NULL"), ("true", "price")):
            _, result = await _call(admin, "POST", base + "/create", body(price=value))
            assert (result["code"], result["msg"]) == (400, "请求参数类型错误:" + message), value
        # Jackson 不认小数点后直接接指数；new BigDecimal 的指数与小数位数越界（6c13052 复核，fixtures 实跑）
        for field in ("price", "rate", "ratio"):
            _, result = await _call(admin, "POST", base + "/create", body(**{field: '"1.e5"'}))
            assert (result["code"], result["msg"]) == (400, "请求参数类型错误:1.e5"), field
        for value in ("1e2147483648", "1e-2147483648"):
            _, result = await _call(admin, "POST", base + "/create", body(price=f'"{value}"'))
            assert (result["code"], result["msg"]) == (400, "请求参数类型错误:" + value), value
        # 超出 decimal(10, 2)：Java 经 Connector/J、pgjdbc 写库报 MysqlDataTruncation、numeric field overflow，
        # 按系统异常
        for value in ('"1e39"', '"100000000"'):
            _, result = await _call(admin, "POST", base + "/create", body(price=value))
            assert (result["code"], result["msg"]) == (500, "系统异常"), value
        assert await env.sql(f"SELECT COUNT(*) FROM {table_name}") == [(0,)]
        # 多出的小数位由库四舍五入（Java 同样把 BigDecimal 原值交给驱动：0.015 存成 0.02，-0.005 存成 -0.01）
        for value, stored in (('"0.015"', "0.02"), ('"-0.005"', "-0.01"), ('"1e-400"', "0.00")):
            _, rounded_id = await _ok(admin, "POST", base + "/create", body(price=value))
            rows = await env.sql(f"SELECT price FROM {table_name} WHERE id = :id", id=rounded_id)
            assert [Decimal(str(row[0])) for row in rows] == [Decimal(stored)], value
            await _ok(admin, "DELETE", base + "/delete", id=rounded_id)
        assert await env.sql(f"SELECT COUNT(*) FROM {table_name}") == [(0,)]

        _, row_id = await _ok(admin, "POST", base + "/create", body(price='" 1.50 "', rate='"1e1"', ratio="2.5"))
        rows = await env.sql(f"SELECT price, rate, ratio FROM {table_name} WHERE id = :id", id=row_id)
        assert [(Decimal(str(a)), float(b), float(c)) for a, b, c in rows] == [(Decimal("1.50"), 10.0, 2.5)]
        _, result = await _call(admin, "PUT", base + "/update", body(id=str(row_id), price='""'))
        assert (result["code"], result["msg"]) == (400, "请求参数不正确:价格不能为空")
        await _ok(admin, "PUT", base + "/update", body(id=str(row_id), price="12.30"))
        assert await env.sql(f"SELECT price FROM {table_name} WHERE id = :id", id=row_id) == [(Decimal("12.30"),)]
    finally:
        await _drop_table(env, table_name)


# 请求体时刻与 Double、Float 写库读回：(说明, stamp, rate, ratio 的 JSON 写法, MySQL 结果, PostgreSQL 结果)。结果为
# None 表示系统异常、不写库（PUT 时原行不变），否则为读库的 (stamp, rate, ratio, ratio_d) 与详情响应里的数值片段。
# 期望值是固定 Java 9be291b8 生成的同构 VO（LocalDateTime、Double、Float）经芋道 Jackson、全局异常处理与 JDBC
# （Connector/J 9.7.0、pgjdbc 42.7.14）两库实跑的结果（python/AGENTS.md 第 13 节）。ratio_d 是 double 列、Java 类型
# 为 Float（Java 用 setFloat 写）。
_Row = tuple[datetime, float, float, float, str]
_NOON = datetime(2025, 2, 3, 12, 0)
_NEXT_DAY = datetime(2025, 2, 4)
_PLAIN = '"rate":2.5,"ratio":3.5,"ratioD":3.5'
_FLOAT_TENTH = 0.10000000149011612  # 0.1 舍入到单精度
_FLOAT_PRECISE = 0.12345679104328156  # 0.123456789 舍入到单精度
_NUMBER_CASES: list[tuple[str, str, str, str, _Row | None, _Row | None]] = [
    (
        "原样",
        '"2025-02-03T12:34:56.123456"',
        "2.5",
        "3.5",
        *[(datetime(2025, 2, 3, 12, 34, 56, 123456), 2.5, 3.5, 3.5, _PLAIN)] * 2,
    ),
    (
        "第 7 位为 5 进位",
        '"2025-02-03T12:34:56.1234565"',
        "2.5",
        "3.5",
        *[(datetime(2025, 2, 3, 12, 34, 56, 123457), 2.5, 3.5, 3.5, _PLAIN)] * 2,
    ),
    (
        "第 7 位为 4 舍去",
        '"2025-02-03T23:59:59.9999994"',
        "2.5",
        "3.5",
        *[(datetime(2025, 2, 3, 23, 59, 59, 999999), 2.5, 3.5, 3.5, _PLAIN)] * 2,
    ),
    ("跨午夜", '"2025-02-03T23:59:59.999999500"', "2.5", "3.5", *[(_NEXT_DAY, 2.5, 3.5, 3.5, _PLAIN)] * 2),
    (
        "带 Z 换到服务时区后跨午夜",
        '"2025-02-03T15:59:59.9999995Z"',
        "2.5",
        "3.5",
        *[(_NEXT_DAY, 2.5, 3.5, 3.5, _PLAIN)] * 2,
    ),
    (
        "小数点后没有数字",
        '"2025-02-03T12:34:56."',
        "2.5",
        "3.5",
        *[(datetime(2025, 2, 3, 12, 34, 56), 2.5, 3.5, 3.5, _PLAIN)] * 2,
    ),
    ("小写 t", '"2025-02-03t12:34:56"', "2.5", "3.5", None, None),
    (
        "先换到上海时区再进位，年份仍为 9999",
        '"9999-12-31T23:59:59.9999995+09:00"',
        "2.5",
        "3.5",
        *[(datetime(9999, 12, 31, 23), 2.5, 3.5, 3.5, _PLAIN)] * 2,
    ),
    # Java 进到 10000 年：MySQL 22001；PostgreSQL 存成 +10000-01-01T00:00、成功，Python 表示不了，按系统异常（已知差异）
    ("进位到 10000 年", '"9999-12-31T23:59:59.9999995"', "2.5", "3.5", None, None),
    (
        "Float 上溢",
        '"2025-02-03T12:00:00"',
        "2.5",
        "3.4028236e38",
        None,
        (_NOON, 2.5, math.inf, math.inf, '"ratio":"Infinity","ratioD":"Infinity"'),
    ),
    (
        "Double 上溢",
        '"2025-02-03T12:00:00"',
        "1.8e308",
        "3.5",
        None,
        (_NOON, math.inf, 3.5, 3.5, '"rate":"Infinity","ratio":3.5'),
    ),
    ("NaN", '"2025-02-03T12:00:00"', '"NaN"', "3.5", None, (_NOON, math.nan, 3.5, 3.5, '"rate":"NaN","ratio":3.5')),
    (
        "INF",
        '"2025-02-03T12:00:00"',
        '"INF"',
        "3.5",
        None,
        (_NOON, math.inf, 3.5, 3.5, '"rate":"Infinity","ratio":3.5'),
    ),
    (
        "-Infinity",
        '"2025-02-03T12:00:00"',
        '"-Infinity"',
        "3.5",
        None,
        (_NOON, -math.inf, 3.5, 3.5, '"rate":"-Infinity"'),
    ),
    # 修订前 MySQL 写成 1e65 且成功
    ("1e100", '"2025-02-03T12:00:00"', "1e100", "3.5", *[(_NOON, 1e100, 3.5, 3.5, '"rate":1.0E100,"ratio":3.5')] * 2),
    (
        "1.5e-35",
        '"2025-02-03T12:00:00"',
        "1.5e-35",
        "3.5",
        *[(_NOON, 1.5e-35, 3.5, 3.5, '"rate":1.5E-35,"ratio":3.5')] * 2,
    ),
    (
        "Float 最小正数",
        '"2025-02-03T12:00:00"',
        "2.5",
        "1.4e-45",
        (_NOON, 2.5, 1.4013e-45, 1.4e-45, '"ratio":1.4E-45,"ratioD":1.4E-45'),
        (_NOON, 2.5, 2.0**-149, 2.0**-149, '"ratio":1.4E-45,"ratioD":1.4E-45'),
    ),
    (
        "Float 0.1",
        '"2025-02-03T12:00:00"',
        "2.5",
        "0.1",
        (_NOON, 2.5, 0.1, 0.1, '"ratio":0.1,"ratioD":0.1'),
        (_NOON, 2.5, _FLOAT_TENTH, _FLOAT_TENTH, '"ratio":0.1,"ratioD":0.1'),
    ),
    (
        "Float 0.123456789",
        '"2025-02-03T12:00:00"',
        "2.5",
        "0.123456789",
        (_NOON, 2.5, 0.123457, 0.12345679, '"ratio":0.123457,"ratioD":0.12345679'),
        (_NOON, 2.5, _FLOAT_PRECISE, _FLOAT_PRECISE, '"ratio":0.12345679,"ratioD":0.12345679'),
    ),
]


async def test_generated_timestamp_rounding_and_float_bounds_over_http(env: Env, generated_root: Path) -> None:
    """生成接口的 LocalDateTime、Double、Float 写库（ab7c424 独立复核：修订前请求体的纳秒被截断、跨午夜的半微秒写成
    前一天，MySQL 的 Double 1.8e308、1e100 静默写成 1e65 且成功，Float 不舍入到单精度）。每种写法经 POST 新增与 PUT
    修改各一次，读库与详情响应逐项对照 `_NUMBER_CASES` 里 Java 的实跑结果。"""
    pg = env.db.kind == POSTGRESQL
    table_name = "pyrun_num_" + secrets.token_hex(4)
    business = "num" + secrets.token_hex(3)
    double, single, stamp = ("double precision", "real", "timestamp(6)") if pg else ("double", "float", "datetime(6)")
    columns = [("stamp", stamp, stamp, "时刻"), ("rate", double, double, "双精度"), ("ratio", single, single, "单精度")]
    await _create_table(env, table_name, "id", [*columns, ("ratio_d", double, double, "单精度写双精度列")])
    try:
        floats = {"ratio": {"java_type": "Float"}, "ratio_d": {"java_type": "Float"}}
        _, files = await _generate(env, generated_root, table_name, business, floats)
        schemas = files[f"python/app/{MODULE}/{business}/schemas.py"]
        assert "rate: Annotated[float | None, JavaDouble] = None" in schemas
        assert "ratio_d: Annotated[float | None, JavaFloat] = None" in schemas
        admin = await super_admin(env)
        base = f"/{MODULE}/{business}"
        select_row = f"SELECT stamp, rate, ratio, ratio_d FROM {table_name} WHERE id = :id"
        seed = '{"stamp":"2001-01-01T00:00:00","rate":1,"ratio":1,"ratioD":1}'
        seeded = [repr(value) for value in (datetime(2001, 1, 1), 1.0, 1.0, 1.0)]
        requests = 0
        for name, stamp_json, rate, ratio, on_mysql, on_pg in _NUMBER_CASES:
            want = on_pg if pg else on_mysql
            fields = f'"stamp":{stamp_json},"rate":{rate},"ratio":{ratio},"ratioD":{ratio}'
            for method in ("POST", "PUT"):
                if method == "POST":
                    [(before,)] = await env.sql(f"SELECT COUNT(*) FROM {table_name}")
                    _, result = await _call(admin, "POST", base + "/create", "{" + fields + "}")
                    row_id = result["data"] if result["code"] == 0 else None
                else:
                    _, row_id = await _ok(admin, "POST", base + "/create", seed)
                    _, result = await _call(admin, "PUT", base + "/update", f'{{"id":{row_id},{fields}}}')
                requests += 1
                if want is None:
                    assert (result["code"], result["msg"]) == (500, "系统异常"), (name, method)
                    if method == "POST":
                        assert await env.sql(f"SELECT COUNT(*) FROM {table_name}") == [(before,)], name
                    else:
                        rows = await env.sql(select_row, id=row_id)
                        assert [[repr(value) for value in row] for row in rows] == [seeded], name
                    continue
                assert result["code"] == 0, (name, method, result)
                rows = await env.sql(select_row, id=row_id)
                assert [[repr(value) for value in row] for row in rows] == [[repr(v) for v in want[:4]]], (name, method)
                text, _ = await _ok(admin, "GET", base + "/get", id=row_id)
                assert want[4] in text, (name, method, text)
        assert requests == 2 * len(_NUMBER_CASES)
    finally:
        await _drop_table(env, table_name)


async def test_generated_upper_case_fixed_columns_over_http(env: Env, generated_root: Path) -> None:
    """MySQL 的大写、混合大小写固定列（TENANT_ID、Creator、CREATE_TIME、Updater、UPDATE_TIME、Deleted）与主键 ID：导入时
    javaField 按 MyBatis-Plus underlineToCamel 为标准写法、不进新增修改（同 Java），元数据经 HTTP 保存后生成；生成物照常
    写租户与创建人、跨租户看不到改不到删不到、逻辑删除写删除人。Java 的 TenantBaseDO 按 javaField 识别、SQL 里的
    tenant_id、deleted 在 MySQL 上命中这些列。修订前只认小写物理列，这张表的生成物不按租户过滤、删除是物理删除（源码与
    生成物导入核对，output/.../r17/repro.py）。PostgreSQL 的带引号大写列与 tenant_id 是不同的列，不在这里验收。"""
    if env.db.kind == POSTGRESQL:
        pytest.skip("MySQL 列名不分大小写；PostgreSQL 只认完全相同的列名（见单测）")
    table_name = "pyrun_up_" + secrets.token_hex(4)
    business = "up" + secrets.token_hex(3)
    await _create_table(
        env,
        table_name,
        "ID",
        [
            ("Name", "varchar(64) NOT NULL", "", "名字"),
            ("Creator", "varchar(64) DEFAULT ''", "", "创建者"),
            ("CREATE_TIME", "datetime NOT NULL DEFAULT CURRENT_TIMESTAMP", "", "创建时间"),
            ("Updater", "varchar(64) DEFAULT ''", "", "更新者"),
            ("UPDATE_TIME", "datetime NOT NULL DEFAULT CURRENT_TIMESTAMP", "", "更新时间"),
            ("Deleted", "bit(1) NOT NULL DEFAULT b'0'", "", "是否删除"),
            ("TENANT_ID", "bigint NOT NULL DEFAULT 0", "", "租户编号"),
        ],
    )
    try:
        admin, other = await super_admin(env), await super_admin(env)
        changes: dict[str, dict[str, Any]] = {
            "Name": {"listOperation": True, "listOperationCondition": "LIKE"},
            "TENANT_ID": {"listOperationResult": True},
            "Deleted": {"listOperationResult": True},
        }
        _, files, imported = await _save_and_generate(env, admin, generated_root, table_name, business, changes)
        fields = [(c["columnName"], c["javaField"], c["createOperation"]) for c in imported]
        assert fields == [
            ("ID", "id", False),
            ("Name", "name", True),
            ("Creator", "creator", False),
            ("CREATE_TIME", "createTime", False),
            ("Updater", "updater", False),
            ("UPDATE_TIME", "updateTime", False),
            ("Deleted", "deleted", False),
            ("TENANT_ID", "tenantId", False),
        ]
        models = files[f"python/app/{MODULE}/{business}/models.py"]
        assert 'Column("TENANT_ID", BigInteger, key="tenant_id"),' in models
        base = f"/{MODULE}/{business}"
        _, row_id = await _ok(admin, "POST", base + "/create", '{"name":"甲"}')
        _, other_id = await _ok(other, "POST", base + "/create", '{"name":"乙"}')
        assert await env.sql(f"SELECT ID, TENANT_ID, Creator FROM {table_name} ORDER BY ID") == [
            (row_id, admin.tenant_id, str(admin.user_id)),
            (other_id, other.tenant_id, str(other.user_id)),
        ]
        _, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert (data["name"], data["tenantId"], data["deleted"]) == ("甲", admin.tenant_id, False)
        assert isinstance(data["createTime"], int)
        # 跨租户：看不到、改不到、删不到
        _, data = await _ok(admin, "GET", base + "/get", id=other_id)
        assert data is None
        _, data = await _ok(admin, "GET", base + "/page", name="甲")
        assert [item["id"] for item in data["list"]] == [row_id]
        _, data = await _ok(admin, "GET", base + "/page", name="乙")
        assert data["total"] == 0
        _, result = await _call(admin, "PUT", base + "/update", f'{{"id":{other_id},"name":"改"}}')
        assert result["code"] != 0
        await _ok(admin, "PUT", base + "/update", f'{{"id":{row_id},"name":"丙"}}')
        await _ok(admin, "DELETE", base + "/delete-list", ids=f"{row_id},{other_id}")
        assert await env.sql(f"SELECT ID, Deleted + 0, Name, Updater FROM {table_name} ORDER BY ID") == [
            (row_id, 1, "丙", str(admin.user_id)),
            (other_id, 0, "乙", str(other.user_id)),
        ]
        _, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert data is None
        _, data = await _ok(other, "GET", base + "/get", id=other_id)
        assert data["name"] == "乙"
    finally:
        await _drop_table(env, table_name)


async def test_generated_attribute_collisions_over_http(env: Env, generated_root: Path) -> None:
    """生成属性归一化重名，元数据经 HTTP 保存后生成：业务主键表的普通 id 列、javaField 为 userName 与 user_name 的两列、
    javaField 改成 deleted 的 del_flag、creator 改成与 updater 相同的 updater、deleted 改成 removed。每一列都写库、
    读出与查询（重名或等于别的字段 JSON 名的 Python 属性加下划线后缀，JSON 名不变；只传 user_name 的修改不动
    userName 那一列）；租户与逻辑删除仍按物理列。修订前普通 id、user_name2、del_flag 被静默丢掉，creator 与 updater
    同时在 RespVO 里时生成的 schemas.py 编译失败、预览按系统异常；本轮第一版只加后缀时 userName 的属性 user_name 与
    另一字段的 JSON 名相同，两库实跑详情的 user_name 串成了 userName 的值。
    两个字段的 javaField 完全相同时 Java 生成的 RespVO 有重复字段、编译不过，这里两项都生成，响应里同名的键取后一项
    （updater 列的值）。deleted 的响应照 Java RespVO 的类型：MySQL 为 Boolean，PostgreSQL int2 为 Short（0）。"""
    table_name = "pyrun_col_" + secrets.token_hex(4)
    business = "col" + secrets.token_hex(3)
    await _create_table(
        env,
        table_name,
        "order_no",
        [
            ("id", "bigint NULL", "int8 NULL", "外部编号"),
            ("user_name", "varchar(64) NULL", "varchar(64) NULL", "用户名"),
            ("user_name2", "varchar(64) NULL", "varchar(64) NULL", "备用名"),
            ("del_flag", "bit(1) NULL", "boolean NULL", "删除标记"),
            *BASE,
        ],
    )
    try:
        admin, other = await super_admin(env), await super_admin(env)
        changes: dict[str, dict[str, Any]] = {
            "id": {"listOperation": True, "listOperationCondition": "="},
            "user_name": {"listOperation": True, "listOperationCondition": "LIKE"},
            "user_name2": {"javaField": "user_name", "listOperation": True, "listOperationCondition": "="},
            "del_flag": {"javaField": "deleted"},
            "creator": {"javaField": "updater", "listOperationResult": True},
            "updater": {"listOperationResult": True},
            "deleted": {"javaField": "removed", "listOperationResult": True},
        }
        _, files, _ = await _save_and_generate(env, admin, generated_root, table_name, business, changes)
        schemas = files[f"python/app/{MODULE}/{business}/schemas.py"]
        assert 'user_name_: Annotated[str | None, Field(alias="userName")] = None' in schemas
        assert 'user_name: Annotated[str | None, Field(alias="user_name")] = None' in schemas
        assert 'updater__: Annotated[str | None, Field(alias="updater")]' in schemas
        base = f"/{MODULE}/{business}"
        body = '{"id":77,"userName":"甲","user_name":"乙","deleted":true}'
        _, order_no = await _ok(admin, "POST", base + "/create", body)
        _, other_no = await _ok(other, "POST", base + "/create", '{"id":78,"userName":"丁"}')
        select = (
            f"SELECT order_no, id, user_name, user_name2, CASE WHEN del_flag THEN 1 ELSE 0 END, deleted + 0, tenant_id"
            f" FROM {table_name} ORDER BY order_no"
        )
        assert await env.sql(select) == [
            (order_no, 77, "甲", "乙", 1, 0, admin.tenant_id),
            (other_no, 78, "丁", None, 0, 0, other.tenant_id),
        ]
        _, data = await _ok(admin, "GET", base + "/get", id=order_no)
        assert {key: data[key] for key in ("orderNo", "id", "userName", "user_name", "deleted", "removed")} == {
            "orderNo": order_no,
            "id": 77,
            "userName": "甲",
            "user_name": "乙",
            "deleted": True,
            "removed": 0 if env.db.kind == POSTGRESQL else False,
        }
        assert type(data["removed"]) is (int if env.db.kind == POSTGRESQL else bool)
        assert data["updater"] == str(admin.user_id)
        # 两列写入时初始值相同，分不出读的是哪一列：改成不同的值后再读，响应里同名的键取后一项（updater 列）
        # （评审 R1-GLM-05）
        await env.sql(f"UPDATE {table_name} SET creator = 'c-x', updater = 'u-y' WHERE order_no = {int(order_no)}")
        _, data = await _ok(admin, "GET", base + "/get", id=order_no)
        assert data["updater"] == "u-y"
        for params, total in (({"id": 77}, 1), ({"id": 78}, 0), ({"user_name": "乙"}, 1), ({"user_name": "甲"}, 0)):
            _, data = await _ok(admin, "GET", base + "/page", **params)
            assert data["total"] == total, params
        _, data = await _ok(admin, "GET", base + "/page", userName="甲")
        assert [item["orderNo"] for item in data["list"]] == [order_no]
        await _ok(admin, "PUT", base + "/update", f'{{"orderNo":{order_no},"user_name":"丙"}}')
        _, data = await _ok(admin, "GET", base + "/get", id=order_no)
        assert (data["userName"], data["user_name"], data["id"]) == ("甲", "丙", 77)
        _, data = await _ok(admin, "GET", base + "/get", id=other_no)
        assert data is None
        await _ok(admin, "DELETE", base + "/delete", id=order_no)
        flags = f"SELECT deleted + 0, CASE WHEN del_flag THEN 1 ELSE 0 END FROM {table_name} WHERE order_no = :n"
        assert await env.sql(flags, n=order_no) == [(1, 1)]
        _, data = await _ok(admin, "GET", base + "/get", id=order_no)
        assert data is None
    finally:
        await _drop_table(env, table_name)


async def test_generated_nfkc_attribute_names_over_http(env: Env, generated_root: Path) -> None:
    """两个物理列 user_name、user_name2 经 HTTP 保存的 javaField 分别为 `ofﬁce`（U+FB01 连字）与 `office`：Python 按
    NFKC 归一化标识符，两者是同一个名字。生成的属性名按归一化后的写法判重（office 留给 JSON 名为 office 的字段，
    另一个为 office_、alias 保持 `ofﬁce`），两列各自写库、读出、查询与修改，不串值。修订前两库下载与生成都在编译
    schemas.py 时报 keyword argument repeated: office（03ec584 独立验收，系统异常）。"""
    table_name = "pyrun_nfkc_" + secrets.token_hex(4)
    business = "nfkc" + secrets.token_hex(3)
    await _create_table(
        env,
        table_name,
        "id",
        [
            ("user_name", "varchar(64) NULL", "varchar(64) NULL", "连字名"),
            ("user_name2", "varchar(64) NULL", "varchar(64) NULL", "普通名"),
        ],
    )
    try:
        admin = await super_admin(env)
        changes: dict[str, dict[str, Any]] = {
            "user_name": {"javaField": "ofﬁce", "listOperation": True, "listOperationCondition": "="},
            "user_name2": {"javaField": "office", "listOperation": True, "listOperationCondition": "="},
        }
        _, files, _ = await _save_and_generate(env, admin, generated_root, table_name, business, changes)
        for path, code in files.items():
            if path.endswith(".py"):
                compile(code, path, "exec")
        schemas = files[f"python/app/{MODULE}/{business}/schemas.py"]
        assert 'office_: Annotated[str | None, Field(alias="ofﬁce")] = None' in schemas
        assert "office: str | None = None" in schemas
        base = f"/{MODULE}/{business}"
        _, row_id = await _ok(admin, "POST", base + "/create", '{"ofﬁce":"连字","office":"普通"}')
        select = f"SELECT user_name, user_name2 FROM {table_name} WHERE id = :id"
        assert await env.sql(select, id=row_id) == [("连字", "普通")]
        text, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert (data["ofﬁce"], data["office"]) == ("连字", "普通"), text
        for params, total in (
            ({"ofﬁce": "连字"}, 1),
            ({"ofﬁce": "普通"}, 0),
            ({"office": "普通"}, 1),
            ({"office": "连字"}, 0),
        ):
            _, data = await _ok(admin, "GET", base + "/page", **params)
            assert data["total"] == total, params
        # 修改时两个 JSON 名各自写自己的列
        await _ok(admin, "PUT", base + "/update", f'{{"id":{row_id},"ofﬁce":"连字","office":"改过"}}')
        assert await env.sql(select, id=row_id) == [("连字", "改过")]
        await _ok(admin, "PUT", base + "/update", f'{{"id":{row_id},"ofﬁce":"连字二","office":"改过"}}')
        assert await env.sql(select, id=row_id) == [("连字二", "改过")]
    finally:
        await _drop_table(env, table_name)


async def test_generated_leading_underscore_attributes_over_http(env: Env, generated_root: Path) -> None:
    """javaField 为 `_1`、`$price`（合法的 Java 属性名）的两列与普通的 `ordinaryPrice`：生成的 Python 属性名不以下划线
    开头（field_1、price，alias 保持原 JSON 名，物理列不变），三列经真实 HTTP 创建、详情、修改都写库并原名输出。修订前
    两者生成为 `_1`、`_price`，Pydantic 当私有属性，03ec584 两库实际下载后创建返回 0、列为 NULL、详情没有这两个字段
    （bea278b 仍然如此）。"""
    table_name = "pyrun_lead_" + secrets.token_hex(4)
    business = "lead" + secrets.token_hex(3)
    await _create_table(
        env,
        table_name,
        "id",
        [
            ("c_one", "varchar(64) NULL", "varchar(64) NULL", "下划线数字"),
            ("c_dollar", "varchar(64) NULL", "varchar(64) NULL", "美元符"),
            ("ordinary_price", "varchar(64) NULL", "varchar(64) NULL", "普通"),
        ],
    )
    try:
        admin = await super_admin(env)
        changes: dict[str, dict[str, Any]] = {
            "c_one": {"javaField": "_1", "listOperation": True, "listOperationCondition": "="},
            "c_dollar": {"javaField": "$price", "listOperation": True, "listOperationCondition": "="},
        }
        _, files, _ = await _save_and_generate(env, admin, generated_root, table_name, business, changes)
        schemas = files[f"python/app/{MODULE}/{business}/schemas.py"]
        assert 'field_1: Annotated[str | None, Field(alias="_1")] = None' in schemas
        assert 'price: Annotated[str | None, Field(alias="$price")] = None' in schemas
        assert not re.search(r"^\s+_\w*:", schemas, re.MULTILINE), schemas
        base = f"/{MODULE}/{business}"
        select = f"SELECT c_one, c_dollar, ordinary_price FROM {table_name} WHERE id = :id"
        _, row_id = await _ok(admin, "POST", base + "/create", '{"_1":"一","$price":"9.9","ordinaryPrice":"普"}')
        assert await env.sql(select, id=row_id) == [("一", "9.9", "普")]
        text, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert (data["_1"], data["$price"], data["ordinaryPrice"]) == ("一", "9.9", "普"), text
        assert not {"field_1", "price", "_price"} & data.keys(), text
        for params, total in (({"_1": "一"}, 1), ({"_1": "二"}, 0), ({"$price": "9.9"}, 1), ({"$price": "1"}, 0)):
            _, data = await _ok(admin, "GET", base + "/page", **params)
            assert data["total"] == total, params
        await _ok(admin, "PUT", base + "/update", f'{{"id":{row_id},"_1":"二","$price":"1.5","ordinaryPrice":"通"}}')
        assert await env.sql(select, id=row_id) == [("二", "1.5", "通")]
        text, data = await _ok(admin, "GET", base + "/get", id=row_id)
        assert (data["_1"], data["$price"], data["ordinaryPrice"]) == ("二", "1.5", "通"), text
    finally:
        await _drop_table(env, table_name)


async def test_tree_and_vben2_over_http(env: Env, generated_root: Path) -> None:
    """按实际列编号保存树表，逐字节对照两套预览和下载，再挂载生成的树表验证写入和租户边界。"""
    business = "tree" + secrets.token_hex(3)
    table_name = "pyrun_" + business
    await _create_table(
        env,
        table_name,
        "id",
        [
            ("pid", "bigint NOT NULL", "int8 NOT NULL", "父编号"),
            ("title", "varchar(64) NOT NULL", "varchar(64) NOT NULL", "标题"),
            *BASE,
        ],
    )
    try:
        admin, other = await super_admin(env), await super_admin(env)
        [table_id] = await _codegen(env).create_codegen_list(1, "it", 0, [table_name])
        _, detail = await _ok(admin, "GET", "/infra/codegen/detail", tableId=table_id)
        table = detail["table"]
        table.update(
            moduleName=MODULE, businessName=business, parentMenuId=1, className="Pyrun" + business.capitalize()
        )
        columns = detail["columns"]
        ids = {c["columnName"]: c["id"] for c in columns}
        for front in (30, 20):
            table["frontType"] = front
            if front == 20:
                table.update(templateType=2, treeParentColumnId=ids["pid"], treeNameColumnId=ids["title"])
            await _ok(admin, "PUT", "/infra/codegen/update", json.dumps({"table": table, "columns": columns}))
            _, preview = await _ok(admin, "GET", "/infra/codegen/preview", tableId=table_id)
            headers = {"Authorization": "Bearer " + admin.token, "tenant-id": str(admin.tenant_id)}
            response = await env.client.get(
                "/admin-api/infra/codegen/download", params={"tableId": table_id}, headers=headers
            )
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                assert archive.namelist() == [file["filePath"] for file in preview]
                for file in preview:
                    assert archive.read(file["filePath"]) == file["code"].encode()
            if front == 30:
                assert any(file["filePath"].endswith("Modal.vue") for file in preview)
            else:
                assert any("handleTree(data, 'id', 'pid')" in file["code"] for file in preview)

        router, _ = await _mount(env, generated_root, table_id, business)
        base = f"/{MODULE}/{business}"
        assert len(router.API_ROUTES) == 6
        root_body = json.dumps({"pid": 0, "title": "甲"})
        _, root = await _ok(admin, "POST", base + "/create", root_body)
        child_body = json.dumps({"pid": root, "title": "甲"})
        _, child = await _ok(admin, "POST", base + "/create", child_body)
        _, rows = await _ok(admin, "GET", base + "/list")
        assert [row["id"] for row in rows] == [child, root]
        for actor, expected in ((admin, [child, root]), (other, [])):
            exported = await env.client.get(
                f"/admin-api{base}/export-excel",
                params={"pageSize": 1},
                headers={"Authorization": "Bearer " + actor.token, "tenant-id": str(actor.tenant_id)},
            )
            assert [record.long("编号") for record in read_excel(exported.content)] == expected
        assert (await _ok(other, "GET", base + "/list"))[1] == []
        for actor, method, body, error in [
            (other, "POST", child_body, "父级"),
            (admin, "POST", child_body, "已经存在该标题"),
            (admin, "PUT", json.dumps({"id": root, "pid": root, "title": "甲"}), "不能设置自己为父"),
            (admin, "PUT", json.dumps({"id": root, "pid": child, "title": "甲"}), "不能设置自己的子"),
        ]:
            _, result = await _call(actor, method, base + ("/update" if method == "PUT" else "/create"), body)
            assert result["code"] != 0 and result["msg"].startswith(error), result
        _, result = await _call(admin, "DELETE", base + "/delete", id=root)
        assert result["code"] != 0 and "无法删除" in result["msg"]
        await _ok(admin, "PUT", base + "/update", json.dumps({"id": child, "pid": 0, "title": "乙"}))
        await _ok(admin, "DELETE", base + "/delete", id=root)
        _, rows = await _ok(admin, "GET", base + "/list")
        assert [(row["pid"], row["title"]) for row in rows] == [(0, "乙")]
    finally:
        await _drop_table(env, table_name)
