"""GET 查询对象的赋值来源（`!` 默认值、`_` 标记、`[]` 空索引）、下标与嵌套路径、多个值与转换文案，逐条对照固定 Java
实跑：`fixtures/QueryObjectBindProbe.java` 在 JDK 17.0.17、Spring 6.2.19（yudao-boot-mini-jdk17 @ 9be291b8 的
yudao-module-infra 测试 classpath，MockMvc 加 GlobalExceptionHandler）上绑定 JobLogPageReqVO（`/page`）与按
codegen pageReqVO.vm 写出的 VO（`/gen`），输出 `fixtures/query_object_bind_probe.tsv`（用例、HTTP 状态、响应体）。

这里按同样的字段调用 QueryBinder，组装同样的响应后整份比较。两处按 Python 的取值换算后再比：
- 时间数组只比 betweenIfPresent 用到的前两个元素（空数组与 null 都没有条件）；
- Java 的 LocalDateTime 保留纳秒，经 Connector/J 9.7.0、pgjdbc 42.7.14 绑定时四舍五入到微秒（真库实测见
  python/AGENTS.md 第 13 节），期望值先同样取舍。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

from app.framework.common.exception import ServiceException
from app.framework.web.params import FORMAT_FIRST, InvalidPropertyError, QueryBinder
from app.framework.web.request import Params

SHANGHAI = ZoneInfo("Asia/Shanghai")
PROBE = Path(__file__).parent / "fixtures" / "query_object_bind_probe.tsv"
# 行数：文件被截短时失败，而不是少比对几条
PROBE_CASES = 200
SYSTEM_ERROR = {"code": 500, "msg": "系统异常", "data": None}
ARRAYS = ("createTime", "days", "clocks")


def _fraction(nanos: int) -> str:
    """LocalTime#toString 的小数：按 3、6、9 位输出。"""
    if nanos == 0:
        return ""
    if nanos % 1_000_000 == 0:
        return f".{nanos // 1_000_000:03d}"
    if nanos % 1000 == 0:
        return f".{nanos // 1000:06d}"
    return f".{nanos:09d}"


def _clock(value: time | datetime) -> str:
    text = f"{value.hour:02d}:{value.minute:02d}"
    if value.second == 0 and value.microsecond == 0:
        return text
    return text + f":{value.second:02d}" + _fraction(value.microsecond * 1000)


def java_string(value: Any) -> str:
    """String#valueOf：LocalDate/LocalTime/LocalDateTime#toString、Boolean、BigDecimal、Double。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return f"{value.date().isoformat()}T{_clock(value)}"
    if isinstance(value, time):
        return _clock(value)
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def java_double(value: float | None) -> str:
    """Double#toString 的数字（QueryBinder.double 返回 float，评审 R1-NEON-06：原标注 Decimal 是浮点绑定改用 float
    之前的写法）。"""
    return "null" if value is None else repr(value)


def round_nanos(text: str) -> str:
    """Java 的 LocalDateTime#toString 带 9 位纳秒时四舍五入到微秒（可进位）。"""
    head, dot, fraction = text.partition(".")
    if not dot or len(fraction) < 9 or "T" not in head:
        return text
    rounded = datetime.fromisoformat(head) + timedelta(microseconds=(int(fraction) + 500) // 1000)
    return java_string(rounded)


def bind_page(binder: QueryBinder) -> dict[str, str]:
    """ProbeController#page：JobLogPageReqVO 的字段（beginTime、endTime 的注解 @DateTimeFormat 在 @Schema 之前）。"""
    page = binder.page()
    job_id, handler_name = binder.int64("jobId"), binder.string("handlerName")
    begin_time = binder.pattern_date_time("beginTime", FORMAT_FIRST)
    end_time = binder.pattern_date_time("endTime", FORMAT_FIRST)
    status = binder.int32("status")
    binder.check()
    return {
        "pageNo": "null" if page.no_null else str(page.page_no),
        "pageSize": "null" if page.size_null else str(page.page_size),
        "jobId": java_string(job_id),
        "handlerName": java_string(handler_name),
        "beginTime": java_string(begin_time),
        "endTime": java_string(end_time),
        "status": java_string(status),
    }


def bind_gen(binder: QueryBinder) -> dict[str, Any]:
    """ProbeController#gen：生成式 VO（默认注解即 pageReqVO.vm 的写法）。"""
    fields: dict[str, Callable[[], Any]] = {
        "day": lambda: java_string(binder.local_date("day")),
        "at": lambda: java_string(binder.local_date_time("at")),
        "clock": lambda: java_string(binder.local_time("clock")),
        "score": lambda: java_string(binder.decimal("score")),
        "rate": lambda: java_double(binder.double("rate")),
        "flag": lambda: java_string(binder.boolean("flag")),
        "name": lambda: binder.string("name"),
    }
    data = {key: bind() for key, bind in fields.items()}
    name = data["name"]
    data["name"] = "null" if name is None else f"[{name}]"
    page = binder.page()
    data["pageNo"] = "null" if page.no_null else str(page.page_no)
    for key, bind_range in (
        ("createTime", binder.time_range),
        ("days", binder.date_range),
        ("clocks", binder.local_time_range),
    ):
        data[key] = [java_string(item) for item in bind_range(key)]
    binder.check()
    return data


def run(query: str) -> dict[str, Any]:
    path, _, raw = query.partition("?") if query.startswith("/") else ("/page", "?", query)
    binder = QueryBinder(Params(parse_qsl(raw, keep_blank_values=True)), SHANGHAI)
    try:
        data = bind_page(binder) if path == "/page" else bind_gen(binder)
    except InvalidPropertyError:
        return SYSTEM_ERROR
    except ServiceException as error:
        return {"code": error.code, "msg": error.msg, "data": None}
    return {"code": 0, "msg": "", "data": data}


def expected(body: dict[str, Any]) -> dict[str, Any]:
    """Java 响应换算成 Python 的取值：纳秒四舍五入到微秒，时间数组只留前两个元素。"""
    data = body.get("data")
    if not isinstance(data, dict):
        return body
    converted: dict[str, Any] = {}
    for key, value in data.items():
        if key in ARRAYS:
            elements = [] if value in ("null", "[]") else value[1:-1].split(", ")
            converted[key] = [round_nanos(item) for item in [*elements, "null", "null"][:2]]
        else:
            converted[key] = round_nanos(value)
    return {**body, "data": converted}


def test_query_object_bind_matches_java() -> None:
    cases = 0
    for line in PROBE.read_text(encoding="utf-8").splitlines():
        query, status, body = line.split("\t", 2)
        cases += 1
        assert status == "200", query
        assert run(query) == expected(json.loads(body)), query
    assert cases == PROBE_CASES


def test_nanos_round_half_up_with_carry() -> None:
    """Connector/J 9.7.0、pgjdbc 42.7.14 真库实测（第 13 节）：第 7 位 ≥5 进位，可进到下一秒与下一天。最后一行（进位
    到 10000 年，Python datetime 表示不了）保留 .999999 只是 Python 的取舍，Java 查询这个值没有实测（请求体写库两库
    实测的结果不同：MySQL 22001、PostgreSQL 存成 +10000-01-01，见 test_body）。"""
    for text, want in (
        ("2025-02-03T10:00:01.9999995", datetime(2025, 2, 3, 10, 0, 2)),
        ("2025-02-03T10:00:01.9999994", datetime(2025, 2, 3, 10, 0, 1, 999999)),
        ("2025-02-03T10:00:01.1234565", datetime(2025, 2, 3, 10, 0, 1, 123457)),
        ("2025-02-03T23:59:59.9999995", datetime(2025, 2, 4)),
        ("9999-12-31T23:59:59.9999995", datetime(9999, 12, 31, 23, 59, 59, 999999)),
    ):
        binder = QueryBinder(Params([("beginTime", text)]), SHANGHAI)
        assert binder.pattern_date_time("beginTime", FORMAT_FIRST) == want.replace(tzinfo=SHANGHAI), text
