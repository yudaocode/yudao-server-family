"""Java 对象模型（framework.common.util.json）：数字类型与写出边界、toString、读取上限与根值之后的内容。站内信的 55 条
实跑对照在 tests/system/test_notify_params.py。"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.framework.common.util.json import (
    MAX_DEPTH,
    JsonValueError,
    NumberText,
    from_body,
    object_string,
    parse_first,
    write_json,
)
from app.framework.web.encoding import RawJson, dumps, to_jsonable


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (2**31 - 1, "2147483647"),
        (2**31, "2147483648"),
        (9007199254740990, "9007199254740990"),
        (9007199254740991, '"9007199254740991"'),
        (-9007199254740991, '"-9007199254740991"'),
        (2**63 - 1, '"9223372036854775807"'),
        (-(2**63), '"-9223372036854775808"'),
        # BigInteger 照写数字
        (2**63, "9223372036854775808"),
        (-(2**63) - 1, "-9223372036854775809"),
        (float("inf"), '"Infinity"'),
        (float("-inf"), '"-Infinity"'),
        (-0.0, "-0.0"),
        (100.0, "100.0"),
        (1e-4, "1.0E-4"),
        (True, "true"),
        ("a\u0001", '"a\\u0001"'),
    ],
)
def test_write_json_scalars(value: object, expected: str) -> None:
    assert write_json(value) == expected  # type: ignore[arg-type]


def test_write_json_and_object_string_nested() -> None:
    value = {"b": [1, "x", None, {"c": 2.5}], "a": {}, "n": None}
    assert write_json(value) == '{"b":[1,"x",null,{"c":2.5}],"a":{},"n":null}'
    assert object_string(value) == "{b=[1, x, null, {c=2.5}], a={}, n=null}"
    assert object_string(None) == "null"
    assert object_string(False) == "false"


def test_from_body_numbers() -> None:
    assert from_body({"a": Decimal("1.50"), "b": Decimal("1E400"), "c": Decimal("-0.0"), "d": 7}) == {
        "a": 1.5,
        "b": float("inf"),
        "c": -0.0,
        "d": 7,
    }
    with pytest.raises(JsonValueError):
        from_body(int("9" * 1001))
    with pytest.raises(JsonValueError):
        from_body(Decimal("1." + "0" * 1000))


def test_depth_limit() -> None:
    # 恰好 1000 层数组可以读，再多一层（或外层已有一层）超出上限
    nested: object = 1
    for _ in range(MAX_DEPTH):
        nested = [nested]
    assert from_body(nested, depth=0) is not None
    with pytest.raises(JsonValueError):
        from_body([nested], depth=0)
    with pytest.raises(JsonValueError):
        from_body(nested, depth=1)


def test_parse_first() -> None:
    assert parse_first(' {"a": -0, "a": 2, "b": 1e2} trailing') == {"a": 2, "b": 100.0}
    assert list(parse_first('{"b": 1, "a": 2, "b": 3}')) == ["b", "a"]
    raw = parse_first("[1.0, -0, 12]", keep_number_text=True)
    assert raw == ["1.0", "-0", "12"] and all(isinstance(item, NumberText) for item in raw)
    assert parse_first("1 x") == 1
    assert parse_first("null ]") is None
    for text in ("", "  ", "1x", "nullx", "NaN", "[1", '"\u0001"'):
        with pytest.raises(JsonValueError):
            parse_first(text)


def test_raw_json_in_response() -> None:
    assert dumps({"a": RawJson('{"x":"9007199254740991","y":1.0E7}'), "b": [RawJson("null")]}) == (
        b'{"a":{"x":"9007199254740991","y":1.0E7},"b":[null]}'
    )
    # 与占位标记长得一样的普通字符串不受影响
    assert json.loads(dumps({"a": "rawjson0", "b": RawJson("1")})) == {"a": "rawjson0", "b": 1}
    with pytest.raises(TypeError):
        to_jsonable(RawJson("1"))
