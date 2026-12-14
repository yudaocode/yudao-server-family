"""查询对象的单个 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime` 字段（JobLogPageReqVO 的
beginTime、endTime），对照 Spring 6.2.19 DataBinder 实跑。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.framework.exception import ServiceException
from app.framework.web.params import QueryBinder, parse_date_time, parse_iso_date_time
from app.framework.web.request import Params

SHANGHAI = ZoneInfo("Asia/Shanghai")
PROBE = Path(__file__).parent / "fixtures" / "datetime_format_probe.tsv"
# 行数：文件被截短时失败，而不是少比对几条
PROBE_CASES = 43
_ESCAPE = re.compile(r"\\u([0-9a-f]{4})")


def _unescape(text: str) -> str:
    return _ESCAPE.sub(lambda m: chr(int(m[1], 16)), text)


def _java_local_date_time(value: datetime) -> str:
    """LocalDateTime#toString：秒与纳秒都为 0 时省略秒，小数按 3、6 位输出（Python 只到微秒）。"""
    text = value.strftime("%Y-%m-%dT%H:%M")
    if value.second == 0 and value.microsecond == 0:
        return text
    text += f":{value.second:02d}"
    if value.microsecond == 0:
        return text
    if value.microsecond % 1000 == 0:
        return text + f".{value.microsecond // 1000:03d}"
    return text + f".{value.microsecond:06d}"


def _truncate_nanos(java: str) -> str:
    """Java 输出 9 位纳秒时截到微秒再按 toString 的规则缩短（datetime 只到微秒，写库的列也只到秒或微秒）。"""
    head, dot, fraction = java.partition(".")
    if not dot or len(fraction) < 9:
        return java
    micros = int(fraction[:6])
    if micros == 0:
        return head
    return head + (f".{micros // 1000:03d}" if micros % 1000 == 0 else f".{micros:06d}")


def test_pattern_date_time_matches_spring() -> None:
    """`fixtures/datetime_format_probe.tsv` 原样复制自 Go 参照 `go/internal/framework/web/testdata`：DateProbe.java 在
    JDK 17.0.17、Spring 6.2.19 上用 DataBinder + DefaultFormattingConversionService 绑定 JobLogPageReqVO 写法的
    `beginTime` 的结果。每行 [输入（\\uXXXX 转义，String[] 用 | 分隔）, 源类型, null / LocalDateTime#toString /
    ERROR 消息]。`+12026-…` 一条是已登记差异（第 13 节）：Java 的 ISO 回退接受带符号的 5 位以上年份，这里按格式错误。"""
    cases = 0
    for line in PROBE.read_text(encoding="utf-8").splitlines():
        source, java_type, want = line.split("\t", 2)
        cases += 1
        raw = _unescape(source)
        values = raw.split("|") if java_type == "String[]" else [raw]
        binder = QueryBinder(Params([("beginTime", value) for value in values]), SHANGHAI)
        got = binder.pattern_date_time("beginTime")
        want = _unescape(want)
        if source.startswith("+") and want != "null" and not want.startswith("ERROR "):
            with pytest.raises(ServiceException):
                binder.check()
            continue
        if want.startswith("ERROR "):
            with pytest.raises(ServiceException) as caught:
                binder.check()
            assert caught.value.msg == "请求参数不正确:" + want.removeprefix("ERROR "), values
            continue
        binder.check()
        if want == "null":
            assert got is None, values
            continue
        assert got is not None and got.tzinfo is SHANGHAI, values
        assert _java_local_date_time(got) == _truncate_nanos(want), values
    assert cases == PROBE_CASES


def test_iso_fallback_is_case_insensitive() -> None:
    """ISO_LOCAL_DATE_TIME 带 parseCaseInsensitive：`T` 写成 `t` 同样可以（上面的实跑覆盖了带 @DateTimeFormat 的回退；
    没有 @DateTimeFormat 的 LocalDateTime 条件用同一个格式器）。"""
    expected = datetime(2026, 1, 2, 3, 4, tzinfo=SHANGHAI)
    assert parse_date_time("2026-01-02t03:04", SHANGHAI) == expected
    assert parse_iso_date_time("2026-01-02t03:04", SHANGHAI) == expected
    assert parse_date_time("2026-01-02 03:04:05", SHANGHAI) == expected.replace(second=5)
    assert parse_date_time("2026-01-02x03:04", SHANGHAI) is None
