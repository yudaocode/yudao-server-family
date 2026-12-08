"""framework.ip：地区树与格式化、IP 查地区编号，对照 Java 实跑（规则与样本同 Go 参照 `framework/ip`）。

fixtures/ip 原样复制自 go/internal/framework/ip/testdata：java.tsv 是 Java 9be291b8 的 IPUtils#getAreaId（ip2region
2.7.0、JDK 17.0.17）对 cases.tsv 196 条输入（十六进制 UTF-8）的实跑结果；digits-jdk17.txt 是 JDK 17.0.17 枚举的
Character#digit(c, 10) 认可的 BMP 数字段（各段 0 的码点与总数）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.framework import ip
from app.framework.web.body import parse_decimal_int

FIXTURES = Path(__file__).parent / "fixtures" / "ip"


def read_tsv(name: str) -> list[list[str]]:
    return [line.split("\t") for line in (FIXTURES / name).read_text(encoding="utf-8").splitlines()]


def java_kind(error: ip.IpLookupError) -> str:
    """checkIP 的段数与取值上限是 Exception，其余是 NumberFormatException。"""
    message = str(error)
    if message.startswith(("invalid ip address", "ip part")):
        return "Exception"
    return "NumberFormatException"


def test_matches_java() -> None:
    cases, expected = read_tsv("cases.tsv"), read_tsv("java.tsv")
    assert len(cases) == 196 and len(expected) == 196
    mismatches = []
    for row, want in zip(cases, expected, strict=True):
        assert row[0] == want[0]
        text = bytes.fromhex(row[1]).decode("utf-8")
        try:
            got = f"OK\t{ip.get_area_id(text)}"
        except ip.IpLookupError as error:
            got = f"ERR\t{java_kind(error)}"
        if got != f"{want[1]}\t{want[2]}":
            mismatches.append((row[0], text, got, want[1:]))
    assert mismatches == []


def test_bmp_decimal_digits_match_jdk17() -> None:
    """parse_decimal_int 用 unicodedata 判断数字：BMP 内的数字段与 JDK 17 的 Character#digit 一致（37 段、370 个）。"""
    rows = [row[0] for row in read_tsv("digits-jdk17.txt")]
    assert rows[-1] == "count=370"
    java_zeros = [int(text, 16) for text in rows[:-1]]
    digits = [code for code in range(0x10000) if chr(code).isdecimal()]
    assert len(digits) == 370
    assert [code for code in digits if chr(code).isdecimal() and int(chr(code)) == 0] == java_zeros


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("0", 0),
        ("-0", 0),
        ("+7", 7),
        ("007", 7),
        ("2147483647", 2147483647),
        ("-2147483648", -2147483648),
        ("٣", 3),
        ("１２", 12),
        ("+０", 0),
        ("00000000000000000002147483647", 2147483647),
    ],
)
def test_parse_int_accepts(text: str, value: int) -> None:
    assert parse_decimal_int(text, -(1 << 31), (1 << 31) - 1) == value


@pytest.mark.parametrize(
    "text",
    ["", "+", "-", "2147483648", "-2147483649", "1 ", " 1", "1.0", "++1", "+-1", "\U0001d7cf", "99999999999"],
)
def test_parse_int_rejects(text: str) -> None:
    assert parse_decimal_int(text, -(1 << 31), (1 << 31) - 1) is None


def test_areas() -> None:
    china = ip.get_area(ip.ID_CHINA)
    assert china is not None and china.name == "中国"
    assert china.parent is not None and china.parent.id == ip.ID_GLOBAL
    assert len(china.children) == 34
    first = china.children[0]
    assert (first.id, first.name, first.type) == (110000, "北京市", 2)
    assert ip.get_area(999999) is None
    cases = {
        310106: "上海市 上海市 静安区",
        110101: "北京市 北京市 东城区",
        110000: "北京市",
        166: "美国",
        ip.ID_CHINA: "中国",
        ip.ID_GLOBAL: "全球",
    }
    for area_id, want in cases.items():
        assert ip.format_area(area_id) == want
    assert ip.format_area(999999) is None


def test_check_ip_messages() -> None:
    messages = {
        "1.2.3": "invalid ip address `1.2.3`",
        "1.2.3.256": "ip part `256` should be less then 256",
        "1.2.3.a": 'For input string: "a"',
    }
    for text, message in messages.items():
        with pytest.raises(ip.IpLookupError) as raised:
            ip.get_area_id(text)
        assert str(raised.value) == message
    # 末尾的空段丢弃（String#split），首尾不大于 U+0020 的字符去掉
    assert ip.get_area_id("\t8.8.8.8..\n") == 166
