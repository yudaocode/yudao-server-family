"""JSON 请求体的 Jackson 兼容转换（规则与 Go web.DecodeJSON 的实跑清单一致）。"""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.util.text import split_trim
from app.framework.web.body import (
    FieldType,
    JsonSyntaxError,
    array_elements,
    decode_nested_object,
    decode_object,
    is_json_content_type,
    iter_object,
    parse_decimal_int,
)

FIELDS = {"name": FieldType.STRING, "count": FieldType.INTEGER, "id": FieldType.LONG, "flag": FieldType.BOOLEAN}


def decode(text: str | bytes) -> dict[str, object]:
    return decode_object(text.encode("utf-8") if isinstance(text, str) else text, FIELDS)


def service_error(text: str | bytes) -> str:
    with pytest.raises(ServiceException) as caught:
        decode(text)
    assert caught.value.code == 400
    return caught.value.msg


def test_string_field_keeps_text_and_converts_scalars() -> None:
    assert decode('{"name":"null"}') == {"name": "null"}
    assert decode('{"name":""}') == {"name": ""}
    assert decode('{"name":1.50}') == {"name": "1.50"}
    assert decode('{"name":-0}') == {"name": "-0"}
    assert decode('{"name":1e2}') == {"name": "1e2"}
    assert decode('{"name":true}') == {"name": "true"}
    assert decode('{"name":null}') == {"name": None}
    assert service_error('{"name":{"x":1}}') == "请求参数类型错误:name"
    assert service_error('{"name":[1]}') == "请求参数类型错误:name"


def test_integer_and_long_fields() -> None:
    assert decode('{"count":" 12 ","id":"-9"}') == {"count": 12, "id": -9}
    assert decode('{"count":"","id":"null"}') == {"count": None, "id": None}
    assert decode('{"count":"' + chr(0xFF11) + chr(0xFF12) + '"}') == {"count": 12}  # 全角数字算十进制数字
    assert decode('{"count":2.9,"id":-2.9}') == {"count": 2, "id": -2}
    assert decode('{"count":1e2}') == {"count": 100}
    assert decode('{"id":9223372036854775807.0}') == {"id": 2**63 - 1}
    assert service_error('{"count":" 1.5 "}') == "请求参数类型错误:1.5"
    assert service_error('{"count":"0x10"}') == "请求参数类型错误:0x10"
    assert service_error('{"count":"2147483648"}') == "请求参数类型错误:2147483648"
    assert service_error('{"count":true}') == "请求参数类型错误:count"
    with pytest.raises(ValueError):
        decode('{"count":2147483648}')
    with pytest.raises(ValueError):
        decode('{"count":2147483647.5}')


def test_integer_text_is_parsed_with_bounded_work() -> None:
    """Integer.parseInt 逐位累加、越界即停：超长数字串很快被拒，不做大整数转换。"""
    assert parse_decimal_int("0000000000000000000012", -(2**31), 2**31 - 1) == 12
    assert parse_decimal_int("-2147483648", -(2**31), 2**31 - 1) == -(2**31)
    assert parse_decimal_int("+" + chr(0x0661) + chr(0x0662), -(2**31), 2**31 - 1) == 12  # 阿拉伯-印度数字
    assert parse_decimal_int("2147483648", -(2**31), 2**31 - 1) is None
    assert parse_decimal_int("-", -(2**31), 2**31 - 1) is None
    assert parse_decimal_int(chr(0x1D7CE), -(2**31), 2**31 - 1) is None  # 增补平面的数字是代理对，Java 不认
    huge = "9" * 200_000
    started = time.thread_time()  # CPU 时间，不受主机负载影响
    assert parse_decimal_int(huge, -(2**63), 2**63 - 1) is None
    assert time.thread_time() - started < 0.5
    # 超过 Python int 字符串转换上限（4300 位）的输入同样按业务异常，不变成系统异常
    assert service_error('{"count":"' + "9" * 5_000 + '"}') == "请求参数类型错误:" + "9" * 5_000
    assert decode('{"count":"' + "0" * 50_000 + "1" + '"}') == {"count": 1}


def test_boolean_field() -> None:
    assert decode('{"flag":"TRUE"}') == {"flag": True}
    assert decode('{"flag":" false "}') == {"flag": False}
    assert decode('{"flag":0}') == {"flag": False}
    assert decode('{"flag":123456789012345678901234567890}') == {"flag": True}
    assert decode('{"flag":""}') == {"flag": None}
    assert service_error('{"flag":"tRue"}') == "请求参数类型错误:tRue"
    assert service_error('{"flag":"1"}') == "请求参数类型错误:1"
    assert service_error('{"flag":1.0}') == "请求参数类型错误:flag"


def test_document_order_first_error_wins_and_later_input_is_not_parsed() -> None:
    assert service_error('{"name":{"x":1}, garbage') == "请求参数类型错误:name"
    assert decode('{"count":1,"count":2}') == {"count": 2}
    assert service_error('{"count":"x","count":2}') == "请求参数类型错误:x"
    # 根对象之后的输入不解析
    assert decode('{"count":1} garbage') == {"count": 1}
    # 未知成员忽略，但仍须是合法 JSON
    assert decode('{"other":{"a":[1,2]},"count":3}') == {"count": 3}
    with pytest.raises(JsonSyntaxError):
        decode('{"other":{"a":[1,}}')


def test_empty_blank_null_and_non_object_bodies() -> None:
    assert service_error(b"") == "请求参数类型错误: request body 缺失"
    assert service_error("null") == "请求参数类型错误: request body 缺失"
    assert service_error(" \n\t") == "请求参数类型错误"
    assert service_error("[1]") == "请求参数类型错误"
    assert service_error('"x"') == "请求参数类型错误"
    assert decode(b'\xef\xbb\xbf{"count":1}') == {"count": 1}
    for text in ("{", '{"a":1,}', "{'a':1}", '{"count":NaN}', "x"):
        with pytest.raises(JsonSyntaxError):
            decode(text)
    with pytest.raises(JsonSyntaxError):
        decode(b'{"name":"\xff"}')


def test_root_scalar_follows_first_jackson_token() -> None:
    """根值不是对象时按 Jackson 读到的第一个记号（公共 E2E test_json_root 的 root_probe 与 MockMvc 实跑）。"""
    for text in ("null {}", "null{}"):
        assert service_error(text) == "请求参数类型错误: request body 缺失"
    for text in ("true {}", "7 {}", '"sample" {}', "false]", "-1.5e3\t{}", "[", '["sample"', "[{}", "[]]"):
        assert service_error(text) == "请求参数类型错误", text
    for text in ('""', '" " {}'):
        assert service_error(text) == "请求参数类型错误:", text
    for text in ("7{}", "01 {}", "truex", "true中", '"open', "1" * 1001):
        with pytest.raises(JsonSyntaxError):
            decode(text)


def test_container_mismatch_is_reported_before_later_syntax_error() -> None:
    """成员值以 [、{ 开始而字段不收这种容器时，在起始记号上报类型错误，之后的语法错误读不到。"""
    fields = {"name": FieldType.STRING, "ids": FieldType.LONG_LIST, "tags": FieldType.STRING_LIST}

    def error(text: str) -> str:
        with pytest.raises(ServiceException) as caught:
            decode_object(text.encode("utf-8"), fields)
        return caught.value.msg

    assert error('{"name":[]') == "请求参数类型错误:name"
    assert error('{"name":{"a":1') == "请求参数类型错误:name"
    assert error('{"ids":{') == "请求参数类型错误:ids"
    assert error('{"name":"a","tags":{') == "请求参数类型错误:tags"
    # 集合字段收 [，数组里的语法错误照常是系统异常；未知字段同样
    for text in ('{"ids":[1,', '{"other":[', '{"name":"a"'):
        with pytest.raises(JsonSyntaxError):
            decode_object(text.encode("utf-8"), fields)


def test_number_longer_than_1000_chars_is_rejected_even_in_unknown_fields() -> None:
    """StreamReadConstraints maxNumberLength 1000：未知字段里的长数字同样失败，先出现的绑定错误优先。"""
    digits = "1" * 1001
    with pytest.raises(JsonSyntaxError):
        decode('{"count":1,"other":' + digits + "}")
    with pytest.raises(JsonSyntaxError):
        decode('{"other":{"a":[' + digits + "]}}")
    assert service_error('{"count":"c","other":' + digits + "}") == "请求参数类型错误:c"
    assert decode('{"name":"' + digits + '","other":' + "1" * 1000 + "}") == {"name": digits}


def test_string_list_blank_text_fails_coercion_with_empty_value() -> None:
    """List<String> 收到空串或空白串：InvalidFormatException 原值为空串；其它标量报字段路径（Set<Long> 见上）。"""
    fields = {"uris": FieldType.NULLABLE_STRING_LIST, "names": FieldType.STRING_LIST}
    for text, message in (
        ('{"uris":""}', "请求参数类型错误:"),
        ('{"uris":" \\t"}', "请求参数类型错误:"),
        ('{"names":""}', "请求参数类型错误:"),
        ('{"uris":"https://example.com"}', "请求参数类型错误:uris"),
        ('{"uris":1}', "请求参数类型错误:uris"),
    ):
        with pytest.raises(ServiceException) as caught:
            decode_object(text.encode("utf-8"), fields)
        assert caught.value.msg == message, text


def test_json_content_type() -> None:
    assert is_json_content_type("application/json;charset=UTF-8")
    assert is_json_content_type("application/vnd.api+json")
    assert not is_json_content_type("text/plain")
    assert not is_json_content_type(None)


def test_long_list_field_keeps_null_members_in_place() -> None:
    fields = {"menuIds": FieldType.LONG_LIST}

    def decode_list(text: str) -> object:
        return decode_object(text.encode("utf-8"), fields).get("menuIds", "缺省")

    assert decode_list('{"menuIds":[1," 2 ",null,"",3.9,"null"]}') == [1, 2, None, None, 3, None]
    assert decode_list('{"menuIds":null}') is None
    assert decode_list('{"menuIds":[]}') == []
    assert decode_list("{}") == "缺省"
    for text, message in (
        ('{"menuIds":1}', "请求参数类型错误:menuIds"),
        ('{"menuIds":""}', "请求参数类型错误:menuIds"),
        ('{"menuIds":[1,true]}', "请求参数类型错误:menuIds[1]"),
        ('{"menuIds":[[1]]}', "请求参数类型错误:menuIds[0]"),
        ('{"menuIds":[" x "]}', "请求参数类型错误:x"),
    ):
        with pytest.raises(ServiceException) as caught:
            decode_list(text)
        assert caught.value.msg == message
    with pytest.raises(ValueError, match="超出 Long 范围"):
        decode_list('{"menuIds":[9223372036854775808]}')


SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_date_time_field_follows_timestamp_deserializer() -> None:
    fields = {"expireTime": FieldType.DATE_TIME}

    def decode_time(text: str) -> object:
        return decode_object(text.encode("utf-8"), fields, SHANGHAI).get("expireTime", "缺省")

    expected = datetime(2099, 1, 1, tzinfo=SHANGHAI)
    # 毫秒时间戳（数字或数字串）按服务时区
    assert decode_time('{"expireTime":4070880000000}') == expected
    assert decode_time('{"expireTime":" 4070880000000 "}') == expected
    assert decode_time('{"expireTime":"-1000"}') == datetime(1970, 1, 1, 7, 59, 59, tzinfo=SHANGHAI)
    # ISO-8601：不带偏移按服务时区，带偏移换算到服务时区
    assert decode_time('{"expireTime":"2099-01-01T00:00"}') == expected
    assert decode_time('{"expireTime":"2098-12-31T16:00:00Z"}') == expected
    # 纳秒按 Connector/J、pgjdbc 写库的规则四舍五入到微秒（第 7 位 ≥5 进位，可跨午夜；固定 Java 两库 HTTP + JDBC
    # 实测，python/AGENTS.md 第 13 节）
    assert decode_time('{"expireTime":"2098-12-31T17:00:00.123456789+01:00"}') == expected.replace(microsecond=123457)
    assert decode_time('{"expireTime":"2099-01-01T00:00:00.1234564"}') == expected.replace(microsecond=123456)
    assert decode_time('{"expireTime":"2098-12-31T23:59:59.9999995"}') == expected
    assert decode_time('{"expireTime":"2098-12-31T15:59:59.9999995Z"}') == expected
    assert decode_time('{"expireTime":"2099-01-01T00:00:00."}') == expected  # 小数点后可以没有数字
    # 进位到 10000 年：Java 写 MySQL 报 22001、写 PostgreSQL 存成 +10000-01-01，Python 表示不了，按系统异常
    with pytest.raises(ValueError, match="expireTime"):
        decode_time('{"expireTime":"9999-12-31T23:59:59.9999995"}')
    assert decode_time('{"expireTime":"9999-12-31T23:59:59.9999994"}') == datetime(
        9999, 12, 31, 23, 59, 59, 999999, tzinfo=SHANGHAI
    )
    # ISO_DATE_TIME：T、Z 不区分大小写（须含大写 T 才走 ISO），偏移 ±HH:MM[:SS] 不超过 ±18:00，可带区域名
    # （区分大小写，偏移对该地无效时用该地的偏移）；先换算到服务时区、再按微秒舍入（评审 R1-NEON-03）
    assert decode_time('{"expireTime":"2098-12-31T16:00:00z"}') == expected
    assert decode_time('{"expireTime":"2098-12-31T15:59:30-00:00:30"}') == expected
    assert decode_time('{"expireTime":"2099-01-01T00:00+08:00[Asia/Shanghai]"}') == expected
    assert decode_time('{"expireTime":"2099-01-01T00:00+09:00[Asia/Shanghai]"}') == expected
    assert decode_time('{"expireTime":"2098-12-31T16:00Z[UTC]"}') == expected
    for text in (
        "2099-01-01T00:00+18:01",
        "2099-01-01T00:00+08:60",
        "2099-01-01T00:00+8:00",
        "2099-01-01T00:00+08:00[asia/shanghai]",
        "2099-01-01T00:00+08:00[Nowhere/City]",
        "2099-01-01T00:00[Asia/Shanghai]",
    ):
        with pytest.raises(ValueError, match="expireTime"):
            decode_time(f'{{"expireTime":"{text}"}}')
    # 小写 t 不走 ISO（Java 按大写 T 判断，Hutool 也解析不了，系统异常）
    with pytest.raises(ValueError, match="expireTime"):
        decode_time('{"expireTime":"2099-01-01t00:00:00"}')
    # 常见日期格式
    for text in ("2099-01-01 00:00:00", "2099-01-01 00:00", "2099-01-01", "2099/01/01 00:00:00", "2099/01/01"):
        assert decode_time(f'{{"expireTime":"{text}"}}') == expected
    # 空白与 null 为 null
    assert decode_time('{"expireTime":" "}') is None
    assert decode_time('{"expireTime":null}') is None
    assert decode_time("{}") == "缺省"
    # 无法解析按系统异常，信息只带字段路径
    for text in ('"x"', "true", '"2099-13-01"', '"2099-01-01Tx"', "1.5", "[1]", '"99999999999999999999"'):
        with pytest.raises(ValueError, match="expireTime") as caught:
            decode_time(f'{{"expireTime":{text}}}')
        assert "2099" not in str(caught.value)


def test_string_list_field_rejects_null_members() -> None:
    fields = {"websites": FieldType.STRING_LIST}

    def decode_list(text: str) -> object:
        return decode_object(text.encode("utf-8"), fields).get("websites", "缺省")

    assert decode_list('{"websites":["a.com"," b ",1,true]}') == ["a.com", " b ", "1", "true"]
    assert decode_list('{"websites":[]}') == []
    assert decode_list('{"websites":null}') is None
    with pytest.raises(ValueError, match="null 成员"):
        decode_list('{"websites":["a",null]}')
    for text, message in (
        ('{"websites":"a.com"}', "请求参数类型错误:websites"),
        ('{"websites":[["a"]]}', "请求参数类型错误:websites[0]"),
    ):
        with pytest.raises(ServiceException) as caught:
            decode_list(text)
        assert caught.value.msg == message


def test_split_trim() -> None:
    assert split_trim("a.com, b.com ,, c ", ",") == ["a.com", "b.com", "c"]
    assert split_trim("", ",") == []


def nested_error(call: object) -> str:
    with pytest.raises(ServiceException) as caught:
        assert callable(call)
        call()
    assert caught.value.code == 400
    return caught.value.msg


def test_nested_object_and_array_keep_raw_text_and_paths() -> None:
    """嵌套 VO 与 VO 数组：成员原文保留（String 字段的数字取原文），类型错误的路径带上外层字段。"""
    outer = decode_object(
        b'{"table":{"name":1e2,"count":"7"},"columns":[{"id":"5"}, null ,{"flag":"abc"}],"x":1}',
        {"table": FieldType.RAW, "columns": FieldType.RAW},
    )
    assert list(outer) == ["table", "columns"]
    assert decode_nested_object(outer["table"], FIELDS, ZoneInfo("UTC"), "table") == {"name": "1e2", "count": 7}
    elements = array_elements(outer["columns"], "columns")
    assert [element.value for element in elements] == [{"id": "5"}, None, {"flag": "abc"}]
    assert decode_nested_object(elements[0], FIELDS, ZoneInfo("UTC"), "columns[0]") == {"id": 5}
    # 值无法转换时报原值，结构不匹配时报完整路径
    assert nested_error(lambda: decode_nested_object(elements[2], FIELDS, ZoneInfo("UTC"), "columns[2]")) == (
        "请求参数类型错误:abc"
    )
    bad = decode_object(b'{"columns":[{"count":{"x":1}}]}', {"columns": FieldType.RAW})["columns"]
    first = array_elements(bad, "columns")[0]
    assert nested_error(lambda: decode_nested_object(first, FIELDS, ZoneInfo("UTC"), "columns[0]")) == (
        "请求参数类型错误:columns[0].count"
    )
    scalar = decode_object(b'{"table":"abc","columns":{}}', {"table": FieldType.RAW, "columns": FieldType.RAW})
    assert nested_error(lambda: decode_nested_object(scalar["table"], FIELDS, ZoneInfo("UTC"), "table")) == (
        "请求参数类型错误:table"
    )
    assert nested_error(lambda: array_elements(scalar["columns"], "columns")) == "请求参数类型错误:columns"
    empty = decode_object(b'{"columns":[ ]}', {"columns": FieldType.RAW})["columns"]
    assert array_elements(empty, "columns") == []


def test_iter_object_yields_every_occurrence_lazily() -> None:
    """逐次出现：重复的字段每次都产出（后一次覆盖前一次，含 null），只在取到时才读取后面的成员。"""
    raw = {"table": FieldType.RAW, "columns": FieldType.RAW}
    items = list(iter_object(b'{"table":"abc","x":1,"table":{"name":1},"table":null}', raw))
    assert [(name, member.value) for name, member in items] == [
        ("table", "abc"),
        ("table", {"name": 1}),
        ("table", None),
    ]
    # 前面的成员取到时，后面的语法错误还没有读取
    lazy = iter_object(b'{"table":"abc","columns":[1,}', raw)
    assert next(lazy)[1].value == "abc"
    with pytest.raises(JsonSyntaxError):
        next(lazy)
    assert decode_object(b'{"count":1,"count":null}', FIELDS) == {"count": None}
