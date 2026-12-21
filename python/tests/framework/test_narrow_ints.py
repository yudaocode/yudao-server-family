"""生成代码的 Short、Byte 字段（评审 R1-GLM-01）。

请求体按 Jackson 2.21.4 NumberDeserializers（ParserBase#getShortValue、getByteValue 与 StdDeserializer#_shortOverflow、
_byteOverflow）；查询参数按 Spring NumberUtils#parseNumber（Short.valueOf、Short.decode 与 Byte 同名方法，
JDK 17 NumberFormatException 的消息）。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.framework.common.exception import ServiceException
from app.framework.web.body import FieldType, convert_scalar
from app.framework.web.params import INT8_RANGE, INT16_RANGE, parse_narrow


@pytest.mark.parametrize(
    ("field_type", "value", "expected"),
    [
        (FieldType.SHORT, 32767, 32767),
        (FieldType.SHORT, -32768, -32768),
        (FieldType.SHORT, Decimal("32767.9"), 32767),
        (FieldType.SHORT, " 12 ", 12),
        (FieldType.SHORT, "", None),
        (FieldType.SHORT, "null", None),
        (FieldType.BYTE, 127, 127),
        (FieldType.BYTE, -128, -128),
        # Jackson 同时接受无符号写法，按 (byte) 回绕
        (FieldType.BYTE, 200, -56),
        (FieldType.BYTE, 255, -1),
        (FieldType.BYTE, "255", -1),
    ],
)
def test_body_narrow_values(field_type: FieldType, value: object, expected: int | None) -> None:
    assert convert_scalar(field_type, value, str(value), "f") == expected


@pytest.mark.parametrize(
    ("field_type", "value"),
    [(FieldType.SHORT, 32768), (FieldType.SHORT, -32769), (FieldType.BYTE, 256), (FieldType.BYTE, -129)],
)
def test_body_number_overflow_is_input_coercion(field_type: FieldType, value: int) -> None:
    # 与 Integer 的 JSON 数字越界同类（InputCoercionException，不是 InvalidFormat）
    with pytest.raises(ValueError, match="超出"):
        convert_scalar(field_type, value, str(value), "f")


@pytest.mark.parametrize(
    ("field_type", "text", "shown"),
    [(FieldType.SHORT, "40000", "40000"), (FieldType.SHORT, " 1.5 ", "1.5"), (FieldType.BYTE, "256", "256")],
)
def test_body_string_failure_is_invalid_format(field_type: FieldType, text: str, shown: str) -> None:
    with pytest.raises(ServiceException) as error:
        convert_scalar(field_type, text, text, "f")
    assert (error.value.code, error.value.msg) == (400, "请求参数类型错误:" + shown)


def test_body_rejects_boolean() -> None:
    with pytest.raises(ServiceException) as error:
        convert_scalar(FieldType.SHORT, True, "true", "f")
    assert error.value.msg == "请求参数类型错误:f"


@pytest.mark.parametrize(
    ("text", "bounds", "expected"),
    [
        ("32767", INT16_RANGE, (32767, "")),
        ("+5", INT16_RANGE, (5, "")),
        ("0x7FFF", INT16_RANGE, (32767, "")),
        ("-#10", INT16_RANGE, (-16, "")),
        ("32768", INT16_RANGE, (None, 'Value out of range. Value:"32768" Radix:10')),
        ("0x8000", INT16_RANGE, (None, "Value 32768 out of range from input 0x8000")),
        ("abc", INT16_RANGE, (None, 'For input string: "abc"')),
        ("99999999999", INT16_RANGE, (None, 'For input string: "99999999999"')),
        ("0xZZ", INT16_RANGE, (None, 'For input string: "ZZ" under radix 16')),
        # 查询参数的 Byte.valueOf 不接受无符号写法
        ("128", INT8_RANGE, (None, 'Value out of range. Value:"128" Radix:10')),
        ("0xFF", INT8_RANGE, (None, "Value 255 out of range from input 0xFF")),
        ("-128", INT8_RANGE, (-128, "")),
    ],
)
def test_query_parse_narrow(text: str, bounds: tuple[int, int], expected: tuple[int | None, str]) -> None:
    assert parse_narrow(text, *bounds) == expected
