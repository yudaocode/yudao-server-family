"""JSON 请求体的 Jackson 兼容转换（规则与 Go web.DecodeJSON 的实跑清单一致）。"""

import time

import pytest

from app.framework.exception import ServiceException
from app.framework.web.body import JavaType, JsonSyntaxError, decode_object, is_json_content_type, parse_java_int

FIELDS = {"name": JavaType.STRING, "count": JavaType.INTEGER, "id": JavaType.LONG, "flag": JavaType.BOOLEAN}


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
    assert parse_java_int("0000000000000000000012", -(2**31), 2**31 - 1) == 12
    assert parse_java_int("-2147483648", -(2**31), 2**31 - 1) == -(2**31)
    assert parse_java_int("+" + chr(0x0661) + chr(0x0662), -(2**31), 2**31 - 1) == 12  # 阿拉伯-印度数字
    assert parse_java_int("2147483648", -(2**31), 2**31 - 1) is None
    assert parse_java_int("-", -(2**31), 2**31 - 1) is None
    assert parse_java_int(chr(0x1D7CE), -(2**31), 2**31 - 1) is None  # 增补平面的数字是代理对，Java 不认
    huge = "9" * 200_000
    started = time.perf_counter()
    assert parse_java_int(huge, -(2**63), 2**63 - 1) is None
    assert time.perf_counter() - started < 0.5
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


def test_json_content_type() -> None:
    assert is_json_content_type("application/json;charset=UTF-8")
    assert is_json_content_type("application/vnd.api+json")
    assert not is_json_content_type("text/plain")
    assert not is_json_content_type(None)
