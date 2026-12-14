"""代码生成引擎：sql/sql.sql 与 Vue3 的三个文件对照 Java 实跑的摘要；生成的 Python 后端代码过 ruff、ruff format、
mypy（strict），并导入后与同表字段核对（对应 Go 参照 engine_test.go 的 go vet）。

fixtures.json、golden.json 原样复制自 Go 参照 `go/internal/infra/codegen/testdata`（Java 9be291b8 CodegenEngine 实跑，
来源见 golden.json 的 source）。
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from app.infra.codegen import engine
from app.infra.codegen.engine_python import (
    BASE_COLUMNS,
    line_comment,
    py_comment,
    py_identifier,
    py_package_segment,
    py_str,
)
from app.infra.codegen.naming import to_underline_case

FIXTURES = Path(__file__).with_name("fixtures")
PYTHON = Path(__file__).resolve().parents[3]
_CAMEL = re.compile(r"(?<!^)([A-Z])")


def _snake(data: dict[str, Any]) -> dict[str, Any]:
    """夹具是 Java 的属性名，库里读出的行是列名。"""
    return {_CAMEL.sub(lambda m: "_" + m.group(1).lower(), key): value for key, value in data.items()}


def _load() -> list[dict[str, Any]]:
    fixtures = json.loads((FIXTURES / "fixtures.json").read_text(encoding="utf-8"))["cases"]
    golden = {
        item["case"]: item for item in json.loads((FIXTURES / "golden.json").read_text(encoding="utf-8"))["cases"]
    }
    assert len(fixtures) == len(golden) >= 50
    return [
        {
            "name": case["name"],
            "db_type": case.get("dbType") or "MYSQL",
            "table": _snake(case["table"]),
            "columns": [_snake(column) for column in case["columns"]],
            "error": golden[case["name"]].get("error", False),
            "files": golden[case["name"]].get("files", []),
        }
        for case in fixtures
    ]


CASES = _load()


def _column(position: int, name: str, java_type: str, **overrides: Any) -> dict[str, Any]:
    field = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), name)
    column = {
        "id": 900 + position,
        "table_id": 900,
        "column_name": name,
        "data_type": "VARCHAR",
        "column_comment": name + "说明",
        "nullable": True,
        "primary_key": False,
        "ordinal_position": position,
        "java_type": java_type,
        "java_field": field,
        "dict_type": "",
        "example": "",
        "create_operation": True,
        "update_operation": True,
        "list_operation": False,
        "list_operation_condition": "=",
        "list_operation_result": True,
        "html_type": "input",
    }
    return {**column, **overrides}


def _extra_case(name: str, base: tuple[str, ...], fields: dict[str, str] | None = None) -> dict[str, Any]:
    """夹具以外的 Python 用例（没有 Java 摘要）：业务主键 inventory_no、原生 DATE 与 TIME、BigDecimal、Double、各种
    时间条件、字符串多选、以下划线开头的属性名，BaseDO 与租户列只带 base 里的；fields 按列名改 Java 属性名（字段编辑
    里改名）。"""
    columns = [
        _column(1, "inventory_no", "Long", primary_key=True, nullable=False, create_operation=False),
        _column(2, "name", "String", nullable=False, list_operation=True, list_operation_condition="LIKE"),
        _column(3, "birthday", "LocalDate", list_operation=True, list_operation_condition="BETWEEN"),
        _column(4, "ship_day", "LocalDate", list_operation=True, list_operation_condition="="),
        _column(5, "alarm", "LocalTime", list_operation=True, list_operation_condition=">="),
        _column(6, "open_hours", "LocalTime", list_operation=True, list_operation_condition="BETWEEN"),
        _column(7, "checked_at", "LocalDateTime", list_operation=True, list_operation_condition="<="),
        _column(8, "amount", "BigDecimal", list_operation=True, list_operation_condition=">="),
        _column(9, "ratio", "Double", list_operation=True, list_operation_condition="="),
        _column(10, "weight", "Float", list_operation=True, list_operation_condition="!="),
        _column(11, "tags", "String", html_type="checkbox", list_operation=True),
        _column(12, "_secret", "String", java_field="_secret"),
        _column(13, "secret", "String"),
    ]
    types = {"tenant_id": "Long", "creator": "String", "create_time": "LocalDateTime", "updater": "String"}
    types |= {"update_time": "LocalDateTime", "deleted": "Boolean"}
    for index, column_name in enumerate(base):
        overrides: dict[str, Any] = {"create_operation": False, "list_operation": column_name == "tenant_id"}
        if fields and column_name in fields:
            overrides["java_field"] = fields[column_name]
        columns.append(_column(20 + index, column_name, types[column_name], **overrides))
    table = {**CASES[0]["table"], "id": 900, "table_name": "py_" + name, "module_name": "pyextra"}
    table |= {"business_name": name, "class_name": "Pyextra" + name.capitalize(), "class_comment": "库存" + name}
    return {"name": "python-" + name, "db_type": "MYSQL", "table": table, "columns": columns, "error": False}


EXTRA_CASES = [
    _extra_case("bare", ()),
    _extra_case("half", ("tenant_id", "deleted")),
    _extra_case("full", BASE_COLUMNS),
    # 字段编辑里改了固定列的 Java 属性名：租户条件、逻辑删除与审计写入仍按物理列
    _extra_case(
        "renamed",
        BASE_COLUMNS,
        {"tenant_id": "tenantNo", "deleted": "removed", "create_time": "createdAt", "creator": "_creator"},
    ),
]


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_execute_matches_java(case: dict[str, Any]) -> None:
    if case["error"]:
        with pytest.raises(engine.TemplateError):
            engine.execute(case["db_type"], case["table"], case["columns"])
        return
    files = engine.execute(case["db_type"], case["table"], case["columns"])
    got = [
        [file.path, hashlib.sha256(file.code.encode()).hexdigest()]
        for file in files
        if file.path == "sql/sql.sql" or file.path.startswith("yudao-ui-")
    ]
    assert got == case["files"]
    module, business = case["table"]["module_name"], case["table"]["business_name"]
    names = ["__init__", "models", "error_code", "schemas", "repository", "service", "router"]
    assert [file.path for file in files[:7]] == [f"python/app/{module}/{business}/{name}.py" for name in names]


def test_unsupported_templates() -> None:
    base = CASES[0]
    for front_type, template_type in ((10, 1), (30, 1), (40, 1), (20, 2), (20, 10), (20, 11), (20, 12)):
        table = {**base["table"], "front_type": front_type, "template_type": template_type}
        with pytest.raises(engine.UnsupportedTemplateError):
            engine.execute("MYSQL", table, base["columns"])


def test_gobble_directive_lines() -> None:
    source = "a\n  <% if x %>\n  b\n<% endif %>  \n  <%# 注释 #%>\n <%= y %>\n<% set v = 1 %><% for z in w %>\n"
    want = "a\n<% if x %>  b\n<% endif %><%# 注释 #%> <%= y %>\n<% set v = 1 %><% for z in w %>"
    assert engine.gobble_directive_lines(source) == want


def test_python_literals() -> None:
    assert py_str('a"b') == "'a\"b'"
    assert py_str("a'b\\\n\x01\ud800") == '"a\'b\\\\\\n\\x01\\ud800"'
    assert eval(py_str("x\u2028y\U0001f600")) == "x\u2028y\U0001f600"
    assert py_comment(' a"\\\r\nb\ud800 ') == "a＂＼ b?"
    assert line_comment("  ") == ""
    assert py_identifier("class") == "class_"
    assert py_identifier("1a-b") == "_1a_b"
    assert py_identifier("json", reserved=frozenset({"json"})) == "json_"


def test_python_package_segments() -> None:
    """模块名是 Python 关键字、业务名为空时，Python 包路径与导入都用合法化后的名字（前端路径同 Java 不变）。"""
    assert py_package_segment("class", "x") == "class_"
    assert py_package_segment("", "demo") == "demo"
    assert py_package_segment("type", "x") == "type"
    case = EXTRA_CASES[0]
    files = engine.execute("MYSQL", {**case["table"], "module_name": "import", "business_name": ""}, case["columns"])
    python = {file.path: file.code for file in files if file.path.startswith("python/")}
    assert {str(Path(path).parent) for path in python} == {"python/app/import_/pyextra_bare"}
    assert (
        "from app.import_.pyextra_bare.models import table" in python["python/app/import_/pyextra_bare/repository.py"]
    )
    assert any(file.path == "yudao-ui-admin-vue3/src/views/import//index.vue" for file in files)


def test_python_business_key_and_types() -> None:
    """业务主键、原生 DATE 与 TIME、以下划线开头的属性名、没有租户与审计列的表。"""
    files = {
        file.path: file.code for file in engine.execute("MYSQL", EXTRA_CASES[0]["table"], EXTRA_CASES[0]["columns"])
    }
    root = "python/app/pyextra/bare/"
    models, schemas, repository = files[root + "models.py"], files[root + "schemas.py"], files[root + "repository.py"]
    assert 'Column("birthday", Date)' in models and 'Column("alarm", Time)' in models
    assert '"tenant_id"' not in models + repository and '"creator"' not in models
    assert "scope.where" not in repository and "not_deleted" not in repository
    assert "insert_returning_id(session, insert(table).values(row), pk=_PK.name)" in repository
    assert "delete(table).where(*_scope(scope), _PK.in_(list(ids)))" in repository
    assert "birthday: Annotated[date | None, LocalDate] = None" in schemas
    assert "alarm: Annotated[time | None, LocalTime] = None" in schemas
    assert "tags: Annotated[list[str | None] | None, NullableStringList] = None" in schemas
    assert 'secret_: Annotated[str | None, Field(alias="_secret")] = None' in schemas
    assert "amount: Decimal | None" in schemas and "ratio: float | None" in schemas
    # 请求在绑定时转成 Decimal（同 Jackson，空白为 null 后再校验 @NotNull），不再到 service 里转换
    assert "amount: Annotated[Decimal | None, JavaDecimal] = None" in schemas
    assert "weight: Annotated[Decimal | None, JavaDecimal] = None" in schemas
    assert not any("decimal_of" in code for code in files.values())
    router = files[root + "router.py"]
    assert 'birthday=binder.date_range("birthday")' in router
    assert 'checked_at=binder.local_date_time("checkedAt")' in router
    assert 'alarm=binder.local_time("alarm")' in router and "open_hours=binder.local_time_range(" in router
    assert 'amount=binder.decimal("amount")' in router
    assert 'weight=binder.double("weight", "java.lang.Float")' in router
    vue = files["yudao-ui-admin-vue3/src/views/pyextra/bare/index.vue"]
    assert 'row-key="inventoryNo"' in vue and "item.inventoryNo!" in vue


def test_python_renamed_base_fields_keep_tenant_and_soft_delete() -> None:
    """字段编辑里改了 tenant_id、deleted、create_time、creator 的 Java 属性名：固定列仍按物理列识别，查询与修改、删除
    带租户条件，删除是逻辑删除并补审计列，新增写租户；改过的属性名只体现在 VO 的 JSON 名（以下划线开头的仍带别名）。
    修订前按属性名判定，这张表生成的 repository 没有租户条件、删除是物理删除。"""
    case = EXTRA_CASES[3]
    files = {file.path: file.code for file in engine.execute("MYSQL", case["table"], case["columns"])}
    root = "python/app/pyextra/renamed/"
    models, schemas, repository = files[root + "models.py"], files[root + "schemas.py"], files[root + "repository.py"]
    assert models.count('Column("tenant_id", BigInteger)') == 1 and models.count('Column("deleted", Deleted())') == 1
    assert "return [scope.where(table), not_deleted(table)]" in repository
    assert 'row = {"deleted": 1, **_audit(now, operator, insert=False)}' in repository
    assert '"tenant_id": scope.insert_id()' in repository and "delete(table)" not in repository
    assert "tenant_no: int  #" in schemas and "removed: bool  #" in schemas
    assert "created_at: datetime | None  #" in schemas
    assert 'creator_: Annotated[str | None, Field(alias="_creator")]' in schemas
    assert 'tenant_no=row["tenant_id"],' in schemas and 'removed=row["deleted"],' in schemas
    # 改名的固定列不进 SaveReqVO（同标准属性名）
    save = schemas.partition("SaveReqVO(ReqModel):")[2].partition("class ")[0]
    assert "tenant_no" not in save and "removed" not in save
    assert 'tenant_no=binder.int64("tenantNo")' in files[root + "router.py"]


def _expected(case: dict[str, Any]) -> dict[str, Any]:
    """按同一张表的字段算出生成的代码应有的列、JSON 名与路由（BaseDO 与租户字段只在表里有同名列时生成；属性名重复的
    字段跳过，以下划线开头的属性名去掉前导下划线后重名时加下划线后缀）。"""
    table, columns = case["table"], case["columns"]
    primary = next((column for column in columns if column["primary_key"]), None)
    pk_column = primary["column_name"] if primary else "id"
    # 固定列按物理列名（不看可编辑的 Java 属性名）
    base = {c["column_name"] for c in columns if c is not primary and c["column_name"] in BASE_COLUMNS}
    base_columns = [name for name in BASE_COLUMNS if name in base]
    natural = {to_underline_case(c["java_field"]) for c in columns if not c["java_field"].startswith("_")}
    used = {"id", *base_columns}
    for column in columns:
        if column["column_name"] in base:
            attr = py_identifier(to_underline_case(column["java_field"]))
            used.add(py_identifier(attr.lstrip("_")) if column["java_field"].startswith("_") else attr)
    if primary is not None:
        used.add(to_underline_case(primary["java_field"]))
    model, save, resp = [], [primary["java_field"] if primary else "id"], []
    for column in columns:
        fixed = column["column_name"] in base or column is primary
        if not fixed:
            attr = py_identifier(to_underline_case(column["java_field"]))
            if column["java_field"].startswith("_"):
                attr = py_identifier(attr.lstrip("_"))
                while attr in used or attr in natural:
                    attr += "_"
            if attr in used:
                continue
            used.add(attr)
            model.append(column["column_name"])
            if column["create_operation"] or column["update_operation"]:
                save.append(column["java_field"])
        if column["list_operation_result"]:
            resp.append(column["java_field"])
    tenant = "tenant_id" in base
    return {
        "table": table["table_name"],
        "columns": [pk_column, *model, *base_columns],
        "save": save,
        "resp": resp,
        "admin": table["scene"] != 2,
        # [查询带租户条件, 查询带逻辑删除条件, 删除语句的类型, 删除带租户条件]
        "sql": [tenant, "deleted" in base, "Update" if "deleted" in base else "Delete", tenant],
    }


_CHECK = textwrap.dedent(
    """
    import asyncio, importlib, json, sys
    from datetime import datetime
    from sqlalchemy.dialects import mysql
    from app.framework.tenant import TenantScope
    from app.framework.web.request import field_types
    from app.framework.web.routing import RouteGroup

    class Capture:
        # 记下 repository 发出的语句，不连库

        def __init__(self):
            self.statements = []

        async def execute(self, statement, *args, **kwargs):
            self.statements.append(statement)

    def where(statement):
        return str(statement.compile(dialect=mysql.dialect())).partition("WHERE")[2]

    failures = []
    for item in json.loads(sys.stdin.read()):
        package, want = item["package"], item["want"]
        models = importlib.import_module(package + ".models")
        schemas = importlib.import_module(package + ".schemas")
        router = importlib.import_module(package + ".router")
        service = importlib.import_module(package + ".service")
        klass = item["klass"]
        save = getattr(schemas, klass + "SaveReqVO")
        resp = getattr(schemas, klass + "RespVO")
        got = {
            "table": models.table.name,
            "columns": list(models.table.c.keys()),
            "save": list(field_types(save)),
            "resp": [info.alias or name for name, info in resp.model_fields.items()],
        }
        row = {key: None for key in models.table.c.keys()}
        row.update({models.table.primary_key.columns.values()[0].name: 1})
        row.update({key: value for key, value in (("tenant_id", 1), ("deleted", False)) if key in row})
        resp.of(row)
        save.model_validate({})
        routes = RouteGroup()
        router.register(routes, getattr(service, klass + "Service")(None))
        got["routes"] = [
            [sorted(route.methods), route.path, (route.openapi_extra or {}).get("x-permissions")]
            for route in routes.router.routes
            if "HEAD" not in route.methods
        ]
        repository = importlib.import_module(package + ".repository")
        query = where(repository._select(TenantScope.of(7)))
        capture = Capture()
        asyncio.run(repository.delete_by_ids(capture, TenantScope.of(7), [1], datetime(2000, 1, 2), 9))
        [statement] = capture.statements
        got["sql"] = [
            "tenant_id = " in query,
            "deleted = " in query,
            type(statement).__name__,
            "tenant_id = " in where(statement),
        ]
        for key in ("table", "columns", "save", "resp", "routes", "sql"):
            if got[key] != want[key]:
                failures.append([item["case"], key, got[key], want[key]])
    print(json.dumps(failures, ensure_ascii=False))
    """
)


def test_generated_python_checks(tmp_path: Path) -> None:
    """每个夹具生成的 Python 后端放进临时的 app 包（其余子包链接到本仓库）：模块名换成同长度、排序位置不变的
    `首字母 + 序号`，避免与本仓库的包重名、各夹具互不覆盖，导入语句的排序与行宽不变。"""
    ruff, mypy = Path(sys.executable).with_name("ruff"), Path(sys.executable).with_name("mypy")
    if not ruff.exists() or not mypy.exists():
        pytest.skip("虚拟环境里没有 ruff 或 mypy")
    app = tmp_path / "app"
    app.mkdir()
    for entry in (PYTHON / "app").iterdir():
        if entry.name != "__pycache__":
            (app / entry.name).symlink_to(entry)
    checks, dirs = [], []
    for index, case in enumerate([*CASES, *EXTRA_CASES]):
        if case["error"]:
            continue
        table = case["table"]
        module, business = table["module_name"], table["business_name"]
        alias = module[0] + f"{index:0{len(module) - 1}d}"
        assert len(alias) == len(module) and (alias < "framework") == (module < "framework")
        target = app / alias / business
        target.mkdir(parents=True)
        (app / alias / "__init__.py").write_text("")
        files = engine.execute(case["db_type"], table, case["columns"])
        for file in files:
            if file.path.startswith("python/"):
                code = file.code.replace(f"app.{module}.{business}", f"app.{alias}.{business}")
                (target / Path(file.path).name).write_text(code, encoding="utf-8")
        ctx = engine.new_context(case["db_type"], table, case["columns"])
        assert ctx.py is not None
        want = _expected(case)
        admin = want.pop("admin")
        ops = [("POST", "create"), ("PUT", "update"), ("DELETE", "delete"), ("DELETE", "delete-list")]
        ops += [("GET", "get"), ("GET", "page")]
        permission = {"delete-list": "delete", "get": "query", "page": "query"}
        want["routes"] = [
            [
                [method],
                "/admin-api" + ctx.base_url + "/" + op,
                [f"{ctx.permission_prefix}:{permission.get(op, op)}"] if admin else None,
            ]
            for method, op in ops
        ]
        checks.append({"case": case["name"], "package": f"app.{alias}.{business}", "klass": ctx.py.klass, "want": want})
        dirs.append(app / alias)
    assert len(checks) >= 50

    config = str(PYTHON / "pyproject.toml")
    lint = subprocess.run(
        [ruff, "check", "--config", config, "--no-cache", "--ignore", "E501", *dirs], capture_output=True, text=True
    )
    assert lint.returncode == 0, lint.stdout
    fmt = subprocess.run(
        [ruff, "format", "--config", config, "--no-cache", "--check", *dirs], capture_output=True, text=True
    )
    assert fmt.returncode == 0, fmt.stdout + fmt.stderr
    packages = [arg for item in checks for arg in ("-p", item["package"])]
    typed = subprocess.run(
        [mypy, "--config-file", config, "--cache-dir", str(tmp_path / ".mypy_cache"), *packages],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert typed.returncode == 0, typed.stdout
    run = subprocess.run(
        [sys.executable, "-c", _CHECK],
        input=json.dumps(checks, ensure_ascii=False),
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == []
