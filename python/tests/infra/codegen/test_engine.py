"""代码生成引擎：sql/sql.sql 与 Vue3 Element Plus、Vben2 的前端文件对照 Java 实跑的摘要。
生成的 Python 后端代码过 ruff、ruff format、mypy（strict），导入后核对字段。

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
from app.infra.codegen.engine import BASE_COLUMNS, line_comment, py_comment, py_identifier, py_package_segment, py_str
from app.infra.codegen.meta import to_underline_case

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


def _extra_front_cases() -> list[dict[str, Any]]:
    golden = json.loads((FIXTURES / "vben2-golden.json").read_text(encoding="utf-8"))["cases"]
    base = {case["name"]: case for case in CASES}
    cases = []
    for item in golden:
        if item["case"] == "tree":
            case = base["one"]
            columns = list(case["columns"])
            columns.insert(
                2,
                {
                    **columns[1],
                    "id": 999,
                    "column_name": "parent_id",
                    "column_comment": "父编号",
                    "java_type": "Long",
                    "java_field": "parentId",
                    "list_operation_condition": "=",
                },
            )
            cases.append(
                {
                    **case,
                    "name": "tree",
                    "columns": columns,
                    "table": {
                        **case["table"],
                        "template_type": 2,
                        "tree_parent_column_id": 999,
                        "tree_name_column_id": 102,
                    },
                    "files": item["files"],
                }
            )
            continue
        case = base[item["case"]]
        cases.append(
            {
                **case,
                "name": "vben2-" + item["case"],
                "table": {**case["table"], "front_type": 30},
                "error": item.get("error", False),
                "files": item.get("files", []),
            }
        )
    return cases


FRONT_CASES = CASES + _extra_front_cases()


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


def _custom_case(name: str, db_type: str, columns: list[dict[str, Any]]) -> dict[str, Any]:
    table = {**CASES[0]["table"], "id": 900, "table_name": "py_" + name, "module_name": "pyextra"}
    table |= {"business_name": name, "class_name": "Pyextra" + name.capitalize(), "class_comment": "库存" + name}
    return {"name": "python-" + name, "db_type": db_type, "table": table, "columns": columns, "error": False}


def _fixed(position: int, name: str, java_type: str, java_field: str, **overrides: Any) -> dict[str, Any]:
    """固定列：同 CodegenBuilder 导入时的默认操作（不进新增、修改；只有 createTime 进列表结果）。"""
    defaults = {"create_operation": False, "update_operation": False, "list_operation": False}
    defaults["list_operation_result"] = java_field == "createTime"
    return _column(position, name, java_type, java_field=java_field, **{**defaults, **overrides})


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
    # MySQL 大写、混合大小写的固定列（MyBatis-Plus underlineToCamel 先整体转小写，javaField 为标准写法）
    _custom_case(
        "upper",
        "MYSQL",
        [
            _column(1, "ID", "Long", java_field="id", primary_key=True, nullable=False, create_operation=False),
            _column(2, "Name", "String", java_field="name", list_operation=True, list_operation_condition="LIKE"),
            _fixed(3, "TENANT_ID", "Long", "tenantId", list_operation=True, list_operation_result=True),
            _fixed(4, "Creator", "String", "creator"),
            _fixed(5, "CREATE_TIME", "LocalDateTime", "createTime"),
            _fixed(6, "Updater", "String", "updater"),
            _fixed(7, "UPDATE_TIME", "LocalDateTime", "updateTime"),
            _fixed(8, "Deleted", "Boolean", "deleted", list_operation=True, list_operation_result=True),
        ],
    ),
    # 生成属性重名：下划线写法相同的两个 javaField、改名后与主键或另一固定列相同、业务主键表的普通 id 列、
    # 普通列的 javaField 与固定列标准名相同
    _custom_case(
        "collide",
        "MYSQL",
        [
            _column(1, "order_no", "Long", primary_key=True, nullable=False, create_operation=False),
            _column(2, "id", "Long", list_operation=True),
            _column(3, "user_name", "String", list_operation=True, list_operation_condition="LIKE"),
            _column(4, "user_name2", "String", java_field="user_name", list_operation=True),
            _column(5, "del_flag", "Boolean", java_field="deleted"),
            _fixed(6, "tenant_id", "Long", "tenantId"),
            _fixed(7, "creator", "String", "updater", list_operation_result=True),
            _fixed(8, "updater", "String", "updater", list_operation_result=True),
            _fixed(9, "create_time", "LocalDateTime", "orderNo", list_operation_result=True),
            _fixed(10, "deleted", "Boolean", "removed", list_operation_result=True),
        ],
    ),
    # PostgreSQL：带引号的大写 TENANT_ID 是普通列；deleted（int2）导入为 Short，响应 0/1、查询按 Short 绑定
    _custom_case(
        "pgdeleted",
        "POSTGRE_SQL",
        [
            _column(1, "id", "Long", primary_key=True, nullable=False, create_operation=False),
            _column(2, "TENANT_ID", "Long", java_field="tenantId"),
            _fixed(3, "tenant_id", "Long", "tenantId"),
            _fixed(4, "deleted", "Short", "deleted", list_operation=True, list_operation_result=True),
        ],
    ),
]


@pytest.mark.parametrize("case", FRONT_CASES, ids=[case["name"] for case in FRONT_CASES])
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
    group = "app_routes" if case["table"]["scene"] == 2 else "routes"
    assert f"router.register({group}, " in files[0].code
    assert ", s.dicts)" in files[0].code
    module, business = case["table"]["module_name"], case["table"]["business_name"]
    names = ["__init__", "models", "error_code", "schemas", "repository", "service", "router"]
    assert [file.path for file in files[:7]] == [f"python/app/{module}/{business}/{name}.py" for name in names]


def test_tree_fields() -> None:
    case = next(item for item in FRONT_CASES if item["name"] == "tree")
    table = {**case["table"], "tree_name_column_id": 103}
    files = engine.execute("MYSQL", table, case["columns"])
    assert any("label: 'sex'" in file.code for file in files if file.path.endswith("Form.vue"))
    for field in ("tree_parent_column_id", "tree_name_column_id"):
        with pytest.raises(engine.TemplateError):
            engine.execute("MYSQL", {**table, field: None}, case["columns"])


def test_unsupported_templates() -> None:
    """其它前端与未知模板不支持；主子表的三种主表模板见 test_engine_master.py。"""
    base = CASES[0]
    for front_type, template_type in ((10, 1), (40, 1), (20, 99), (30, 99), (40, 11), (10, 12)):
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
    # 请求在绑定时转换（同 Jackson，空白为 null 后再校验 @NotNull），不再到 service 里转换：BigDecimal 为 Decimal，
    # Double、Float 为 float（Float 舍入到单精度）；表映射用同名列类型，不经 Decimal（MySQL 会把大数截成 1e65）
    assert "amount: Annotated[Decimal | None, JavaDecimal] = None" in schemas
    assert "ratio: Annotated[float | None, JavaDouble] = None" in schemas
    assert "weight: Annotated[float | None, JavaFloat] = None" in schemas
    assert 'Column("ratio", JavaDouble())' in models and 'Column("weight", JavaFloat())' in models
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


def _python_files(case: dict[str, Any]) -> dict[str, str]:
    files = engine.execute(case["db_type"], case["table"], case["columns"])
    root = f"python/app/pyextra/{case['table']['business_name']}/"
    return {file.path.removeprefix(root): file.code for file in files if file.path.startswith(root)}


def _class(code: str, name: str) -> str:
    return code.partition(f"class {name}")[2].partition("\nclass ")[0]


def test_python_mysql_upper_case_fixed_columns() -> None:
    """MySQL 的大写、混合大小写固定列：照常带租户条件、逻辑删除、审计写入与新增写租户；表映射写物理列名、以标准名作
    key，结果行按物理列名读。修订前只认小写列名，这张表按普通列生成，没有租户条件、删除是物理删除。"""
    files = _python_files(EXTRA_CASES[4])
    models, schemas, repository = files["models.py"], files["schemas.py"], files["repository.py"]
    assert 'Column("TENANT_ID", BigInteger, key="tenant_id"),' in models
    assert 'Column("Creator", String(64), key="creator"),' in models
    assert 'Column("Deleted", Deleted(), key="deleted"),' in models
    assert 'Column("Name", Text),' in models and 'Column("ID", BigInteger, primary_key=True),' in models
    assert "return [scope.where(table), not_deleted(table)]" in repository
    assert '"tenant_id": scope.insert_id()' in repository and 'row = {"deleted": 1,' in repository
    resp = _class(schemas, "UpperRespVO")
    assert 'tenant_id=row["TENANT_ID"],' in resp and 'deleted=row["Deleted"],' in resp
    assert "deleted: bool  #" in resp and "tenant_id: int  #" in resp
    router = files["router.py"]
    assert 'tenant_id=binder.int64("tenantId")' in router and 'deleted=binder.boolean("deleted")' in router
    assert 'eq_if_present(table.c["tenant_id"], req.tenant_id)' in repository
    assert 'eq_if_present(table.c["deleted"], req.deleted)' in repository
    # 同一张表按 PostgreSQL 生成时只认完全相同的列名：都是普通列
    pg = _python_files({**EXTRA_CASES[4], "db_type": "POSTGRE_SQL"})
    assert "scope.where" not in pg["repository.py"] and "delete(table)" in pg["repository.py"]


def test_python_oracle_fixed_columns() -> None:
    """Oracle 的列名默认全大写，读取表结构得到的就是 `TENANT_ID`、`DELETED`：同样要带租户条件与逻辑删除；混合大小写的
    `"Deleted"` 是另一列。"""
    case = {**EXTRA_CASES[4], "db_type": "ORACLE"}
    columns = [{**column, "column_name": column["column_name"].upper()} for column in case["columns"]]
    files = _python_files({**case, "columns": columns})
    assert 'Column("TENANT_ID", BigInteger, key="tenant_id"),' in files["models.py"]
    assert 'Column("DELETED", Deleted(), key="deleted"),' in files["models.py"]
    assert "return [scope.where(table), not_deleted(table)]" in files["repository.py"]
    assert '"tenant_id": scope.insert_id()' in files["repository.py"]
    mixed = _python_files(case)["repository.py"]
    assert "scope.where(table)" in mixed and "not_deleted(table)" not in mixed


def test_python_attribute_collisions_keep_every_column() -> None:
    """生成属性重名：每个字段都进表映射与对应的 VO，重名或等于别的字段 JSON 名的属性加下划线后缀、JSON 名由 alias 保持
    原 Java 属性名。修订前 user_name2、业务主键表的 id、javaField 为 deleted 的 del_flag 被静默丢掉；creator 改名为
    updater、create_time 改名为 orderNo 后在 RespVO 里与 updater、主键重复，生成的 schemas.py 编译失败（预览按系统
    异常）。"""
    files = _python_files(EXTRA_CASES[5])
    models, schemas = files["models.py"], files["schemas.py"]
    for name in ("id", "user_name", "user_name2", "del_flag"):
        assert f'Column("{name}", ' in models
    save = schemas.partition("SaveReqVO(ReqModel):")[2].partition("\nclass ")[0]
    assert "order_no: Annotated[int | None, Int64] = None" in save
    assert "    id: Annotated[int | None, Int64] = None" in save
    # userName 的属性让出 user_name（javaField 为 user_name 的字段的 JSON 名），否则 populate_by_name 会串值
    assert 'user_name_: Annotated[str | None, Field(alias="userName")] = None  # user_name说明' in save
    assert 'user_name: Annotated[str | None, Field(alias="user_name")] = None  # user_name2说明' in save
    assert "deleted: bool | None = None  # del_flag说明" in save
    resp = schemas.partition("RespVO(RespModel):")[2]
    # javaField 都是 updater：两项都生成、属性名都不等于 JSON 名
    assert 'updater_: Annotated[str | None, Field(alias="updater")]  # creator说明' in resp
    assert 'updater__: Annotated[str | None, Field(alias="updater")]  # updater说明' in resp
    assert 'order_no_: Annotated[datetime | None, Field(alias="orderNo")]  # create_time说明' in resp
    assert "removed: bool  # deleted说明" in resp and 'deleted=row["del_flag"],' in resp
    router = files["router.py"]
    assert 'user_name=binder.string("user_name")' in router and 'user_name_=binder.string("userName")' in router


def test_python_attribute_names_unique_after_nfkc() -> None:
    """Python 按 NFKC 归一化标识符：javaField 为 `ofﬁce`（U+FB01 连字）与 `office` 的两个字段在解析器眼里同名。生成
    的属性名按归一化后的写法判重，office 让给 JSON 名为 office 的字段，另一个加下划线后缀、alias 保持原 JSON 名，
    表映射仍写各自的物理列。修订前两库下载都在编译 schemas.py 时报 keyword argument repeated: office（系统异常）。"""
    case = _custom_case(
        "nfkc",
        "MYSQL",
        [
            _column(1, "id", "Long", primary_key=True, nullable=False, create_operation=False),
            _column(2, "user_name", "String", java_field="ofﬁce", list_operation=True),
            _column(3, "user_name2", "String", java_field="office", list_operation=True),
        ],
    )
    files = _python_files(case)
    for name, code in files.items():
        if name.endswith(".py"):
            compile(code, name, "exec")
    save = files["schemas.py"].partition("SaveReqVO(ReqModel):")[2].partition("\nclass ")[0]
    assert 'office_: Annotated[str | None, Field(alias="ofﬁce")] = None  # user_name说明' in save
    assert "office: str | None = None  # user_name2说明" in save
    assert 'Column("user_name", Text),' in files["models.py"] and 'Column("user_name2", Text),' in files["models.py"]
    assert 'office_=row["user_name"],' in files["schemas.py"] and 'office=row["user_name2"],' in files["schemas.py"]
    router = files["router.py"]
    assert 'office_=binder.string("ofﬁce")' in router and 'office=binder.string("office")' in router


def test_python_attribute_names_public(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_1`、`$price` 是合法的 Java 属性名，Python 属性名不能以下划线开头（Pydantic 当私有属性：不进 model_fields，
    保存返回成功但列为 NULL，详情缺字段）。去掉前导下划线，数字开头补 `field_`，与普通写法（`field_1`、`price`）及
    NFKC 等价写法（全角 `＿1` 归一化为 `_1`）重名时加下划线后缀；alias 与物理列保持原样。修订前 03ec584 的两库下载
    生成 `_price: Annotated[..., Field(alias="$price")]`，只出现在 __private_attributes__ 里。"""
    case = _custom_case(
        "underscore",
        "MYSQL",
        [
            _column(1, "id", "Long", primary_key=True, nullable=False, create_operation=False),
            _column(2, "c_one", "String", java_field="_1", list_operation=True),
            _column(3, "c_dollar", "String", java_field="$price", list_operation=True),
            _column(4, "ordinary_price", "String", list_operation=True),
            _column(5, "c_field", "String", java_field="field_1"),
            _column(6, "c_price", "String", java_field="price"),
            _column(7, "c_wide", "String", java_field="＿1"),
            _column(8, "c_blank", "String", java_field="__"),
        ],
    )
    files = _python_files(case)
    module = type(sys)("generated_underscore_schemas")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(compile(files["schemas.py"], "schemas.py", "exec"), module.__dict__)
    want = {
        "field_1_": "_1",
        "price_": "$price",
        "ordinary_price": "ordinaryPrice",
        "field_1": "field_1",
        "price": "price",
        "field_1__": "＿1",
        "field": "__",
    }
    for suffix in ("SaveReqVO", "RespVO"):
        model = getattr(module, "Underscore" + suffix)
        fields = {name: info.alias for name, info in model.model_fields.items() if name != "id"}
        assert fields == want, suffix
        assert model.__private_attributes__ == {}, suffix
    body = {"_1": "a", "$price": "b", "ordinaryPrice": "c", "field_1": "d", "price": "e", "＿1": "f", "__": "g"}
    save = module.UnderscoreSaveReqVO.model_validate(body)
    assert save.model_dump(by_alias=True, exclude={"id"}) == body
    models = files["models.py"]
    for column in ("c_one", "c_dollar", "ordinary_price", "c_field", "c_price", "c_wide", "c_blank"):
        assert f'Column("{column}", Text),' in models
    assert 'field_1_=row["c_one"],' in files["schemas.py"] and 'price_=row["c_dollar"],' in files["schemas.py"]
    router = files["router.py"]
    assert 'field_1_=binder.string("_1")' in router and 'price_=binder.string("$price")' in router


def test_python_postgresql_short_deleted() -> None:
    """PostgreSQL 的 deleted（int2）导入为 Short：查询按 Short 绑定（同 Java PageReqVO），响应照 Java 的 BeanUtils
    （Hutool 5.8.48 BeanUtil.toBean 把 DO 的 Boolean 转成 Short，实跑见 AGENTS 第 13 节）输出 0/1；MySQL 的 bit(1)
    导入为 Boolean，仍输出 true/false。带引号的大写 TENANT_ID 是普通列，与固定列 tenant_id 各自生成。"""
    files = _python_files(EXTRA_CASES[6])
    models, schemas, repository = files["models.py"], files["schemas.py"], files["repository.py"]
    assert 'Column("TENANT_ID", BigInteger),' in models and 'Column("tenant_id", BigInteger),' in models
    assert "return [scope.where(table), not_deleted(table)]" in repository
    assert "deleted: int  #" in schemas and 'deleted=int(row["deleted"]),' in schemas
    # Short 按 Short.valueOf 的范围绑定（评审 R1-GLM-01），不再与 Integer 合并
    assert 'deleted=binder.int16("deleted")' in files["router.py"]
    assert "tenant_id: Annotated[int | None, Int64] = None  # TENANT_ID说明" in schemas


def _base_name(case: dict[str, Any], column: dict[str, Any]) -> str:
    """固定列按物理列名（不看可编辑的 Java 属性名），MySQL 上忽略大小写。"""
    name = column["column_name"]
    if case["db_type"] == "MYSQL" and name.isascii():
        name = name.lower()
    return name if name in BASE_COLUMNS else ""


def _expected(case: dict[str, Any]) -> dict[str, Any]:
    """按同一张表的字段算出生成的代码应有的列、JSON 名与路由（BaseDO 与租户字段只在表里有这些列时生成，表映射的 key
    是标准列名；每个字段都生成，属性名重复时只改 Python 属性名、JSON 名不变；没有主键标记时 id 列让给默认主键）。"""
    table, columns = case["table"], case["columns"]
    primary = next((column for column in columns if column["primary_key"]), None)
    pk_column = primary["column_name"] if primary else "id"
    base = {_base_name(case, c) for c in columns if c is not primary} - {""}
    base_columns = [name for name in BASE_COLUMNS if name in base]
    model, save, resp, filters = [], [primary["java_field"] if primary else "id"], [], []
    for column in columns:
        fixed = column is primary or _base_name(case, column) != ""
        if not fixed:
            attr = py_identifier(to_underline_case(column["java_field"]))
            if primary is None and (attr == "id" or column["column_name"] == "id"):
                continue
            model.append(column["column_name"])
            if column["create_operation"] or column["update_operation"]:
                save.append(column["java_field"])
        if column["list_operation"]:
            filters.append(column["java_field"])
        if column["list_operation_result"]:
            resp.append(column["java_field"])
    tenant = "tenant_id" in base
    return {
        "table": table["table_name"],
        "columns": [pk_column, *model, *base_columns],
        "save": save,
        "resp": resp,
        "filters": filters,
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
        # MySQL 列名不分大小写：大写的固定列按标准名比较
        return str(statement.compile(dialect=mysql.dialect())).partition("WHERE")[2].lower().replace("`", "")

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
            "query": {},
        }
        # 结果行的键是物理列名（固定列在 MySQL 上可能是大写，表映射的 key 是标准名）
        row = {column.name: None for column in models.table.c}
        row.update({models.table.primary_key.columns.values()[0].name: 1})
        values = {"tenant_id": 1, "deleted": False}
        row.update({column.name: values[column.key] for column in models.table.c if column.key in values})
        resp.of(row)
        save.model_validate({})
        routes = RouteGroup()
        router.register(routes, getattr(service, klass + "Service")(None), None)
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
                else:
                    got["query"][route.path.rsplit("/", 1)[-1]] = sorted(query)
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
        for key in ("table", "columns", "save", "resp", "query", "routes", "sql"):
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
    tree = next(item for item in FRONT_CASES if item["name"] == "tree")
    for index, case in enumerate([*CASES, *EXTRA_CASES, tree]):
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
        # 分页、列表与导出在接口文档里列出同一组查询字段
        filters = sorted({*want.pop("filters"), *(() if ctx.is_tree else ("pageNo", "pageSize"))})
        want["query"] = {"list" if ctx.is_tree else "page": filters, "export-excel": filters}
        ops = [("POST", "create"), ("PUT", "update"), ("DELETE", "delete"), ("DELETE", "delete-list")]
        if ctx.is_tree:
            ops.pop()  # 树表没有批量删除
        ops += [("GET", "get"), ("GET", "list" if ctx.is_tree else "page")]
        ops.append(("GET", "export-excel"))
        permission = {
            "delete-list": "delete",
            "get": "query",
            "page": "query",
            "list": "query",
            "export-excel": "export",
        }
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
