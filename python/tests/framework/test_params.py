from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam
from app.framework.web.params import (
    DATE_TIME_FORMAT,
    InvalidPropertyError,
    LongList,
    QueryBinder,
    default_int,
    number_error,
    optional_bool,
    optional_long,
    parse_date_time,
    parse_number,
    required_int,
    required_long,
    required_long_list,
)
from app.framework.web.request import Params, form_body_pairs, reads_form_body

SHANGHAI = ZoneInfo("Asia/Shanghai")
INT64 = (-(2**63), 2**63 - 1)
MISMATCH = "请求参数类型错误:Method parameter 'id': Failed to convert value of type"
BINDER_PROBE = Path(__file__).parent / "fixtures" / "time_range_spring_probe.tsv"


def params(*pairs: tuple[str, str]) -> Params:
    return Params(list(pairs))


def message(error: pytest.ExceptionInfo[ServiceException]) -> str:
    return error.value.msg


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12", 12),
        ("+12", 12),
        ("-12", -12),
        ("0x1F", 31),
        ("#ff", 255),
        ("-0X10", -16),
        ("９", 9),
        ("9223372036854775807", 2**63 - 1),
        ("-9223372036854775808", -(2**63)),
        ("9223372036854775808", None),
        ("0x", None),
        ("0x-1", None),
        ("1_0", None),
        ("abc", None),
    ],
)
def test_parse_number(text: str, expected: int | None) -> None:
    assert parse_number(text, *INT64) == expected


def test_number_error_messages() -> None:
    assert number_error("abc") == 'For input string: "abc"'
    assert number_error("0x1g") == 'For input string: "1g" under radix 16'
    assert number_error("-#zz") == 'For input string: "-zz" under radix 16'
    assert number_error("0x+1") == "Sign character in wrong position"


def test_required_long_trims_whitespace_and_reports_mismatch() -> None:
    assert required_long(params(("id", " 1 2 ")), "id") == 12
    assert required_long(params(("id", "7"), ("id", "x")), "id") == 7
    with pytest.raises(ServiceException) as error:
        required_long(params(("id", " ")), "id")
    assert message(error) == "请求参数缺失:id"
    with pytest.raises(ServiceException) as error:
        required_long(params(("id", "abc")), "id")
    assert message(error) == MISMATCH + " 'java.lang.String' to required type 'java.lang.Long'; " + (
        'For input string: "abc"'
    )
    with pytest.raises(ServiceException) as error:
        required_long(params(("id", "x"), ("id", "2")), "id")
    assert message(error) == MISMATCH + " 'java.lang.String[]' to required type 'java.lang.Long'; " + (
        'For input string: "x,2"'
    )
    assert optional_long(params(), "id") is None


def test_required_int_range() -> None:
    assert required_int(params(("n", "2147483647")), "n") == 2**31 - 1
    with pytest.raises(ServiceException) as error:
        required_int(params(("n", "2147483648")), "n")
    assert "java.lang.Integer" in message(error)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ((), 10),
        (("",), 10),
        ((" ",), 10),
        (("\t",), 10),
        (("", "abc"), 10),
        (("2", "abc"), 2),
        ((" 0x10 ",), 16),
        (("abc",), "java.lang.String' to required type 'java.lang.Integer'; For input string: \"abc\""),
        ((" ", "5"), "java.lang.String[]' to required type 'java.lang.Integer'; For input string: \",5\""),
        (("\t", " "), "java.lang.String[]' to required type 'java.lang.Integer'; For input string: \",\""),
        (("abc", "1"), "java.lang.String[]' to required type 'java.lang.Integer'; For input string: \"abc,1\""),
        (("2147483648",), "java.lang.String' to required type 'java.lang.Integer'; For input string: \"2147483648\""),
    ],
)
def test_default_int(values: tuple[str, ...], expected: int | str) -> None:
    """`@RequestParam(defaultValue = "10") Integer size`（Spring 6.2.19 实跑，同 Go 参照 Params.DefaultInt）。"""
    pairs = params(*(("size", value) for value in values))
    if isinstance(expected, int):
        assert default_int(pairs, "size", 10) == expected
        return
    with pytest.raises(ServiceException) as error:
        default_int(pairs, "size", 10)
    assert message(error) == ("请求参数类型错误:Method parameter 'size': Failed to convert value of type '" + expected)


def test_required_long_list() -> None:
    assert required_long_list(params(("ids", "1,2")), "ids") == LongList((1, 2))
    assert required_long_list(params(("ids", "")), "ids").empty
    with_null = required_long_list(params(("ids", "1,,2")), "ids")
    assert with_null.values == (1, 2) and with_null.null_at == 1 and with_null.before_null() == (1,)
    only_null = required_long_list(params(("ids", ",")), "ids")
    assert only_null.has_null and not only_null.empty and only_null.values == ()
    assert required_long_list(params(("ids", "3"), ("ids", "4")), "ids").values == (3, 4)
    assert required_long_list(params(("ids[]", "5")), "ids").values == (5,)
    with pytest.raises(ServiceException) as error:
        required_long_list(params(("ids", "1, x ,2")), "ids")
    assert message(error) == (
        "请求参数类型错误:Method parameter 'ids': Failed to convert value of type 'java.lang.String' to required "
        "type 'java.util.List'; For input string: \"1,x,2\""
    )
    with pytest.raises(ServiceException) as error:
        required_long_list(params(("ids", "1"), ("ids", " y ")), "ids")
    assert message(error).endswith("'java.lang.String[]' to required type 'java.util.List'; For input string: \"y\"")
    with pytest.raises(ServiceException) as error:
        required_long_list(params(), "ids")
    assert message(error) == "请求参数缺失:ids"


def test_parse_date_time() -> None:
    assert parse_date_time("2024-02-29 23:59:58", SHANGHAI) == datetime(2024, 2, 29, 23, 59, 58, tzinfo=SHANGHAI)
    assert parse_date_time("2024-02-29T08:30", SHANGHAI) == datetime(2024, 2, 29, 8, 30, tzinfo=SHANGHAI)
    assert parse_date_time("2024-02-29T08:30:01.5", SHANGHAI) == datetime(
        2024, 2, 29, 8, 30, 1, 500000, tzinfo=SHANGHAI
    )
    assert parse_date_time("2023-02-29 00:00:00", SHANGHAI) is None
    assert parse_date_time("2024-1-1 00:00:00", SHANGHAI) is None


def test_query_binder_sorts_conversion_errors_by_name_before_validation() -> None:
    binder = QueryBinder(params(("status", "x"), ("pageSize", "0"), ("pageNo", "y")), SHANGHAI)
    binder.page()
    binder.int32("status")
    with pytest.raises(ServiceException) as error:
        binder.check()
    assert message(error) == (
        "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type "
        "'java.lang.Integer' for property 'pageNo'; For input string: \"y\""
    )


@pytest.mark.parametrize(
    ("pairs", "expected"),
    [
        ((("pageNo", ""),), "页码不能为空"),
        ((("pageNo", "0"),), "页码最小值为 1"),
        ((("pageSize", " "),), "每页条数不能为空"),
        ((("pageSize", "0"),), "每页条数最小值为 1"),
        ((("pageSize", "201"),), "每页条数最大值为 200"),
    ],
)
def test_page_validation(pairs: tuple[tuple[str, str], ...], expected: str) -> None:
    binder = QueryBinder(params(*pairs), SHANGHAI)
    binder.page()
    with pytest.raises(ServiceException) as error:
        binder.check()
    assert message(error) == "请求参数不正确:" + expected


def test_page_defaults_and_values() -> None:
    binder = QueryBinder(params(("pageNo", "2"), ("pageSize", "0x10")), SHANGHAI)
    assert binder.page() == PageParam(2, 16)
    binder.check()
    assert QueryBinder(params(), SHANGHAI).page() == PageParam(1, 10)


def test_time_range_forms() -> None:
    start = datetime(2024, 1, 1, tzinfo=SHANGHAI)
    end = datetime(2024, 1, 2, tzinfo=SHANGHAI)
    indexed = params(("createTime[0]", "2024-01-01 00:00:00"), ("createTime[1]", "2024-01-02 00:00:00"))
    assert QueryBinder(indexed, SHANGHAI).time_range("createTime") == (start, end)
    comma = params(("createTime", "2024-01-01 00:00:00,2024-01-02 00:00:00"))
    assert QueryBinder(comma, SHANGHAI).time_range("createTime") == (start, end)
    repeated = params(("createTime", "2024-01-01 00:00:00"), ("createTime", ""))
    assert QueryBinder(repeated, SHANGHAI).time_range("createTime") == (start, None)
    binder = QueryBinder(params(("createTime", "bad")), SHANGHAI)
    binder.time_range("createTime")
    with pytest.raises(ServiceException) as error:
        binder.check()
    assert message(error).endswith("java.time.LocalDateTime] for value [bad]")


def _java_local_date_time(value: datetime | None) -> str:
    """LocalDateTime#toString：秒为 0 时省略。"""
    if value is None:
        return "null"
    text = value.strftime("%Y-%m-%dT%H:%M")
    return text + value.strftime(":%S") if value.second else text


def _binder_probe() -> list[tuple[list[tuple[str, str]], str]]:
    rows = []
    for line in BINDER_PROBE.read_text(encoding="utf-8").splitlines():
        query, outcome = line.split("\t", 1)
        pairs = [(part.split("=", 1)[0], part.split("=", 1)[1]) for part in query.split("&")]
        rows.append((pairs, outcome))
    return rows


def test_time_range_matches_spring_binder_probe() -> None:
    """`fixtures/time_range_spring_probe.tsv` 是 `fixtures/BinderProbe.java` 在 JDK 17.0.17 上用 Spring 6.2.19 的
    ServletRequestDataBinder（DefaultFormattingConversionService）绑定 `@DateTimeFormat LocalDateTime[] createTime`
    实跑的结果：OK 后面是 Java 数组（只比较 betweenIfPresent 用到的前两个元素），ERR 是第一个 FieldError 的文案，
    EXC 是绑定时抛出的非绑定异常（按系统异常返回）。复跑：classpath 放 spring-beans、spring-core、spring-context、
    spring-web、spring-jcl、spring-test、spring-aop、spring-expression 6.2.19 与 jakarta.servlet-api 6.0.0，
    编译运行 BinderProbe，输出与该文件逐行相同。"""
    rows = _binder_probe()
    assert len(rows) == 60
    for pairs, outcome in rows:
        binder = QueryBinder(Params(pairs), SHANGHAI)
        if any(name == "pageNo" for name, _ in pairs):
            binder.int32("pageNo")
        # BinderProbe 的字段只有 @DateTimeFormat
        if outcome.startswith("EXC "):
            with pytest.raises(InvalidPropertyError):
                binder.time_range("createTime", (DATE_TIME_FORMAT,))
            continue
        got = binder.time_range("createTime", (DATE_TIME_FORMAT,))
        if outcome.startswith("OK "):
            binder.check()
            elements = outcome[len("OK [") : -1].split(", ") if outcome != "OK []" else []
            expected = [*elements, "null", "null"][:2]
            assert [_java_local_date_time(item) for item in got] == expected, pairs
            continue
        java_message = outcome.split(" msg=", 1)[1]
        with pytest.raises(ServiceException) as error:
            binder.check()
        assert message(error) == "请求参数不正确:" + java_message, pairs


def test_time_range_third_element_is_converted() -> None:
    """独立验收发现：逗号与下标两种写法的第三项非法都要报错，第三项合法时照常用前两项过滤。"""
    for pairs in (
        [("createTime", "2024-01-01 00:00:00,2024-01-02 00:00:00,bad")],
        [("createTime[0]", "2024-01-01 00:00:00"), ("createTime[1]", "2024-01-02 00:00:00"), ("createTime[2]", "x")],
    ):
        binder = QueryBinder(Params(pairs), SHANGHAI)
        binder.time_range("createTime")
        with pytest.raises(ServiceException):
            binder.check()
    ok = QueryBinder(Params([("createTime", "2024-01-01 00:00:00,2024-01-02 00:00:00,2024-01-03 00:00:00")]), SHANGHAI)
    assert ok.time_range("createTime") == (datetime(2024, 1, 1, tzinfo=SHANGHAI), datetime(2024, 1, 2, tzinfo=SHANGHAI))


def test_time_range_negative_index_fails_before_conversion() -> None:
    """负下标在转换值之前即抛 InvalidPropertyException（Java 9be291b8 双库实跑 `createTime[-1]=bad` 为系统异常，
    公共 E2E test_index_parsed_by_integer_parse_int）；不小于 256 的下标先转换，值不合法报绑定错误。"""
    for value in ("2024-01-01 00:00:00", "bad"):
        binder = QueryBinder(Params([("createTime[-1]", value)]), SHANGHAI)
        with pytest.raises(InvalidPropertyError):
            binder.time_range("createTime", (DATE_TIME_FORMAT,))
    binder = QueryBinder(Params([("createTime[300]", "bad")]), SHANGHAI)
    binder.time_range("createTime", (DATE_TIME_FORMAT,))
    with pytest.raises(ServiceException):
        binder.check()


def test_max_length_counts_utf16_units() -> None:
    binder = QueryBinder(params(), SHANGHAI)
    binder.max_length("😀" * 50, 100, "too long")
    binder.check()
    binder.max_length("😀" * 51, 100, "too long")
    with pytest.raises(ServiceException) as error:
        binder.check()
    assert message(error) == "请求参数不正确:too long"


FORM = "application/x-www-form-urlencoded"


@pytest.mark.parametrize(
    ("method", "content_type", "length", "expected"),
    [
        ("POST", FORM, None, True),
        ("PUT", FORM + "; charset=UTF-8", "10", True),
        ("PATCH", "Application/X-WWW-Form-Urlencoded", None, True),
        ("DELETE", FORM, None, True),
        ("GET", FORM, None, False),
        ("PUT", "application/json", None, False),
        ("PUT", FORM, str(2 * 1024 * 1024 + 1), False),
    ],
)
def test_reads_form_body_tomcat_and_form_content_filter(
    method: str, content_type: str, length: str | None, expected: bool
) -> None:
    assert reads_form_body(method, content_type, length) is expected


def test_form_content_filter_parsing() -> None:
    # FormHttpMessageConverter#read：各段 trim、丢弃空段、没有 = 的段不取；POST 仍按 Tomcat（保留空段里的空值）
    body = b" a=1 &&b&c=x+y%21&=v&d=e=f"
    assert form_body_pairs(body, "PUT") == [("a", "1"), ("c", "x y!"), ("", "v"), ("d", "e=f")]
    assert form_body_pairs(b"a=1&b=", "POST") == [("a", "1"), ("b", "")]
    # FormContentRequestWrapper：名字（getParameterNames）与同名的值（getParameterValues）都是查询串在前
    params = Params([("q", "1"), ("a", "0"), *form_body_pairs(b"a=2&z=3", "PUT")])
    assert list(params.items().items()) == [("q", ["1"]), ("a", ["0", "2"]), ("z", ["3"])]


@pytest.mark.parametrize(
    ("method", "content_type", "body", "expected"),
    [
        # 其它方法按 Content-Type 的 charset 解码请求体与百分号编码（GBK 的「中」是 D6 D0）
        ("PUT", FORM + "; charset=GBK", b"a=%D6%D0&b=\xd6\xd0", [("a", "中"), ("b", "中")]),
        ("PATCH", FORM + '; Charset="ISO-8859-1"', b"a=%E9", [("a", "é")]),
        ("DELETE", FORM, b"a=%E4%B8%AD", [("a", "中")]),
        ("PUT", FORM + "; charset=no-such-charset", b"a=%E4%B8%AD", [("a", "中")]),
        # POST 由 Tomcat 按强制的 UTF-8 解析，不看 charset
        ("POST", FORM + "; charset=GBK", b"a=%E4%B8%AD", [("a", "中")]),
    ],
)
def test_form_body_charset(method: str, content_type: str, body: bytes, expected: list[tuple[str, str]]) -> None:
    assert form_body_pairs(body, method, content_type) == expected


@pytest.mark.parametrize(
    ("pairs", "expected"),
    [
        ([], None),
        ([("updateSupport", "")], None),
        ([("updateSupport", "  ")], None),
        ([("updateSupport", " TRUE ")], True),
        ([("updateSupport", "on")], True),
        ([("updateSupport", "Yes")], True),
        ([("updateSupport", "1")], True),
        ([("updateSupport", "false")], False),
        ([("updateSupport", "OFF")], False),
        ([("updateSupport", "no")], False),
        ([("updateSupport", "0")], False),
        # 多个值取第一个
        ([("updateSupport", "true"), ("updateSupport", "bad")], True),
        ([("updateSupport", ""), ("updateSupport", "true")], None),
    ],
)
def test_optional_bool(pairs: list[tuple[str, str]], expected: bool | None) -> None:
    assert optional_bool(Params(pairs), "updateSupport") is expected


@pytest.mark.parametrize(
    ("pairs", "source", "shown"),
    [
        ([("updateSupport", " maybe ")], "java.lang.String", " maybe "),
        ([("updateSupport", "2"), ("updateSupport", "x")], "java.lang.String[]", "2,x"),
    ],
)
def test_optional_bool_error(pairs: list[tuple[str, str]], source: str, shown: str) -> None:
    with pytest.raises(ServiceException) as error:
        optional_bool(Params(pairs), "updateSupport")
    assert message(error) == (
        "请求参数类型错误:Method parameter 'updateSupport': Failed to convert value of type "
        f"'{source}' to required type 'java.lang.Boolean'; Invalid boolean value [{shown}]"
    )
