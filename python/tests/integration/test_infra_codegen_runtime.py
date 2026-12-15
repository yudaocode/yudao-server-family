"""代码生成的生成物经真实 HTTP 运行（MySQL 与 PostgreSQL）：在本轮专用库建普通业务表，经 CodegenService 导入与生成，
把生成的包挂到 app 包下，按包说明登记路由与 API 日志元数据，再用超级管理员调用生成的六个接口。

- 业务主键 inventory_no、没有租户、审计与 deleted 列的表：新增（PostgreSQL 取 `<表名>_seq`）、详情、分页、修改、物理
  删除与批量删除；原生 DATE、TIME 的响应为 `[年,月,日]`、`[时,分,秒]`，DECIMAL 的 JSON 数字原文保留末尾零；日期区间、
  时间与日期时间的非区间比较、Decimal 与 Double 条件、空的 Decimal 条件忽略、字符串多选的 null 成员、以下划线开头的
  属性名；Vue3 页面的行主键用 inventoryNo；导出接口未生成。
- id 主键、带租户、审计与 deleted 列的表：DATE 相等、TIME 区间与日期时间相等的条件，跨租户不可见，逻辑删除写删除人。
- 同样的表在字段编辑里改了 tenant_id、deleted、create_time 的 Java 属性名：仍按物理列带租户条件、逻辑删除。
- 必填 DECIMAL、DOUBLE、FLOAT：缺省、null、空白（含两个空格）按「不能为空」，不写库。
"""

from __future__ import annotations

import importlib
import json
import secrets
import sys
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import app
from app.framework.apilog.routes import lookup_route, register_routes
from app.framework.db import POSTGRESQL
from app.framework.web.routing import RouteGroup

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
    router.register(routes, getattr(service, klass + "Service")(env.db))
    register_routes(router.API_ROUTES)
    env.app.include_router(routes.router)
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
        # API 日志元数据已登记；导出未生成：元数据与路由都没有 export-excel
        assert lookup_route("GET", f"/admin-api{base}/page") == router.API_ROUTES[f"GET /admin-api{base}/page"]
        assert lookup_route("GET", f"/admin-api{base}/export-excel") is None

        admin = await super_admin(env)
        exported = await env.client.get(
            f"/admin-api{base}/export-excel",
            headers={"Authorization": "Bearer " + admin.token, "tenant-id": str(admin.tenant_id)},
        )
        assert exported.status_code == 404 or exported.json()["code"] == 404, exported.text
        checked_at = datetime(2000, 1, 2, 3, 4, 5, tzinfo=SHANGHAI)
        millis = int(checked_at.timestamp() * 1000)
        body = (
            '{"name":"张三","birthday":"2000-01-02","alarm":"03:04:05","amount":12.30,"ratio":0.5,'
            f'"checkedAt":{millis},"tags":["a",null,"b"],"_secret":"s1"}}'
        )
        _, row_id = await _ok(admin, "POST", base + "/create", body)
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
            "deleted": {"java_field": "removed", "list_operation_result": True},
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
