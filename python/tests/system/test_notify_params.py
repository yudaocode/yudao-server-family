"""站内信发送的各步与 Java 实跑对照：请求体里 templateParams 的读取与报错、模板内容的参数名、参数缺失校验、
StrUtil.format 的结果、写库的 JSON 与读回后响应的 JSON。

`fixtures/notify_send_probe.jsonl` 由 Go 参照 `go/internal/system/notify/probe_test.go`（NotifyProbe 在 JDK 17、
Jackson 2.21.4、hutool-all 5.8.48 上实跑生成）逐条转换而来，55 条。knownDouble 的一条是 JDK 17 `Double#toString`
不是最短十进制的已知差异（1e23），只比对参数名与缺失校验。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.util.json import from_body, write_json
from app.framework.web.body import FieldType, decode_object
from app.system.notify.params import (
    ParamsColumnError,
    TemplateParamsColumnError,
    decode_params,
    decode_template_params,
    encode_params,
    format_notify_template_content,
    parse_template_content_params,
)

PROBE = Path(__file__).parent / "fixtures" / "notify_send_probe.jsonl"
# 用例里有 U+2028、U+0085 等原样字符，str.splitlines 会把它们也当换行，只按 \n 分行
CASES: list[dict[str, Any]] = [json.loads(line) for line in PROBE.read_text("utf-8").split("\n") if line]


def test_probe_size() -> None:
    assert len(CASES) == 55


@pytest.mark.parametrize("case", CASES, ids=[str(index) for index in range(len(CASES))])
def test_send_matches_java(case: dict[str, Any]) -> None:
    assert parse_template_content_params(case["content"]) == case["params"]
    try:
        body = decode_object(case["body"].encode("utf-8"), {"templateParams": FieldType.MAP})
    except ServiceException as error:
        assert error.msg == case["result"]
        return
    assert case["result"] in ("ok", "null"), case
    raw = body.get("templateParams")
    if case["result"] == "null":
        assert raw is None
        return
    params = from_body(raw)
    assert isinstance(params, dict)
    missing = next((key for key in case["params"] if params.get(key) is None), "")
    assert missing == case["missing"]
    if case.get("knownDouble"):
        return
    assert format_notify_template_content(case["content"], params) == case["formatted"]
    stored = write_json(params)
    assert stored == case["stored"]
    assert write_json(decode_template_params(stored)) == case["response"]


def test_params_column_encode() -> None:
    assert encode_params(["a", 'b"c', " \t"]) == '["a","b\\"c"," \\t"]'
    assert encode_params([]) == "[]"


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        ('["a","b\\"c"," \\t"]', ["a", 'b"c', " \t"]),
        ("[1,true,null]", ["1", "true", None]),
        ('[1.0,false,"x"]', ["1.0", "false", "x"]),
        (" [ 1E5 , -0 ,12345678901234567890] ", ["1E5", "-0", "12345678901234567890"]),
        ("[]", []),
        ("null", None),
        ("", None),
        ("  \t\n", None),
        # Character.isWhitespace：U+001C 算空白，U+00A0 不算
        (chr(0x1C), None),
        # 第一个根值之后的文本与第二个根值忽略（Jackson 2.21.4 实跑）
        ('["a"] ignored', ["a"]),
        ('["a"] ["b"]', ["a"]),
        ("[7, true, null] trailing", ["7", "true", None]),
        ("[1.50]{", ["1.50"]),
        ("null x", None),
    ],
)
def test_params_column_decode(column: str, expected: list[str | None] | None) -> None:
    assert decode_params(column) == expected


@pytest.mark.parametrize("column", ["[{}]", "[[1]]", '{"a":1}', chr(0xA0), '[{}] ["a"]', "[1", "nullx"])
def test_params_column_decode_errors(column: str) -> None:
    with pytest.raises(ParamsColumnError):
        decode_params(column)


def test_template_params_column() -> None:
    assert decode_template_params(None) is None
    assert decode_template_params(" ") is None
    assert decode_template_params("null") is None
    assert decode_template_params('{"a":1} x') == {"a": 1}
    for column in ("[1]", '"a"', "1", "{"):
        with pytest.raises(TemplateParamsColumnError):
            decode_template_params(column)


def test_format_skips_null_and_handles_empty() -> None:
    assert format_notify_template_content("{a}{b}", None) == "{a}{b}"
    assert format_notify_template_content("{a}{b}", {}) == "{a}{b}"
    assert format_notify_template_content("{a}{b}", {"a": None, "b": 1}) == "{a}1"
