"""短信渠道用到的 Java / Hutool 语义（同 Go 参照 `system/sms/map_utils_test.go`）。

`fixtures/sms_hutool_probe.tsv` 原样复制自 Go 参照的 probeData：Java 探针（HutoolProbe、HutoolProbe2、HutoolProbe3、
HuaweiProbe，Hutool 5.8.48、JDK 17、时区 Asia/Shanghai）的实测输出，每行「标签 TAB 输入 TAB 结果…」，非 ASCII 与反斜杠
已转义。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.framework.common.util.json import object_string, parse_first
from app.system.sms.map_utils import (
    BigDec,
    HutoolValue,
    Kind,
    WallClock,
    hash_map_entries,
    hutool_blank,
    hutool_decode_param_map,
    hutool_parse_date,
    hutool_parse_json,
    hutool_quote,
    hutool_trim,
    java_digit,
    java_parse_instant_utc,
    java_parse_integer,
    java_split_space_len,
    java_string_hash,
    java_trim,
    java_url_encode,
    linked_map_entries,
    parse_big_dec,
    percent_code,
    percent_decode,
    string_to_integer,
    sub_after_last_space,
    sub_before_last_space,
)
from app.system.sms.types import JavaError, KeyValue

PROBE = Path(__file__).parent / "fixtures" / "sms_hutool_probe.tsv"
SHANGHAI = ZoneInfo("Asia/Shanghai")
_HEX4 = re.compile(r"[0-9a-fA-F]{4}")
_HEX8 = re.compile(r"[0-9a-fA-F]{8}")


def unescape_probe(text: str) -> str:
    """还原探针的转义：`\\\\` 为反斜杠，`\\uXXXX`、`\\UXXXXXXXX` 为字符（代理项与越界码点同 Go 写成 U+FFFD）。"""
    parts: list[str] = []
    index = 0
    while index < len(text):
        ch = text[index]
        if ch != "\\" or index + 1 >= len(text):
            parts.append(ch)
            index += 1
            continue
        following = text[index + 1]
        if following == "\\":
            parts.append("\\")
            index += 2
            continue
        if following in "uU":
            width = 4 if following == "u" else 8
            digits = text[index + 2 : index + 2 + width]
            pattern = _HEX4 if width == 4 else _HEX8
            if len(digits) == width and pattern.fullmatch(digits):
                code = int(digits, 16)
                parts.append("\ufffd" if 0xD800 <= code <= 0xDFFF or code > 0x10FFFF else chr(code))
                index += 2 + width
                continue
        parts.append("\\")
        index += 1
    return "".join(parts)


def probe_lines(tag: str) -> list[list[str]]:
    lines = []
    for raw in PROBE.read_text(encoding="utf-8").split("\n"):
        parts = raw.split("\t")
        if len(parts) < 2 or parts[0] != tag:
            continue
        lines.append([unescape_probe(part) for part in parts[1:]])
    return lines


def nullable(value: object) -> str:
    return "<null>" if value is None else str(value)


def exception_text(error: JavaError) -> str:
    return "EXC " + error.java_class


def parse_probe_object(value_text: str) -> HutoolValue:
    value = hutool_parse_json('{"v":' + value_text + "}", False).get("v")
    assert value is not None
    return value


def test_hash_map_order_matches_java() -> None:
    lines = probe_lines("HASHMAP_ORDER")
    assert len(lines) >= 10
    for fields in lines:
        keys = fields[0].split(",")
        params = [KeyValue(key, parse_first(str(index))) for index, key in enumerate(keys)]
        got = "".join(f"{entry.key}={object_string(entry.value)}," for entry in hash_map_entries(params))
        assert got == fields[1], fields[0]


def test_java_string_hash_uses_utf16_units() -> None:
    assert java_string_hash("") == 0
    assert java_string_hash("Aa") == java_string_hash("BB") == 2112
    # 增补平面字符按两个代理项计算：31 * 0xD83D + 0xDE00
    assert java_string_hash("\U0001f600") == 31 * 0xD83D + 0xDE00 == 1772899


def test_linked_map_entries_keep_first_position_last_value() -> None:
    params = [KeyValue("a", 1), KeyValue("b", 2), KeyValue("a", 3)]
    got = ",".join(f"{entry.key}={object_string(entry.value)}" for entry in linked_map_entries(params))
    assert got == "a=3,b=2"


def test_hutool_json_writes_like_java() -> None:
    lines = probe_lines("HUTOOL_JSON")
    assert len(lines) == 11
    from app.system.sms.map_utils import from_java_value

    for fields in lines:
        try:
            got = from_java_value(parse_first(fields[0])).write_hutool(True)
        except JavaError as error:
            got = f"EXC {error.java_class}: {error.message}"
        assert got == fields[1], fields[0]


def _extract_parameters(body: str) -> str:
    start = body.index('"parameters":')
    end = body.rfind(',"seq"')
    if end < 0:
        end = len(body) - 1
    return body[start:end]


def test_qiniu_parameters_match_java() -> None:
    """七牛 parameters 的写出：Java 探针里键序取自 HashMap，值为 null 的键与数组里的 null 不写。"""
    from app.system.sms.client import qiniu_send_body

    lines = probe_lines("QINIU_BODY")
    assert len(lines) == 4
    for fields in lines:
        params: list[KeyValue] = []
        if fields[0] != "<empty>":
            value = parse_first(fields[0])
            assert isinstance(value, dict)
            params = [KeyValue(key, item) for key, item in value.items()]
        body = qiniu_send_body("tpl", "", 1, params)
        assert _extract_parameters(body) == _extract_parameters(fields[1]), fields[0]


def test_hutool_getters_match_java() -> None:
    # Hutool 的字符串转数字另有千分位逗号、指数文本等写法，这里不支持，见 string_to_integer
    unsupported = {'"1,234"', '"1e2"'}
    for fields in probe_lines("GETSTR"):
        assert nullable(parse_probe_object(fields[0]).to_str()) == fields[1], fields[0]
    for fields in probe_lines("GETBOOL"):
        flag = parse_probe_object(fields[0]).boolean()
        assert ("<null>" if flag is None else str(flag).lower()) == fields[1], fields[0]
    for fields in probe_lines("GETINT"):
        if fields[0] not in unsupported:
            assert nullable(parse_probe_object(fields[0]).integer()) == fields[1], fields[0]
    for fields in probe_lines("GETLONG"):
        if fields[0] not in unsupported:
            assert nullable(parse_probe_object(fields[0]).long()) == fields[1], fields[0]


def test_hutool_local_date_time_matches_java() -> None:
    now = datetime(2026, 12, 5, 12, 0, 0, tzinfo=SHANGHAI)
    # RFC 2822 写法与公元前后的儒略历换算没有实现；HH:mm:ss 取当天，单独测
    unsupported = {'"Fri Dec 05 04:05:06 CST 2026"', '"0000-00-00 00:00:00"', '"04:05:06"'}
    lines = probe_lines("GETLDT")
    assert len(lines) >= 40
    for fields in lines:
        if fields[0] in unsupported:
            continue
        result = parse_probe_object(fields[0]).local_date_time(SHANGHAI, now)
        assert ("null" if result is None else str(result)) == fields[1], fields[0]
    # HH:mm:ss 取当天（Java 探针当时为 2026-12-06，与运行日期有关，这里固定 now）
    assert str(parse_probe_object('"04:05:06"').local_date_time(SHANGHAI, now)) == "2026-12-05T04:05:06"
    # 毫秒时间戳落在时区里
    assert str(parse_probe_object("1764907506000").local_date_time(UTC, now)) == "2025-12-05T04:05:06"


def test_hutool_parse_date_extra_cases() -> None:
    now = datetime(2026, 12, 5, 12, 0, 0, tzinfo=SHANGHAI)
    # 公元前的日期按前推格里历进位（Java 按儒略历，结果不同，见上面的 unsupported）
    assert str(hutool_parse_date("0000-00-00 00:00:00", SHANGHAI, now)) == "-0001-11-30T00:00"
    # now 换到 zone 后再取当天
    late = datetime(2026, 12, 5, 20, 0, 0, tzinfo=UTC)
    assert str(hutool_parse_date("04:05", SHANGHAI, late)) == "2026-12-06T04:05"
    # 夏令时缺口里的墙上时间向后调整（同 Go time.Date 与 Java 宽松历法）
    new_york = ZoneInfo("America/New_York")
    assert str(hutool_parse_date("2026-03-08 02:30:00", new_york, now)) == "2026-03-08T03:30"
    assert str(hutool_parse_date("2026-03-08 01:30:00", new_york, now)) == "2026-03-08T01:30"
    assert hutool_parse_date("12345", SHANGHAI, now) is None
    # 全角数字不是数字
    assert hutool_parse_date("２０２６-12-05", SHANGHAI, now) is None
    # 毫秒时间戳超出 Python datetime 的范围时为 None（Java 能表示）
    assert parse_probe_object("9000000000000000000").local_date_time(SHANGHAI, now) is None


def test_hutool_numbers_and_nested_values_match_java() -> None:
    numbers = probe_lines("NUM")
    assert len(numbers) == 25
    kinds = {"Integer": Kind.INT, "Long": Kind.INT, "String": Kind.STRING, "BigDecimal": Kind.DECIMAL}
    for fields in numbers:
        value = parse_probe_object(fields[0])
        assert nullable(value.to_str()) == fields[1], fields[0]
        assert value.kind == kinds[fields[2]], fields[0]
        assert hutool_parse_json('{"v":' + fields[0] + "}", False).write_hutool(False) == fields[3], fields[0]
    nested = probe_lines("NESTED")
    assert len(nested) == 5
    for fields in nested:
        member = hutool_parse_json(fields[0], False).get("v")
        assert member is not None
        assert nullable(member.to_str()) == fields[1], fields[0]
    dup = probe_lines("DUP")[0]
    assert hutool_parse_json('{"a":1,"b":2,"a":3}', False).write_hutool(False) == dup[1]


def test_hutool_parse_object_and_array_match_java() -> None:
    # Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，这里一律解析失败，不在比对范围内
    lenient = {"{'a':'b'}", "{a:1}", '{"a":1,}', "<a>1</a>", "<html></html>", '{"a":NaN}', '{"a":01}'}
    for fields in probe_lines("ODD_OBJ"):
        if fields[0] in lenient:
            with pytest.raises(JavaError):
                hutool_parse_json(fields[0], False)
            continue
        if fields[1].startswith("EXC "):
            with pytest.raises(JavaError):
                hutool_parse_json(fields[0], False)
            continue
        assert hutool_parse_json(fields[0], False).write_hutool(False) == fields[1], fields[0]

    class_names = {Kind.INT: "Integer", Kind.OBJECT: "JSONObject", Kind.ARRAY: "JSONArray"}
    for fields in probe_lines("ODD_ARR"):
        if fields[1].startswith("EXC "):
            with pytest.raises(JavaError):
                hutool_parse_json(fields[0], True)
            continue
        if fields[0] == '[{"a":1},]':
            # Hutool 容忍尾逗号
            with pytest.raises(JavaError):
                hutool_parse_json(fields[0], True)
            continue
        array = hutool_parse_json(fields[0], True)
        classes = "".join(class_names.get(item.kind, "") + "," for item in array.items)
        assert array.write_hutool(True) + " " + classes == fields[1], fields[0]

    def check(fields: list[str], produce: object) -> None:
        want = fields[1].split(":", 1)[0]
        assert produce in (want, fields[1]), fields[0]

    for fields in probe_lines("GETJSONARRAY"):
        try:
            items = hutool_parse_json(fields[0], False).array_of("items")
            got = "null" if items is None else items.write_hutool(True)
        except JavaError as error:
            got = exception_text(error)
        check(fields, got)
    for fields in probe_lines("GETJSONOBJECT"):
        try:
            member = hutool_parse_json(fields[0], False).object_of("v")
            got = "null" if member is None else member.write_hutool(False)
        except JavaError as error:
            got = exception_text(error)
        check(fields, got)
    for fields in probe_lines("ARRAY0"):
        try:
            values = hutool_parse_json(fields[0], False).array_of("v")
            assert values is not None
            first = values.object_at(0)
            got = "null" if first is None else first.write_hutool(False)
        except JavaError as error:
            got = exception_text(error)
        check(fields, got)


def test_hutool_parse_json_limits_and_messages() -> None:
    with pytest.raises(JavaError) as caught:
        hutool_parse_json("[1]", False)
    assert str(caught.value) == "JSONException: A JSONObject text must begin with '{'"
    with pytest.raises(JavaError) as caught:
        hutool_parse_json("{}", True)
    assert str(caught.value) == "JSONException: A JSONArray text must start with '['"
    with pytest.raises(JavaError) as caught:
        hutool_parse_json('{"a":', False)
    assert str(caught.value) == "JSONException: JSON 格式不正确"
    # 嵌套 1000 层可以，1001 层不行；更深的不会递归溢出
    assert hutool_parse_json("[" * 1000 + "]" * 1000, True).kind == Kind.ARRAY
    for depth in (1001, 100_000):
        with pytest.raises(JavaError):
            hutool_parse_json("[" * depth + "]" * depth, True)
    # Hutool 空白（含 U+FEFF、U+3000）去掉后再判断首字符
    assert hutool_parse_json('\ufeff\u3000 {"a":1}\xa0', False).write_hutool(False) == '{"a":1}'
    # 落单的代理项换成 U+FFFD（同 Go encoding/json）
    value = hutool_parse_json('{"\\ud800k":"x\\udc00"}', False)
    assert value.keys == ["\ufffdk"]
    assert value.str_of("\ufffdk") == "x\ufffd"
    # 数组模式下嵌套对象的 null 成员也丢弃（含重复键最后为 null 的情况）
    assert hutool_parse_json('[{"a":1,"a":null,"b":2}]', True).write_hutool(False) == '[{"b":2}]'


def test_java_integer_parsing_matches_java() -> None:
    for tag, bits in (("INTEGER_VALUEOF", 32), ("LONG_VALUEOF", 64)):
        lines = probe_lines(tag)
        assert len(lines) == 17
        for fields in lines:
            try:
                got = f"OK {java_parse_integer(fields[0], bits)}"
            except JavaError as error:
                got = f"EXC java.lang.{error.java_class}: {error.message}"
            assert got == fields[1], (tag, fields[0])
    for tag in ("INTEGER_VALUEOF_NULL", "LONG_VALUEOF_NULL"):
        want = probe_lines(tag)[0][1]
        with pytest.raises(JavaError) as caught:
            java_parse_integer(None, 32)
        assert f"EXC java.lang.{caught.value.java_class}: {caught.value.message}" == want


def test_java_digit_counts_utf16_units() -> None:
    assert java_digit("7") == 7
    assert java_digit("٣") == 3  # ARABIC-INDIC DIGIT THREE
    assert java_digit("９") == 9  # FULLWIDTH DIGIT NINE
    assert java_digit("a") == -1
    # 增补平面的数字在 Java 里是两个代理项，都不是数字
    assert java_digit("\U0001d7ce") == -1
    with pytest.raises(JavaError):
        java_parse_integer("\U0001d7ce", 32)


def test_java_split_and_trim_match_java() -> None:
    for fields in probe_lines("SPLIT_TRIM"):
        assert str(java_split_space_len(java_trim(fields[0]))) == fields[1], repr(fields[0])
    for fields in probe_lines("SPLIT_RAW"):
        assert str(java_split_space_len(fields[0])) == fields[1], repr(fields[0])


@pytest.mark.parametrize(
    ("text", "before", "after"),
    [
        ("id app", "id", "app"),
        (" id app", " id", "app"),
        ("id app ", "id app", ""),
        ("id  app", "id ", "app"),
        ("id", "id", ""),
        ("", "", ""),
        (" id", "", "id"),
    ],
)
def test_sub_before_after_last_space(text: str, before: str, after: str) -> None:
    assert sub_before_last_space(text) == before
    assert sub_after_last_space(text) == after


def test_hutool_decode_param_map_matches_java() -> None:
    # 键里带 `=` 的用例（百分号编码的等号）与按 `=` 拆分期望值冲突，单独断言
    for fields in probe_lines("DECODE"):
        if fields[0] in ("a%3D1=2", "a=1&amp;amp;b=2"):
            continue
        want: dict[str, str | None] = {}
        for pair in fields[1].split(";"):
            if pair == "":
                continue
            key, _, value = pair.partition("=")
            want[key] = None if value == "<null>" else value
        assert hutool_decode_param_map(fields[0]) == want, fields[0]
    assert hutool_decode_param_map("a%3D1=2") == {"a=1": "2"}
    # `&amp;` 只吃掉一层：键 "amp;b" 的值为 2
    assert hutool_decode_param_map("a=1&amp;amp;b=2") == {"a": "1", "amp;b": "2"}


def test_hutool_decode_param_map_strict_matches_java() -> None:
    """DECODEN：参数个数与逐个键值。华为云回调的分隔符只有 `&`（以及小写的 `&amp;`），`;`、`%26`、`&AMP;` 都不分隔，
    空白原样保留。"""
    lines = probe_lines("DECODEN")
    assert len(lines) >= 23
    for fields in lines:
        got = hutool_decode_param_map(fields[0])
        assert str(len(got)) == fields[1], fields[0]
        for index in range(2, len(fields) - 1, 2):
            key, value = fields[index], fields[index + 1]
            assert key in got, (fields[0], key)
            assert nullable(got[key]) == value, (fields[0], key)


def test_percent_decode() -> None:
    assert percent_decode("a+b%20c") == "a+b c"
    assert percent_decode("%E8%8A") == "\ufffd"
    assert percent_decode("%zz%4") == "%zz%4"
    assert percent_decode("%e8%8a%8b") == "芋"


def test_java_instant_parse_matches_java() -> None:
    lines = probe_lines("INSTANT")
    assert len(lines) >= 20
    for fields in lines:
        if fields[0] == "<null>":
            with pytest.raises(JavaError) as caught:
                java_parse_instant_utc(None)
            assert (caught.value.java_class, caught.value.message) == ("NullPointerException", "text")
            continue
        if fields[1].startswith("EXC "):
            with pytest.raises(JavaError) as caught:
                java_parse_instant_utc(fields[0])
            want_class = fields[1].removeprefix("EXC ").split(":", 1)[0].removeprefix("java.time.format.")
            assert caught.value.java_class == want_class, fields[0]
            continue
        assert "OK " + str(java_parse_instant_utc(fields[0])) == fields[1], fields[0]


def test_wall_clock_range_and_text() -> None:
    assert WallClock(12026, 12, 5, 4, 5, 6).to_datetime() is None
    assert WallClock(0, 1, 1).to_datetime() is None
    assert WallClock(2026, 12, 5, 4, 5, 6, 123_456_789).to_datetime() == datetime(2026, 12, 5, 4, 5, 6, 123456)
    assert str(WallClock(2026, 12, 5, 4, 5, 0, 1000)) == "2026-12-05T04:05:00.000001"
    assert str(WallClock.normalized(2026, 13, 45, 25, 61, 61, 0)) == "2027-02-15T02:02:01"
    assert WallClock.from_epoch(0) == WallClock(1970, 1, 1)
    moment = datetime(2026, 12, 5, 4, 5, 6, tzinfo=timezone(timedelta(hours=8)))
    assert WallClock.from_datetime(moment) == WallClock(2026, 12, 5, 4, 5, 6)


def test_hutool_quote_escapes() -> None:
    # 与 HutoolProbe 的 HUTOOL_JSON 用例一致：边界字符是否转义
    got = hutool_quote('a/\u007f\u0080\xa0¡‐‑‧\u2028\u202f‰\u2066\u206f⁰\x01"\\\U0001f600')
    want = (
        '"a/'
        + "\u007f"
        + "\\u0080\\u00a0"
        + "¡"
        + "\\u2010"
        + "‑‧"
        + "\\u2028\\u202f"
        + "‰"
        + "\\u2066\\u206f"
        + "⁰"
        + '\\u0001\\"\\\\'
        + "\U0001f600"
        + '"'
    )
    assert got == want
    assert hutool_quote("") == '""'


@pytest.mark.parametrize(
    ("text", "java_string", "plain"),
    [
        ("1.0", "1.0", "1"),
        ("1e2", "1E+2", "100"),
        ("-1.50e+3", "-1.50E+3", "-1500"),
        ("0.0000001", "1E-7", "0.0000001"),
        ("0.000001", "0.000001", "0.000001"),
        ("0e5", "0E+5", "0"),
        ("12345678.9", "12345678.9", "12345678.9"),
        ("-0.0", "0.0", "0"),
    ],
)
def test_big_decimal_text(text: str, java_string: str, plain: str) -> None:
    decimal = parse_big_dec(text)
    assert decimal is not None
    assert decimal.java_string() == java_string
    assert decimal.stripped_plain() == plain


def test_big_decimal_limits() -> None:
    assert parse_big_dec("1" * 4097) is None
    assert parse_big_dec("1e2147483648") is None
    assert parse_big_dec("1e2147483647") == BigDec(1, -2147483647)
    # 补零超过上限时退回 BigDecimal#toString
    assert BigDec(1, -100_001).stripped_plain() == "1E+100001"
    assert BigDec(15, 5001).truncated() == 0
    assert BigDec(-129, 1).truncated() == -12
    assert BigDec(7, -64).truncated() == 0


def test_string_to_integer_and_blank() -> None:
    assert string_to_integer("0x-5") == -5
    assert string_to_integer("-0x1f") == -31
    assert string_to_integer("0x1_0") is None
    assert string_to_integer("0x") == 0  # 长度不足 3，按十进制读到开头的 0
    assert string_to_integer("١") is None
    assert string_to_integer("x" * 4097) is None
    for ch in "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000\ufeff\u202a\x00\u3164\u2800":
        assert hutool_blank(ch), hex(ord(ch))
    for ch in "\x1c\u200b\u180ea":
        assert not hutool_blank(ch), hex(ord(ch))
    assert hutool_trim("\u3000 a b\ufeff") == "a b"


def test_url_encode_and_percent_code() -> None:
    assert java_url_encode("a b*~.-_芋") == "a+b*%7E.-_%E8%8A%8B"
    assert percent_code("a b*~") == "a%20b%2A~"
    # 落单的代理项按 Java getBytes 写成 ?
    assert java_url_encode("\ud800") == "%3F"
