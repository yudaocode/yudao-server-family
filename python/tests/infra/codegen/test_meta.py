"""代码生成的命名工具、表结构的类型换算与默认值。期望值来自 hutool 5.8.48、MyBatis Plus 3.5.18.1、pgjdbc 42.7.14 的实际
结果（与 Go 参照 `naming_test.go`、`meta_test.go` 同一组用例）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.infra.codegen.builder import build_columns, build_table
from app.infra.codegen.meta import (
    EXCLUDE_TABLES,
    DbField,
    DbTable,
    DbTableInfo,
    MetaReader,
    db_type_of_url,
    ends_with_ignore_case,
    equals_ignore_case,
    format_comment,
    include_matches,
    include_names,
    java_type_of,
    lower_first,
    mysql_jdbc_type,
    naming,
    oracle_jdbc_type,
    oracle_length,
    postgres_jdbc_type,
    postgres_length,
    remove_line_contains,
    remove_prefix,
    remove_suffix_ignore_case,
    sanitize_comment,
    sort_by_name,
    sub_after,
    sub_before,
    table_name_matches,
    to_camel_case,
    to_symbol_case,
    to_underline_case,
    underline_to_camel,
    upper_first,
)
from app.infra.enums import TEMPLATE_ONE

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("got", "want"),
    [
        (to_underline_case("DictType"), "dict_type"),
        (to_underline_case("Demo01Contact"), "demo01_contact"),
        (to_underline_case("ABCDef"), "ABC_def"),
        (to_underline_case("ABC"), "ABC"),
        (to_symbol_case("aBC", "-"), "a-BC"),
        (to_symbol_case("Demo03Student", "-"), "demo03-student"),
        (to_symbol_case("studentId", "-"), "student-id"),
        (to_camel_case("dict_type"), "dictType"),
        (to_camel_case("demo01_contact"), "demo01Contact"),
        (to_camel_case("Abc"), "Abc"),
        (to_camel_case("ab__CD_"), "abCd"),
        (sub_before("system_dict_type", "_"), "system"),
        (sub_before("dict", "_"), "dict"),
        (sub_before("_dict", "_"), ""),
        (sub_after("system_dict_type", "_"), "dict_type"),
        (sub_after("dict", "_"), ""),
        (remove_suffix_ignore_case("示例联系人表", "表"), "示例联系人"),
        (remove_suffix_ignore_case("Users TABLE", "table"), "Users "),
        (remove_prefix("SystemDept", "System"), "Dept"),
        (remove_prefix("Dept", "system"), "Dept"),
        (sanitize_comment("a\"b'c"), "a“b‘c"),
        (remove_line_contains("a\nxb\nc\n\n", "x"), "a\nc"),
        (remove_line_contains("\nx\nb", "x"), "\nb"),
        (underline_to_camel("create_time"), "createTime"),
        (underline_to_camel("USER_ID"), "userId"),
        (underline_to_camel("userName"), "userName"),
        (underline_to_camel("Id"), "id"),
        (underline_to_camel("_a__b_"), "aB"),
        (underline_to_camel("c_int_unsigned"), "cIntUnsigned"),
        (underline_to_camel("Mixed_Case"), "mixedCase"),
    ],
)
def test_hutool_naming(got: str, want: str) -> None:
    assert got == want


def test_types() -> None:
    for jdbc, length, scale, want in [
        ("DECIMAL", 10, 2, "BigDecimal"),
        ("DECIMAL", 10, 0, "Long"),
        ("DECIMAL", 5, 0, "Integer"),
        ("DECIMAL", 4, 0, "Short"),
        ("DECIMAL", 19, 0, "BigDecimal"),
        ("BIT", 8, 0, "byte[]"),
        ("BIT", 1, 0, "Boolean"),
        ("OTHER", 0, 0, "Object"),
        ("TIMESTAMP", 0, 0, "LocalDateTime"),
        ("LONGVARCHAR", 0, 0, "String"),
        ("NUMERIC", 0, 0, "Short"),  # 不带精度的 numeric
        ("DISTINCT", 20, 0, "Object"),  # 域
        ("REAL", 0, 0, "Double"),  # 浮点都按 Double：导入不会生成 Float，只能在字段编辑里手工改
        ("DOUBLE", 0, 0, "Double"),
        ("FLOAT", 0, 0, "Double"),
    ]:
        assert java_type_of(jdbc, length, scale) == want, (jdbc, length, scale)
    assert [mysql_jdbc_type(name, name) for name in ("float", "double", "real")] == ["REAL", "DOUBLE", "DOUBLE"]
    assert [postgres_jdbc_type(name, "b", "N") for name in ("float4", "float8")] == ["REAL", "DOUBLE"]
    assert mysql_jdbc_type("tinyint", "tinyint(1)") == "BIT"
    assert mysql_jdbc_type("tinyint", "tinyint") == "TINYINT"
    assert mysql_jdbc_type("geometry", "geometry") == "BINARY"
    assert mysql_jdbc_type("vector", "vector(3)") == "OTHER"
    assert format_comment("  ") == ""
    assert format_comment("a\r\nb") == "a\tb"
    assert format_comment("\u3000") == ""
    assert format_comment(None) == ""


def test_postgres_types() -> None:
    for type_name, typtype, category, want in [
        ("int8", "b", "N", "BIGINT"),
        ("oid", "b", "N", "BIGINT"),
        ("bool", "b", "B", "BIT"),
        ("text", "b", "S", "VARCHAR"),
        ("timestamptz", "b", "D", "TIMESTAMP"),
        ("timetz", "b", "D", "TIME"),
        ("bytea", "b", "U", "BINARY"),
        ("money", "b", "N", "DOUBLE"),
        ("xml", "b", "U", "SQLXML"),
        ("jsonb", "b", "U", "OTHER"),
        ("varbit", "b", "V", "OTHER"),
        ("_int4", "b", "A", "ARRAY"),
        ("mood", "e", "E", "VARCHAR"),
        ("my_domain", "d", "S", "DISTINCT"),
        ("my_row", "c", "C", "STRUCT"),
        ("char", "b", "Z", "CHAR"),
        ("refcursor", "b", "U", "OTHER"),
        ("point", "b", "G", "OTHER"),
    ]:
        assert postgres_jdbc_type(type_name, typtype, category) == want, type_name
    assert postgres_length("bool", -1) == (1, 0)
    assert postgres_length("bit", 8) == (8, 0)
    assert postgres_length("numeric", (10 << 16 | 2) + 4) == (10, 2)  # numeric(10,2)
    assert postgres_length("numeric", -1) == (0, 0)
    assert postgres_length("int4", -1) == (0, 0)


@pytest.mark.parametrize(
    ("url", "want"),
    [
        ("jdbc:mysql://h/db", "MYSQL"),
        ("JDBC:MYSQL://H/DB", "MYSQL"),
        ("jdbc:mariadb://h", "MARIADB"),
        ("jdbc:oracle:thin:@h", "ORACLE"),
        ("jdbc:sqlserver2012://h", "OTHER"),
        ("jdbc:sqlserver://h", "SQL_SERVER"),
        ("jdbc:jtds:sqlserver://h", "SQL_SERVER2005"),
        ("jdbc:postgresql://h/db", "POSTGRE_SQL"),
        ("jdbc:dm8://h", "DM"),
        ("jdbc:kingbase8://h", "KINGBASE_ES"),
        ("jdbc:oscar://h", "OSCAR"),
        ("jdbc:oceanbase://h", "OCEAN_BASE"),
        ("jdbc:h2:mem:x", "H2"),
        ("jdbc:highgo://h", "POSTGRE_SQL"),
        ("jdbc:opengauss://h", "POSTGRE_SQL"),
        ("jdbc:gaussdb://h", "POSTGRE_SQL"),
        ("jdbc:greenplum://h", "OTHER"),
    ],
)
def test_db_type_of_url(url: str, want: str) -> None:
    """MyBatis Plus 3.5.18 JdbcUtils#getDbType 的实际运行结果（加上 yudao 的归类）。"""
    assert db_type_of_url(url) == want


def test_table_name_matches_and_sort() -> None:
    for pattern, table, want in [
        (EXCLUDE_TABLES[0], "act_x", True),
        (EXCLUDE_TABLES[0], "QRTZ_X", True),
        (EXCLUDE_TABLES[0], "act_", False),
        (EXCLUDE_TABLES[1], "hs_x", True),
        (EXCLUDE_TABLES[2], "a$b", True),
        (EXCLUDE_TABLES[2], "a$", True),
        (EXCLUDE_TABLES[2], "$a", False),
        ("probe_types", "PROBE_TYPES", True),
        ("probe.types", "probe_types", True),
        ("probe", "probe_types", False),
        ("probe(", "probe(", True),  # 忽略大小写相等先于正则
        ("probe[", "probe_x", False),  # 无法编译的正则按不匹配
    ]:
        assert table_name_matches(pattern, table) is want, (pattern, table)
    tables = sort_by_name([DbTable("b", ""), DbTable("B", ""), DbTable("a_b", ""), DbTable("a", "")])
    assert [table.name for table in tables] == ["B", "a", "a_b", "b"]
    # UTF-16 码元：BMP 之外的字符（代理项 0xD800 起）排在 U+E000 之前
    tables = sort_by_name([DbTable("\ue000", ""), DbTable("\U0001f600", "")])
    assert [table.name for table in tables] == ["\U0001f600", "\ue000"]


@pytest.mark.parametrize(
    ("name", "parts"),
    [
        ("probe_types", ["probe_types"]),
        ("a,b", ["a", "b"]),
        ("a, b", ["a", " b"]),  # 同 Java split：不去空白
        ("a,,b,", ["a", "b"]),  # 中间的空串匹配不到任何表，末尾的空串 Java 本身就去掉
        (",a", ["a"]),
        ("", []),
        (",", []),
        (",,,", []),
    ],
)
def test_include_names_split_like_java(name: str, parts: list[str]) -> None:
    assert include_names(name) == parts


def test_include_matches_is_literal() -> None:
    assert include_matches(["probe_types"], "PROBE_TYPES")
    assert include_matches(["x", "Probe_Upper"], "probe_upper")
    # 用户提交的名字不当正则：Java 会按正则全匹配，这里只认字面（有意差异，成本与表数、名字数成正比）
    assert not include_matches(["probe.types"], "probe_types")
    assert not include_matches(["probe_.*"], "probe_types")
    assert not include_matches(["(a+)+$"], "a" * 40 + "!")
    assert not include_matches([], "probe_types")


def test_character_case_matches_java17() -> None:
    """单码点大小写同 Java 17 Character.toUpperCase/toLowerCase(int)：fixtures/java17-character-case.tsv 是 corretto
    17.0.17 对全部码位（除代理项）实测导出的非恒等映射（码点、大写、小写，十六进制），表外码点两者都不变。"""
    mapped: dict[int, tuple[int, int]] = {}
    for line in (FIXTURES / "java17-character-case.tsv").read_text().splitlines():
        cp, upper, lower = (int(part, 16) for part in line.split("\t"))
        mapped[cp] = (upper, lower)
    assert len(mapped) == 2799
    for cp in range(0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        upper, lower = mapped.get(cp, (cp, cp))
        assert (ord(naming._upper(chr(cp))), ord(naming._lower(chr(cp)))) == (upper, lower), hex(cp)


def test_hutool_upper_lower_first_matches_java() -> None:
    """hutool 5.8.48 upperFirst、lowerFirst 只看首个 UTF-16 码元。fixtures/hutool-first-case.tsv 是
    HutoolFirstProbe.java 在 corretto 17.0.17 上对全部 BMP 码元（代理项除外）实跑、结果与输入不同的 2318 行
    （码位、upperFirst、lowerFirst，`-` 为不变），表外两者都不变；补充平面首字符原样保留（charAt(0) 是高代理项），
    toCamelCase 逐个 char 转换同样不动补充平面字符（探针末尾几行）。"""
    lines = (FIXTURES / "hutool-first-case.tsv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# java 17.0.17 Amazon.com Inc."
    mapped: dict[int, tuple[str, str]] = {}
    for line in lines[1:]:
        if "=" in line:
            continue
        cp, upper, lower = line.split("\t")
        mapped[int(cp, 16)] = (upper, lower)
    assert len(mapped) == 2318
    for cp in range(0x10000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        ch = chr(cp)
        upper, lower = mapped.get(cp, ("-", "-"))
        assert upper_first(ch + "x") == (ch if upper == "-" else chr(int(upper, 16))) + "x", hex(cp)
        assert lower_first(ch + "x") == (ch if lower == "-" else chr(int(lower, 16))) + "x", hex(cp)
    tail = [line for line in lines if "=" in line]
    assert tail == [
        "supplementary-upperFirst-preserve=true",
        "supplementary-lowerFirst-preserve=true",
        "codepoint-toUpperCase=10400",
        "toCamelCase(a_U+10428)=61 10428",
        "toCamelCase(U+10400_x)=10400 58",
        "toCamelCase(A_ǅb)=61 1c4 62",
    ]
    assert upper_first("\U00010428x") == "\U00010428x" and lower_first("\U00010400x") == "\U00010400x"
    assert upper_first("ǅb") == "ǅb" and lower_first("ǅb") == "ǅb"
    assert to_camel_case("a_\U00010428") == "a\U00010428" and to_camel_case("\U00010400_x") == "\U00010400X"
    assert to_camel_case("A_ǅb") == "aǄb"
    assert upper_first("") == lower_first("") == ""


def test_hutool_symbol_case_matches_java() -> None:
    """hutool 5.8.48 toUnderlineCase、toSymbolCase 逐个 UTF-16 码元判断大小写。fixtures/hutool-symbol-case.tsv 是
    HutoolSymbolCaseProbe.java 在 corretto 17.0.17 上的实跑：U、L 行是全部 BMP 码元（代理项除外）里
    Character.isUpperCase(char)、isLowerCase(char) 为真的区间，S 行是 46 个样例的两种结果（含补充平面字符在首、中、
    尾与作前后字符，Unicode 14/15 新增字母、标题字母、Other_Uppercase 的圈字母）。修订前补充平面样例 14 个不一致，
    BMP 有 17 个码元 Python 判为大小写而 Java 17 不是。"""
    lines = (FIXTURES / "hutool-symbol-case.tsv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# java 17.0.17 Amazon.com Inc."
    flags: dict[str, set[int]] = {"U": set(), "L": set()}
    samples = []
    for line in lines[1:]:
        tag, *rest = line.split("\t")
        if tag in flags:
            start, _, end = rest[0].partition("-")
            flags[tag].update(range(int(start, 16), int(end or start, 16) + 1))
        else:
            assert tag == "S"
            samples.append(["".join(chr(int(cp, 16)) for cp in part.split()) for part in rest])
    assert len(samples) == 46
    for cp in range(0x10000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        ch = chr(cp)
        assert (naming._is_upper_char(ch), naming._is_lower_char(ch)) == (cp in flags["U"], cp in flags["L"]), hex(cp)
    for text, underline, dash in samples:
        assert (to_underline_case(text), to_symbol_case(text, "-")) == (underline, dash), text


# corretto 17.0.17 实跑 String#equalsIgnoreCase 与 regionMatches(true, ...) 的结果（两者对每对都相同）
JAVA_EQUALS_IGNORE_CASE = [
    ("İ", "i", True),
    ("İ", "I", True),
    ("ı", "i", True),
    ("ı", "I", True),
    ("PROBE_İ", "probe_i", True),
    ("probe_ı", "PROBE_I", True),
    ("ß", "SS", False),
    ("ß", "ẞ", True),
    ("ᾳ", "ᾼ", True),
    ("Σ", "ς", True),
    ("σ", "ς", True),
    ("K", "k", True),
    ("Ω", "ω", True),
    ("\U00010400", "\U00010428", True),
    ("ǅ", "Ǆ", True),
    ("ǅ", "ǆ", True),
    ("µ", "Μ", True),
    ("ÿ", "Ÿ", True),
    ("probe_types", "PROBE_TYPES", True),
]


@pytest.mark.parametrize(("a", "b", "want"), JAVA_EQUALS_IGNORE_CASE)
def test_equals_ignore_case_matches_java(a: str, b: str, want: bool) -> None:
    assert equals_ignore_case(a, b) is want
    assert ends_with_ignore_case("x" + a, b) is want
    assert include_matches([b], a) is want
    assert table_name_matches(b, a) is want


def test_equals_ignore_case_utf16_length() -> None:
    """长度按 UTF-16 码元：补充平面字符与两个普通字符不等，只看码点个数也不能判等。"""
    assert not equals_ignore_case("\U00010400", "ab")
    assert not equals_ignore_case("\U00010400a", "a\U00010400")
    assert not ends_with_ignore_case("a", "\U00010400")
    assert ends_with_ignore_case("x\U00010428", "\U00010400")


async def test_get_table_by_comma_names_and_empty() -> None:
    tables = [("t_b", "B 表"), ("t_a", "A 表"), ("t_c", "C 表")]
    queries: list[str] = []

    async def fetch(sql: str, params: object) -> list[tuple[object, ...]]:
        queries.append(sql)
        if "information_schema.TABLES" in sql:
            return list(tables)
        if "KEY_COLUMN_USAGE" in sql:
            return [("id",)]
        return [("id", "bigint", "bigint", "NO", "编号", 19, 0)]

    reader = MetaReader("mysql", fetch)
    # 逗号拆开后任一名字匹配，按表名排序取第一张（同 Java getTable 的 CollUtil.getFirst）
    info = await reader.get_table("t_c,T_A")
    assert info is not None and info.name == "t_a"
    queries.clear()
    # 正则写法查表名后按字面匹配不到，不再读字段
    assert await reader.get_table("t_.*") is None
    assert len(queries) == 1
    # 没有表名时排除系统表后取第一张；只有逗号时 Generator 不过滤，系统表也在内（同 Java getTableList0）
    tables.append(("ACT_X", "工作流"))
    for name, want in ((None, "t_a"), ("", "t_a"), (",", "ACT_X"), (",,", "ACT_X"), (" ", None)):
        info = await reader.get_table(name)
        assert (info and info.name) == want, name
    tables[:] = [("ACT_X", "工作流")]
    assert await reader.get_table("") is None


@pytest.mark.parametrize(
    ("data_type", "precision", "scale", "jdbc_type", "java_type"),
    [
        ("NUMBER", None, None, "NUMERIC", "Short"),  # 不带精度：驱动报告长度 0、小数位 -127
        ("NUMBER", None, 0, "NUMERIC", "BigDecimal"),  # INTEGER、NUMBER(*,0)：长度 38
        ("NUMBER", 1, 0, "NUMERIC", "Short"),
        ("NUMBER", 5, 0, "NUMERIC", "Integer"),
        ("NUMBER", 5, -2, "NUMERIC", "Integer"),
        ("NUMBER", 18, 0, "NUMERIC", "Long"),
        ("NUMBER", 19, 0, "NUMERIC", "BigDecimal"),
        ("NUMBER", 10, 2, "NUMERIC", "BigDecimal"),
        ("FLOAT", 126, None, "FLOAT", "Double"),
        ("BINARY_DOUBLE", None, None, "OTHER", "Object"),
        ("DATE", None, None, "TIMESTAMP", "LocalDateTime"),
        ("TIMESTAMP(6)", None, 6, "TIMESTAMP", "LocalDateTime"),
        ("TIMESTAMP(6) WITH TIME ZONE", None, 6, "OTHER", "Object"),
        ("TIMESTAMP(6) WITH LOCAL TIME ZONE", None, 6, "OTHER", "Object"),
        ("INTERVAL DAY(2) TO SECOND(6)", 2, 6, "OTHER", "Object"),
        ("VARCHAR2", None, None, "VARCHAR", "String"),
        ("NVARCHAR2", None, None, "NVARCHAR", "String"),
        ("CLOB", None, None, "CLOB", "String"),
        ("BLOB", None, None, "BLOB", "byte[]"),
        ("RAW", None, None, "VARBINARY", "byte[]"),
        ("XMLTYPE", None, None, "SQLXML", "Object"),
    ],
)
def test_oracle_types(data_type: str, precision: int | None, scale: int | None, jdbc_type: str, java_type: str) -> None:
    """期望值按 ojdbc 23.7 getColumns 的 SQL 与 Generator TypeRegistry 推得。"""
    assert oracle_jdbc_type(data_type) == jdbc_type
    assert java_type_of(jdbc_type, *oracle_length(precision, scale)) == java_type


async def test_oracle_tables_and_fields() -> None:
    async def fetch(sql: str, params: object) -> list[tuple[object, ...]]:
        if "all_objects" in sql:
            return [("SYSTEM_POST", "岗位"), ("BIN$abc", None)]
        assert params == ("SYSTEM_POST",)
        return [
            ("ID", "NUMBER", 19, 0, "N", "岗位编号", None, 1),
            ("CREATE_TIME", "DATE", None, None, "N", None, None, 0),
            ("ADDRESS", "T_ADDRESS", None, None, "Y", None, "OBJECT", 0),
        ]

    reader = MetaReader("oracle", fetch)
    assert [table.name for table in await reader.list_tables()] == ["SYSTEM_POST"]
    info = await reader.get_table("system_post")
    assert info is not None and info.have_primary_key
    assert [(f.name, f.property_name, f.jdbc_type, f.nullable, f.key_flag, f.comment) for f in info.fields] == [
        ("ID", "id", "NUMERIC", False, True, "岗位编号"),
        ("CREATE_TIME", "createTime", "TIMESTAMP", False, False, ""),
        ("ADDRESS", "address", "STRUCT", True, False, ""),
    ]


def _field(name: str, prop: str, java_type: str, key: bool) -> DbField:
    return DbField(name, "VARCHAR", java_type, prop, True, key, "说明\"引号'")


def test_builder() -> None:
    table = build_table(DbTableInfo("yudao_demo01_contact", '示例"联系人"表', True, ()))
    assert (table["module_name"], table["business_name"], table["class_name"]) == (
        "yudao",
        "demo01contact",
        "Demo01Contact",
    )
    assert (table["class_comment"], table["table_comment"], table["template_type"]) == (
        "示例“联系人“",
        '示例"联系人"表',
        TEMPLATE_ONE,
    )
    single = build_table(DbTableInfo("single", "", False, ()))
    assert (single["module_name"], single["business_name"], single["class_name"]) == ("single", "", "")
    columns = build_columns(
        7,
        [
            _field("id", "id", "Long", True),
            _field("user_name", "userName", "String", False),
            _field("status", "status", "Byte", False),
            _field("create_time", "createTime", "LocalDateTime", False),
            _field("updater", "updater", "String", False),
            _field("is_ok", "isOk", "Boolean", False),
            _field("avatar_url", "avatarUrl", "String", False),
            _field("birth_date", "birthDate", "LocalDate", False),
        ],
    )

    def ops(index: int) -> tuple[bool, ...]:
        column = columns[index]
        names = ("create_operation", "update_operation", "list_operation", "list_operation_result")
        return tuple(column[name] for name in names)

    assert columns[0]["ordinal_position"] == 1 and ops(0) == (False, True, False, True)
    assert columns[0]["html_type"] == "input" and 1 <= int(columns[0]["example"]) < 32767
    assert ops(1) == (True, True, True, True) and columns[1]["list_operation_condition"] == "LIKE"
    assert (columns[2]["java_type"], columns[2]["html_type"]) == ("Integer", "radio")
    assert ops(3) == (False, False, True, True)
    assert (columns[3]["list_operation_condition"], columns[3]["html_type"]) == ("BETWEEN", "datetime")
    assert ops(4) == (False, False, False, False) and columns[5]["html_type"] == "radio"
    assert columns[6]["example"] == "https://www.iocoder.cn"
    last = columns[7]
    assert (last["html_type"], last["list_operation_condition"], last["ordinal_position"]) == ("datetime", "BETWEEN", 8)
    assert (last["column_comment"], last["table_id"]) == ("说明“引号‘", 7)
