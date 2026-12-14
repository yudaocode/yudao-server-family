"""代码生成的命名工具、表结构的类型换算与默认值。期望值来自 hutool 5.8.48、MyBatis Plus 3.5.18.1、pgjdbc 42.7.14 的实际
结果（与 Go 参照 `naming_test.go`、`meta_test.go` 同一组用例）。"""

from __future__ import annotations

import pytest

from app.infra.codegen.builder import TEMPLATE_ONE, build_columns, build_table
from app.infra.codegen.meta import (
    EXCLUDE_TABLES,
    DbField,
    DbTable,
    DbTableInfo,
    db_type_of_url,
    format_comment,
    java_type_of,
    mysql_jdbc_type,
    postgres_jdbc_type,
    postgres_length,
    sort_by_name,
    table_name_matches,
)
from app.infra.codegen.naming import (
    remove_line_contains,
    remove_prefix,
    remove_suffix_ignore_case,
    sanitize_comment,
    sub_after,
    sub_before,
    to_camel_case,
    to_symbol_case,
    to_underline_case,
    underline_to_camel,
)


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
    ]:
        assert java_type_of(jdbc, length, scale) == want, (jdbc, length, scale)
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
