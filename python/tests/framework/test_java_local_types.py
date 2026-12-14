"""LocalDate、LocalTime、BigDecimal 的请求与响应（代码生成的字段用到）。期望值来自 Java 实跑：Jackson 2.21.4 加芋道
配置（`output/family-six-system-infra.PUzvG2/python/r12/java/type-probe.tsv`）与 Spring 6.2.19 DataBinder
（同目录 `bind-probe.tsv`）。"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.framework.apilog.routes import Route, lookup_route, register_routes
from app.framework.exception import ServiceException
from app.framework.web.body import FieldType, decode_object
from app.framework.web.encoding import dumps
from app.framework.web.params import QueryBinder
from app.framework.web.request import Params
from app.framework.web.result import RespModel

SHANGHAI = ZoneInfo("Asia/Shanghai")
FIELDS = {"day": FieldType.LOCAL_DATE, "clock": FieldType.LOCAL_TIME}


def decode(text: str) -> object:
    result = decode_object(text.encode("utf-8"), FIELDS, SHANGHAI)
    return result.get("day", result.get("clock", "缺省"))


def mismatch(text: str) -> str:
    with pytest.raises(ServiceException) as caught:
        decode(text)
    assert caught.value.code == 400
    return caught.value.msg


def test_local_date_body() -> None:
    assert decode('{"day":"2000-01-02"}') == date(2000, 1, 2)
    assert decode('{"day":" 2000-01-02 "}') == date(2000, 1, 2)
    assert decode('{"day":"2000-01-02T03:04:05"}') == date(2000, 1, 2)
    assert decode('{"day":"2000-01-02T03:04:05Z"}') == date(2000, 1, 2)
    assert decode('{"day":[2000,1,2]}') == date(2000, 1, 2)
    assert decode('{"day":10957}') == date(2000, 1, 1)
    assert decode('{"day":""}') is None and decode('{"day":" "}') is None and decode('{"day":null}') is None
    assert mismatch('{"day":"2000/01/02"}') == "请求参数类型错误:2000/01/02"
    assert mismatch('{"day":"2000-1-2"}') == "请求参数类型错误:2000-1-2"
    for text in ("true", "1.5", "[2000,1]", '{"a":1}'):
        assert mismatch(f'{{"day":{text}}}') == "请求参数类型错误:day"
    with pytest.raises(ValueError):
        decode('{"day":946742400000}')  # Java DateTimeException，系统异常


def test_local_time_body() -> None:
    assert decode('{"clock":"03:04"}') == time(3, 4)
    assert decode('{"clock":"03:04:05.123456789"}') == time(3, 4, 5, 123456)
    assert decode('{"clock":"2000-01-02T03:04:05"}') == time(3, 4, 5)
    assert decode('{"clock":[3,4]}') == time(3, 4)
    assert decode('{"clock":[3,4,5,123000000]}') == time(3, 4, 5, 123000)
    assert decode('{"clock":""}') is None
    assert mismatch('{"clock":"3:04"}') == "请求参数类型错误:3:04"
    assert mismatch('{"clock":"03:04:05Z"}') == "请求参数类型错误:03:04:05Z"
    for text in ("3600", "true"):
        assert mismatch(f'{{"clock":{text}}}') == "请求参数类型错误:clock"


class Sample(RespModel):
    day: date | None
    clock: time | None
    amount: Decimal | None
    ratio: float | None


def test_response_wire_format() -> None:
    def wire(**values: object) -> str:
        return dumps(Sample(**{"day": None, "clock": None, "amount": None, "ratio": None, **values})).decode()

    assert wire(day=date(2000, 1, 2)) == '{"day":[2000,1,2],"clock":null,"amount":null,"ratio":null}'
    for value, text in (
        (time(3, 4, 5), "[3,4,5]"),
        (time(3, 4), "[3,4]"),
        (time(0, 0), "[0,0]"),
        (time(3, 4, 5, 123000), "[3,4,5,123000000]"),
        (time(3, 4, 0, 1), "[3,4,0,1000]"),
    ):
        assert f'"clock":{text},' in wire(clock=value)
    # BigDecimal#toString：保留末尾零与科学计数写法，不经浮点
    for value, text in (("12.30", "12.30"), ("1E+3", "1E+3"), ("0.0000001", "1E-7"), ("0.00", "0.00"), ("-0", "0")):
        assert f'"amount":{text},' in wire(amount=Decimal(value))
    assert wire(amount=Decimal("123456789012345678901234567890.12")).count("123456789012345678901234567890.12") == 1
    assert '"ratio":0.5}' in wire(ratio=Decimal("0.5"))
    with pytest.raises(ValueError):
        wire(amount=Decimal("NaN"))


def binder(*pairs: tuple[str, str]) -> QueryBinder:
    return QueryBinder(Params(list(pairs)), SHANGHAI)


def first_error(item: QueryBinder) -> str:
    with pytest.raises(ServiceException) as caught:
        item.check()
    return caught.value.msg


def test_query_single_values() -> None:
    item = binder(("day", "2000-01-02"), ("clock", "03:04:05.123"), ("at", "2000-01-02T03:04"), ("score", " 12.30 "))
    assert item.local_date("day") == date(2000, 1, 2)
    assert item.local_time("clock") == time(3, 4, 5, 123000)
    assert item.local_date_time("at") == datetime(2000, 1, 2, 3, 4, tzinfo=SHANGHAI)
    assert str(item.decimal("score")) == "12.30"
    item.check()
    blank = binder(("day", "  "), ("clock", ""), ("at", ""), ("score", "  "), ("ratio", " "))
    assert [blank.local_date("day"), blank.local_time("clock"), blank.local_date_time("at")] == [None, None, None]
    assert blank.decimal("score") is None and blank.double("ratio") is None
    blank.check()
    prefix = "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type"
    for name, value, java_type in (
        ("day", " 2000-01-02 ", "java.time.LocalDate"),
        ("day", "2000-01-32", "java.time.LocalDate"),
        ("at", "2000-01-02 03:04:05", "java.time.LocalDateTime"),
        ("clock", "25:00", "java.time.LocalTime"),
    ):
        item = binder((name, value))
        getattr(item, {"day": "local_date", "at": "local_date_time", "clock": "local_time"}[name])(name)
        assert first_error(item) == (
            f"{prefix} '{java_type}' for property '{name}'; Failed to convert from type [java.lang.String] to type "
            f"[{java_type}] for value [{value}]"
        )
    item = binder(("score", "1,5"))
    item.decimal("score")
    assert first_error(item) == (
        f"{prefix} 'java.math.BigDecimal' for property 'score'; Character , is neither a decimal digit number, "
        'decimal point, nor "e" notation exponential mark.'
    )
    item = binder(("ratio", "abc"))
    item.double("ratio", "java.lang.Float")
    assert first_error(item) == f"{prefix} 'java.lang.Float' for property 'ratio'; For input string: \"abc\""


def test_query_ranges() -> None:
    item = binder(("days", "2000-01-02 00:00:00,2000-01-03 23:59:59"), ("clocks", "03:04:05,05:06:07"))
    assert item.date_range("days") == (date(2000, 1, 2), date(2000, 1, 3))
    assert item.local_time_range("clocks") == (time(3, 4, 5), time(5, 6, 7))
    assert binder(("days", "2000-01-02,2000-01-03")).date_range("days") == (date(2000, 1, 2), date(2000, 1, 3))
    pattern = binder(("clocks", "2000-01-02 03:04:05,2000-01-02 05:06:07"))
    assert pattern.local_time_range("clocks") == (time(3, 4, 5), time(5, 6, 7))
    item = binder(("days", "x,y"))
    item.date_range("days")
    assert first_error(item) == (
        "请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type "
        "'java.time.LocalDate[]' for property 'days'; Failed to convert from type [java.lang.String] to type "
        "[java.time.LocalDate] for value [x,y]"
    )


def test_registered_route_metadata() -> None:
    key = "GET /admin-api/pyunit/sample/page"
    route = Route("管理后台 - 样例", "获得样例分页")
    register_routes({key: route})
    register_routes({key: route})  # 同值重复登记无妨
    assert lookup_route("GET", "/admin-api/pyunit/sample/page") == route
    with pytest.raises(ValueError):
        register_routes({key: Route("管理后台 - 样例", "别的")})
    with pytest.raises(ValueError):
        register_routes({"GET /admin-api/infra/config/page": route})
