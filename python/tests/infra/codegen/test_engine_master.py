"""主子表（MASTER_NORMAL 10、MASTER_ERP 11、MASTER_INNER 12）代码生成：sql/sql.sql 与 Vue3 Element Plus 文件对照 Java
实跑逐字节一致（SHA-256），Java 报错的夹具同样报错；生成的 Python 后端（子表写在主表的包里）可编译，并过 ruff、
ruff format、mypy（strict），导入后注册的接口与主表模板一致。

master-fixtures.json、master-golden.json 原样复制自 PHP 参照 `php/tests/fixtures/infra/codegen/`（d3cc53c）：前者由
fixtures.json 的单表用例拼出（规则见其 source，下面的 _expand 同 PHP CodegenEngineMasterTest::expand），后者是
Java 9be291b8 CodegenEngine 对展开后用例的实跑摘要（来源见其 source）。仓库里有 PHP 参照时 test_fixtures_match_php
核对两份副本未漂移。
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

FIXTURES = Path(__file__).with_name("fixtures")
PYTHON = Path(__file__).resolve().parents[3]
_CAMEL = re.compile(r"(?<!^)([A-Z])")
_SINGLE = {case["name"]: case for case in json.loads((FIXTURES / "fixtures.json").read_text(encoding="utf-8"))["cases"]}


def _snake(data: dict[str, Any]) -> dict[str, Any]:
    """夹具是 Java 的属性名，库里读出的行是列名（同 test_engine）。"""
    return {_CAMEL.sub(lambda m: "_" + m.group(1).lower(), key): value for key, value in data.items()}


def _table_of(
    case: dict[str, Any], template_type: int, class_name: str, table_id: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    table = {**_snake(case["table"]), "id": table_id, "template_type": template_type, "class_name": class_name}
    table["front_type"] = 20
    columns = [{**_snake(column), "table_id": table_id} for column in case["columns"]]
    return table, columns


def _expand(ref: dict[str, Any]) -> dict[str, Any]:
    """同 PHP CodegenEngineMasterTest::expand（生成 Java 基准时的展开规则）。"""
    master = _SINGLE[ref["master"]]
    table, columns = _table_of(master, ref["templateType"], master["table"]["className"], 9000)
    subs: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for index, sub_ref in enumerate(ref["subs"]):
        sub_table, sub_columns = _table_of(_SINGLE[sub_ref["case"]], 15, sub_ref["className"], 9100 + index)
        join = next(c for c in sub_columns if not c["primary_key"] and (c.get("java_field") or "") != "")
        sub_table |= {"master_table_id": 9000, "sub_join_column_id": join["id"], "sub_join_many": sub_ref["many"]}
        sub_table["parent_menu_id"] = table.get("parent_menu_id")
        subs.append((sub_table, sub_columns))
    blank = ref.get("blank")
    if blank:
        join_id = subs[0][0]["sub_join_column_id"]
        first = subs[0][1]
        for index, column in enumerate(first):
            if blank["pick"] == "join":
                hit = column["id"] == join_id
            else:
                hit = column["id"] != join_id and not column["primary_key"]
            if hit:
                first[index] = {**column, "java_field": "", **_snake(blank["flags"])}
                break
    return {
        "name": ref["name"],
        "table": table,
        "columns": columns,
        "sub_tables": [sub for sub, _ in subs],
        "sub_columns_list": [sub_columns for _, sub_columns in subs],
    }


def _load() -> list[dict[str, Any]]:
    refs = json.loads((FIXTURES / "master-fixtures.json").read_text(encoding="utf-8"))["cases"]
    golden = {
        item["case"]: item
        for item in json.loads((FIXTURES / "master-golden.json").read_text(encoding="utf-8"))["cases"]
    }
    assert len(refs) == len(golden) >= 50
    cases = []
    for ref in refs:
        case = _expand(ref)
        case["error"] = golden[ref["name"]].get("error", False)
        case["files"] = golden[ref["name"]].get("files", [])
        cases.append(case)
    return cases


CASES = _load()
_BY_NAME = {case["name"]: case for case in CASES}


def _execute(case: dict[str, Any]) -> list[engine.GenFile]:
    return engine.execute("MYSQL", case["table"], case["columns"], case["sub_tables"], case["sub_columns_list"])


def _files(name: str) -> dict[str, str]:
    return {file.path: file.code for file in _execute(_BY_NAME[name])}


def test_fixtures_match_php() -> None:
    """复制的夹具与 PHP 参照一致（单独检出 python 时跳过）。"""
    php = PYTHON.parent / "php" / "tests" / "fixtures" / "infra" / "codegen"
    if not php.is_dir():
        pytest.skip("没有 PHP 参照目录")
    for name in ("master-fixtures.json", "master-golden.json"):
        ours = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        assert ours == json.loads((php / name).read_text(encoding="utf-8")), name
    # 展开所用的单表用例也须与 PHP 的一致（Python 的 fixtures.json 复制自 Go 参照）
    theirs = {case["name"]: case for case in json.loads((php / "fixtures.json").read_text(encoding="utf-8"))["cases"]}
    refs = json.loads((FIXTURES / "master-fixtures.json").read_text(encoding="utf-8"))["cases"]
    used = {ref["master"] for ref in refs} | {sub["case"] for ref in refs for sub in ref["subs"]}
    for name in sorted(used):
        assert theirs[name] == _SINGLE[name], name


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_execute_matches_java(case: dict[str, Any]) -> None:
    if case["error"]:
        with pytest.raises(engine.TemplateError, match="Java 属性名为空"):
            _execute(case)
        return
    files = _execute(case)
    got = [
        [file.path, hashlib.sha256(file.code.encode()).hexdigest()]
        for file in files
        if file.path == "sql/sql.sql" or file.path.startswith("yudao-ui-")
    ]
    assert got == case["files"]
    # 文件顺序：Python 后端 7 个文件（子表写在主表的包里）、sql/sql.sql，其后同 Java
    ctx = engine.new_context("MYSQL", case["table"], case["columns"], case["sub_tables"], case["sub_columns_list"])
    assert ctx.py is not None and len(ctx.subs) == len(case["sub_tables"])
    names = ["__init__", "models", "error_code", "schemas", "repository", "service", "router"]
    root = f"python/app/{ctx.py.module_dir}/{ctx.py.business_dir}/"
    assert [file.path for file in files[:8]] == [*(f"{root}{name}.py" for name in names), "sql/sql.sql"]
    assert len(files) == 7 + len(got)
    for file in files[:7]:
        compile(file.code, file.path, "exec", dont_inherit=True)


def test_golden_totals() -> None:
    """同 PHP：2 个 Java 报错的用例，对照的文件不少于 250 个。"""
    assert sum(case["error"] for case in CASES) == 2
    assert sum(len(case["files"]) for case in CASES) >= 250


def test_normal_outline() -> None:
    """MASTER_NORMAL：子表随主表保存，按关联字段查询（一对多 list-by、一对一 get-by），没有子表的错误码。"""
    files = _files("master-normal")
    root = "python/app/infra/demo01contact/"
    vue = "yudao-ui-admin-vue3/src/views/infra/demo01contact/"
    assert [path for path in files if not path.startswith(root)] == [
        "sql/sql.sql",
        vue + "index.vue",
        vue + "Demo01ContactForm.vue",
        vue + "components/DemoCourseForm.vue",
        vue + "components/InfraDemoGradeForm.vue",
        "yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts",
    ]
    router = files[root + "router.py"]
    assert '"/infra/demo01-contact/demo-course/list-by-f0-id"' in router
    assert '"/infra/demo01-contact/infra-demo-grade/get-by-f0"' in router
    assert "async def _bind_save(request: Request)" in router
    assert "/demo-course/page" not in router
    schemas = files[root + "schemas.py"]
    assert "class DemoCourseSaveReqVO(" in schemas and "class InfraDemoGradeRespVO(" in schemas
    save = schemas.partition("class Demo01ContactSaveReqVO(")[2].partition("\nclass ")[0]
    assert "list[DemoCourseSaveReqVO | None] | None" in save and "InfraDemoGradeSaveReqVO | None" in save
    assert "FieldType.RAW" in save
    models = files[root + "models.py"]
    assert models.count(" = Table(") == 3
    assert "NOT_EXISTS" in files[root + "error_code.py"]
    assert "DEMO_COURSE_NOT_EXISTS" not in files[root + "error_code.py"]


def test_erp_outline() -> None:
    """MASTER_ERP：子表单独的分页、创建、更新、删除、批量删除、详情接口与错误码（一对一子表另有「已存在」）。"""
    files = _files("master-erp")
    root = "python/app/infra/demo01contact/"
    router = files[root + "router.py"]
    for op in ("page", "create", "update", "delete", "delete-list", "get"):
        assert f'"/infra/demo01-contact/demo-course/{op}"' in router, op
        assert f'"/infra/demo01-contact/infra-demo-grade/{op}"' in router, op
    assert "list-by-" not in router and "_bind_save" not in router
    errors = files[root + "error_code.py"]
    assert "DEMO_COURSE_NOT_EXISTS = " in errors and "DEMO_COURSE_EXISTS = " not in errors
    assert "INFRA_DEMO_GRADE_NOT_EXISTS = " in errors and "INFRA_DEMO_GRADE_EXISTS = " in errors
    save = files[root + "schemas.py"].partition("class Demo01ContactSaveReqVO(")[2].partition("\nclass ")[0]
    assert "DemoCourseSaveReqVO" not in save
    assert any(path.endswith("components/DemoCourseList.vue") for path in files)


def test_inner_vue_files() -> None:
    files = _files("master-inner")
    vue = "yudao-ui-admin-vue3/src/views/infra/demo01contact/"
    assert [path for path in files if path.startswith("yudao-ui-")] == [
        vue + "index.vue",
        vue + "Demo01ContactForm.vue",
        vue + "components/DemoCourseForm.vue",
        vue + "components/InfraDemoGradeForm.vue",
        vue + "components/DemoCourseList.vue",
        vue + "components/InfraDemoGradeList.vue",
        "yudao-ui-admin-vue3/src/api/infra/demo01contact/index.ts",
    ]


def _routes(ctx: engine.GenContext) -> list[list[Any]]:
    """主表的七个接口加子表接口（子表用主表的权限）；路径去掉 /admin-api 或 /app-api 前缀后比较。"""
    admin = ctx.table["scene"] != 2
    ops = [("POST", "create", "create"), ("PUT", "update", "update"), ("DELETE", "delete", "delete")]
    ops += [("DELETE", "delete-list", "delete"), ("GET", "get", "query"), ("GET", "page", "query")]
    want = [[method, ctx.base_url + "/" + op, perm] for method, op, perm in ops]
    want.append(["GET", ctx.base_url + "/export-excel", "export"])
    for sub in ctx.subs:
        if ctx.is_erp:
            want += [[method, sub.base_url + "/" + op, perm] for method, op, perm in ops]
        elif sub.many:
            want.append(["GET", sub.base_url + "/list-by-" + sub.join_strike_case, "query"])
        else:
            want.append(["GET", sub.base_url + "/get-by-" + sub.join_strike_case, "query"])
    return sorted([method, path, [f"{ctx.permission_prefix}:{perm}"] if admin else None] for method, path, perm in want)


_CHECK = textwrap.dedent(
    """
    import importlib, json, sys
    from app.framework.web.routing import RouteGroup

    failures = []
    for item in json.loads(sys.stdin.read()):
        package = item["package"]
        for name in ("models", "error_code", "schemas", "repository", "service"):
            importlib.import_module(package + "." + name)
        router = importlib.import_module(package + ".router")
        service = importlib.import_module(package + ".service")
        routes = RouteGroup()
        router.register(routes, getattr(service, item["klass"] + "Service")(None), None)
        for route in routes.router.routes:
            if not route.include_in_schema:
                continue
            extra = route.openapi_extra
            if route.path.endswith("/export-excel"):
                assert "responses" not in extra, route.path
            else:
                assert "application/json" in extra["responses"]["200"]["content"], route.path
            if route.methods & {"POST", "PUT"}:
                ref = extra["requestBody"]["content"]["application/json"]["schema"]["$ref"]
                assert ref.split("/")[-1] in routes.models, route.path
            else:
                query = {param["name"] for param in extra["parameters"] if param["in"] == "query"}
                if route.path.endswith(("/get", "/delete")):
                    assert query == {"id"}, route.path
                elif route.path.endswith("/delete-list"):
                    assert query == {"ids"}, route.path
                elif route.path.endswith(("/page", "/export-excel")):
                    assert {"pageNo", "pageSize"} <= query, route.path
                elif "-by-" in route.path.rsplit("/", 1)[-1]:
                    assert len(query) == 1, route.path
        got = sorted(
            [method, "/" + route.path.split("/", 2)[2], (route.openapi_extra or {}).get("x-permissions")]
            for route in routes.router.routes
            if "HEAD" not in route.methods
            for method in route.methods
        )
        if got != item["routes"]:
            failures.append([item["case"], got, item["routes"]])
        if len(router.API_ROUTES) != len(item["routes"]):
            failures.append([item["case"], "API_ROUTES", len(router.API_ROUTES)])
    print(json.dumps(failures, ensure_ascii=False))
    """
)


_SAVE = textwrap.dedent(
    """
    import asyncio, datetime, importlib, inspect, json, sys
    from app.framework.web.body import FieldType, iter_object

    item = json.loads(sys.stdin.read())
    service = importlib.import_module(item["package"] + ".service")
    bind_sub = getattr(importlib.import_module(item["package"] + ".router"), f"_bind_{item['sub']}_sub")
    calls, exits = [], []


    class Context:
        def __init__(self, name):
            self.name = name

        def begin(self):
            return Context("transaction")

        async def __aenter__(self):
            return self

        async def __aexit__(self, kind, error, trace):
            exits.append([self.name, kind and kind.__name__])


    class Database:
        def session(self):
            return Context("session")

        def now(self):
            return datetime.datetime(2026, 12, 22)


    class Request:
        def __getattr__(self, name):
            return None


    def stub(name):
        async def call(*args):
            calls.append([name, args[2]] if name.startswith("delete_") else name)
            return {"id": 1} if name == "select_by_id" else [{item["sub_pk"]: 5}] if "_list_" in name else None

        return call


    for name, function in inspect.getmembers(service.repository, inspect.iscoroutinefunction):
        setattr(service.repository, name, stub(name))
    target = getattr(service, item["klass"] + "Service")(Database())
    results = []
    for operation, value in item["requests"]:
        calls.clear()
        exits.clear()
        req = Request()
        setattr(req, item["pk"], 1)
        body = json.dumps({} if value == "missing" else {item["json"]: value}).encode()
        for _, member in iter_object(body, {item["json"]: FieldType.RAW}, datetime.timezone.utc):
            setattr(req, item["field"], bind_sub(member, datetime.timezone.utc))
        try:
            asyncio.run(getattr(target, operation + "_" + item["method"])(None, None, req))
            error = None
        except Exception as raised:
            error = [type(raised).__name__, str(raised)]
        results.append({"error": error, "calls": list(calls), "exits": list(exits)})
    print(json.dumps(results, ensure_ascii=False))
    """
)


_ONE = textwrap.dedent(
    """
    import asyncio, importlib, json, sys
    from sqlalchemy import true

    item = json.loads(sys.stdin.read())
    repository = importlib.import_module(item["package"] + ".repository")


    class Rows(list):
        def mappings(self):
            return self

        def first(self):
            return self[0] if self else None


    class Session:
        def __init__(self, count):
            self.rows = Rows({"id": index} for index in range(count))

        async def execute(self, stmt):
            return self.rows


    class Scope:
        def where(self, table):
            return true()


    results = []
    for count in range(3):
        try:
            select = getattr(repository, f"select_{item['sub']}_by_join")
            results.append(asyncio.run(select(Session(count), Scope(), 1)))
        except Exception as raised:
            results.append(type(raised).__name__)
    print(json.dumps(results))
    """
)


@pytest.mark.parametrize("name", ["master-normal", "master-inner", "master-erp"])
def test_one_to_one_sub_rejects_multiple_rows(name: str, tmp_path: Path) -> None:
    """按关联字段读取一对一子表（ERP 新增时的查重也用它）：有多条时同 Java selectOne 按系统异常，不任取一条。"""
    ctx = _install(_BY_NAME[name], tmp_path)
    single = next(sub for sub in ctx.subs if not sub.many)
    run = subprocess.run(
        [sys.executable, "-c", _ONE],
        input=json.dumps({"package": f"app.generated.{ctx.business_dir}", "sub": single.method}),
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [None, {"id": 0}, "TooManyResultsError"]


def _install(case: dict[str, Any], tmp_path: Path) -> Any:
    """把一个夹具生成的 Python 后端放进临时的 app 包 `app.generated.<业务目录>`，返回它的 Python 上下文。"""
    ctx = engine.new_context("MYSQL", case["table"], case["columns"], case["sub_tables"], case["sub_columns_list"])
    assert ctx.py is not None
    app = tmp_path / "app"
    app.mkdir()
    for entry in (PYTHON / "app").iterdir():
        if entry.name != "__pycache__":
            (app / entry.name).symlink_to(entry)
    target = app / "generated" / ctx.py.business_dir
    target.mkdir(parents=True)
    (app / "generated" / "__init__.py").write_text("")
    for file in _execute(case):
        if file.path.startswith("python/"):
            code = file.code.replace(f"app.{ctx.py.module_dir}.{ctx.py.business_dir}", f"app.generated.{target.name}")
            (target / Path(file.path).name).write_text(code, encoding="utf-8")
    return ctx.py


@pytest.mark.parametrize("name", ["master-normal", "master-inner"])
def test_save_sub_list_like_java(name: str, tmp_path: Path) -> None:
    """一对多子表的列表：更新时缺少或为 null、新增与更新时含 null 成员，同 Java 按系统异常，异常传出事务（主表的
    写入回滚），子表不写不删；更新时空列表删除全部旧行，新增时没有列表照常成功；一对一子表没有传时不改动。"""
    ctx = _install(_BY_NAME[name], tmp_path)
    many, single = ctx.subs
    assert many.many and not single.many
    item = {"package": f"app.generated.{ctx.business_dir}", "klass": ctx.klass, "method": ctx.method}
    requests = [
        ("update", "missing"),
        ("update", None),
        ("update", [None]),
        ("create", [None]),
        ("update", [{}, None]),
        ("create", [{}, None]),
        ("update", []),
        ("create", "missing"),
    ]
    sub = {"sub": many.method, "sub_pk": many.pk_column, "json": many.field_name, "field": many.field_attr}
    run = subprocess.run(
        [sys.executable, "-c", _SAVE],
        input=json.dumps({**item, **sub, "pk": ctx.pk_attr, "requests": requests}),
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert run.returncode == 0, run.stderr
    *failed, empty, created = json.loads(run.stdout)
    for result, (operation, value) in zip(failed, requests, strict=False):
        has_null = isinstance(value, list)
        message = "子表列表含有 null 成员" if has_null else "更新请求缺少子表列表"
        assert result["error"] == ["RuntimeError", message], (operation, value)
        assert result["exits"] == [["transaction", "RuntimeError"], ["session", "RuntimeError"]]
        master = ["insert_row"] if operation == "create" else ["select_by_id", "update_by_id"]
        listed = [f"select_{many.method}_list_by_join"] if operation == "update" and has_null else []
        # null 成员之前的有效行已经写了，随事务回滚；没有走到删除
        written = [f"insert_{many.method}_row"] if has_null and len(value) > 1 else []
        assert result["calls"] == master + listed + written, (operation, value)
    done = [["transaction", None], ["session", None]]
    assert empty == {
        "error": None,
        "calls": [
            "select_by_id",
            "update_by_id",
            f"select_{many.method}_list_by_join",
            [f"delete_{many.method}_by_ids", [5]],
        ],
        "exits": done,
    }
    assert created == {"error": None, "calls": ["insert_row"], "exits": done}


def test_generated_python_checks(tmp_path: Path) -> None:
    """每个主子表夹具生成的 Python 后端放进临时的 app 包（做法同 test_engine.test_generated_python_checks：模块名换成
    同长度、排序位置不变的别名），过 ruff、ruff format、mypy，再导入并注册接口核对路径与权限。"""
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
        ctx = engine.new_context("MYSQL", case["table"], case["columns"], case["sub_tables"], case["sub_columns_list"])
        assert ctx.py is not None
        module, business = ctx.py.module_dir, ctx.py.business_dir
        alias = module[0] + f"{index:0{len(module) - 1}d}"
        assert len(alias) == len(module) and (alias < "framework") == (module < "framework")
        target = app / alias / business
        target.mkdir(parents=True)
        (app / alias / "__init__.py").write_text("")
        for file in _execute(case):
            if file.path.startswith("python/"):
                code = file.code.replace(f"app.{module}.{business}", f"app.{alias}.{business}")
                (target / Path(file.path).name).write_text(code, encoding="utf-8")
        checks.append(
            {"case": case["name"], "package": f"app.{alias}.{business}", "klass": ctx.py.klass, "routes": _routes(ctx)}
        )
        dirs.append(app / alias)
    assert len(checks) >= 48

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
