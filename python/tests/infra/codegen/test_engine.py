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
from app.infra.codegen.builder import BASE_DO_FIELDS
from app.infra.codegen.engine_python import line_comment, py_comment, py_identifier, py_str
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


def _expected(case: dict[str, Any]) -> dict[str, Any]:
    """按同一张表的字段算出生成的代码应有的列、JSON 名与路由（BaseDO 与租户字段固定生成；属性名重复的字段跳过）。"""
    table, columns = case["table"], case["columns"]
    primary = next((column for column in columns if column["primary_key"]), None)
    pk_column = primary["column_name"] if primary else "id"
    used = {"id", "tenant_id", "creator", "create_time", "updater", "update_time", "deleted"}
    if primary is not None:
        used.add(to_underline_case(primary["java_field"]))
    model, save, resp = [], [primary["java_field"] if primary else "id"], []
    for column in columns:
        fixed = column["java_field"] in BASE_DO_FIELDS or column is primary
        if not fixed:
            attr = py_identifier(to_underline_case(column["java_field"]))
            if attr in used:
                continue
            used.add(attr)
            model.append(column["column_name"])
            if column["create_operation"] or column["update_operation"]:
                save.append(column["java_field"])
        if column["list_operation_result"]:
            resp.append(column["java_field"])
    return {
        "table": table["table_name"],
        "columns": [pk_column, *model, "tenant_id", "creator", "create_time", "updater", "update_time", "deleted"],
        "save": save,
        "resp": resp,
        "admin": table["scene"] != 2,
    }


_CHECK = textwrap.dedent(
    """
    import importlib, json, sys
    from app.framework.web.request import field_types
    from app.framework.web.routing import RouteGroup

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
        row.update({models.table.primary_key.columns.values()[0].name: 1, "tenant_id": 1, "deleted": False})
        resp.of(row)
        save.model_validate({})
        routes = RouteGroup()
        router.register(routes, getattr(service, klass + "Service")(None))
        got["routes"] = [
            [sorted(route.methods), route.path, (route.openapi_extra or {}).get("x-permissions")]
            for route in routes.router.routes
            if "HEAD" not in route.methods
        ]
        for key in ("table", "columns", "save", "resp", "routes"):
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
    for index, case in enumerate(CASES):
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
