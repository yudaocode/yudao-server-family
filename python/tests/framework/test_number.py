"""Java double、float 的取值规则（app.framework.common.util.number）。期望值来自固定 Java 9be291b8 的实跑：请求体
（fixtures/decimal_notnull_java_probe.tsv，Jackson 2.21.4）、生成接口写库读回（python/AGENTS.md 第 13 节），以及 JDK 17
`Float.parseFloat`、`Double.valueOf` 的已知结果。"""

from __future__ import annotations

import math
import struct

import pytest

from app.framework.common.util.number import float32_text, parse_float, round_float32


def _single(value: float) -> float:
    result: float = struct.unpack("f", struct.pack("f", value))[0]
    return result


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("3.5", 3.5),
        ("0.1", _single(0.1)),
        ("0.123456789", _single(0.123456789)),
        ("1e30", _single(1e30)),
        ("3.4028235e38", _single(3.4028235e38)),  # Float.MAX_VALUE
        ("3.4028236e38", math.inf),  # 探针：Infinity
        ("1e39", math.inf),
        ("-1e39", -math.inf),
        ("1.4e-45", 2.0**-149),  # 最小的次正规数
        ("0.1e-45", 0.0),  # 探针：0.0
        ("12345678901234567890.123456789", _single(1.2345679e19)),  # 探针：1.2345679E19
        # 十进制直接舍入到单精度，不经 double 两次舍入：1 + 2^-24 + 2^-60 先到 double 是平局（取偶到 1.0），直接舍入
        # 是略大于平局，进到 1 + 2^-23
        ("1.000000059604644776655572905018925666809082031250", 1 + 2.0**-23),
        ("1e2147483648", math.inf),
        ("1e-2147483649", 0.0),
    ],
)
def test_round_float32(text: str, expected: float) -> None:
    assert round_float32(text) == expected


def test_float32_text_java_digits() -> None:
    for text in (
        "0.1",
        "3.5",
        "1.4e-45",
        "-1.4e-45",
        "2.8e-45",
        "0.12345679",
        "1e+30",
        "3.4028235e+38",
        "1.2345679e+19",
    ):
        assert float32_text(round_float32(text)) == text
    assert float32_text(math.inf) == "inf" and float32_text(0.0) == "0.0"


@pytest.mark.parametrize(
    ("text", "single", "expected"),
    [
        ("2.5", False, 2.5),
        ("1.5d", False, 1.5),
        ("1.5F", True, 1.5),
        ("1.e5", False, 100000.0),
        (".5", False, 0.5),
        ("+1", False, 1.0),
        ("1e400", False, math.inf),
        ("-1e400", False, -math.inf),
        ("1e-400", False, 0.0),
        ("Infinity", False, math.inf),
        ("-Infinity", True, -math.inf),
        ("0x1.8p1", False, 3.0),
        ("0x1.8p1f", True, 3.0),
        ("0x1p-149", True, 2.0**-149),
        ("0x1p-150", True, 0.0),  # 平局取偶到 0
        ("0x1p128", True, math.inf),
        ("0x1p99999", False, math.inf),
        ("0x1p-99999", False, 0.0),
        # 指数超出 int：FloatingDecimal 按指数正负直接为 ±Infinity、±0.0；超长指数不触发整数位数上限（R1-DEEPSEEK-02）
        ("0x1p2147483647", False, math.inf),
        ("0x1p2147483648", True, math.inf),
        ("-0x1p-2147483648", False, -0.0),
        ("0x1p" + "0" * 5000 + "1", False, 2.0),
        ("0x1p-" + "0" * 5000 + "1", True, 0.5),
        ("0x1p+" + "0" * 5000, True, 1.0),
        ("0x1p" + "9" * 5000, False, math.inf),
        ("-0x1p-" + "9" * 5000, True, -0.0),
        ("0x0p" + "9" * 5000, False, 0.0),
        ("0.1", True, _single(0.1)),
    ],
)
def test_parse_float(text: str, single: bool, expected: float) -> None:
    assert parse_float(text, single) == expected


def test_parse_float_rejects() -> None:
    assert math.isnan(parse_float("NaN", single=False) or 0.0)
    for text in ("abc", "", "1,5", "0x1.8", "0x.p1", "1e", "INF", "nan", "1.5dd", "1_0"):
        assert parse_float(text, single=False) is None, text
