"""LocalDate、LocalTime、BigDecimal 的请求与响应（代码生成的字段用到）。期望值来自 Java 实跑：Jackson 2.21.4 加芋道
配置（`output/family-six-system-infra.PUzvG2/python/r12/java/type-probe.tsv`）与 Spring 6.2.19 DataBinder
（同目录 `bind-probe.tsv`）。"""

from __future__ import annotations

import json
import math
import struct
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import pytest

from app.framework.apilog.routes import Route, lookup_route, register_routes
from app.framework.common.exception import ServiceException
from app.framework.web.body import FieldType, decode_object
from app.framework.web.encoding import dumps
from app.framework.web.params import QueryBinder
from app.framework.web.request import JavaDecimal, JavaDouble, JavaFloat, Params, ReqModel, field_types
from app.framework.web.result import RespModel
from app.framework.web.validation import NotNull, validate

SHANGHAI = ZoneInfo("Asia/Shanghai")
FIXTURES = Path(__file__).parent / "fixtures"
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
    # Double、Float 按 Java Double#toString 的写法；非有限值按 Jackson WRITE_NAN_AS_STRINGS 写成字符串（固定 Java
    # 9be291b8 经 PostgreSQL 写库的回显同样是 1.0E100、1.5E-35、"Infinity"、"NaN"）
    for number, text in (
        (2.5, "2.5"),
        (1e100, "1.0E100"),
        (1.5e-35, "1.5E-35"),
        (1e7, "1.0E7"),
        (0.001, "0.001"),
        (math.inf, '"Infinity"'),
        (-math.inf, '"-Infinity"'),
        (math.nan, '"NaN"'),
    ):
        assert f'"ratio":{text}}}' in wire(ratio=number), number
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
        # r12 的探针字段没有注解；生成代码的字段带 @Schema，见 test_query_object_bind.py
        getattr(item, {"day": "local_date", "at": "local_date_time", "clock": "local_time"}[name])(name, ())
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


class DecimalSaveReq(ReqModel):
    """生成的 saveReqVO 里必填的 BigDecimal、Double、Float（同 fixtures/DecimalNotNullProbe.java 的 SaveReqVO）。"""

    price: Annotated[Decimal | None, JavaDecimal, NotNull("价格不能为空")] = None
    rate: Annotated[float | None, JavaDouble, NotNull("比率不能为空")] = None
    ratio: Annotated[float | None, JavaFloat, NotNull("系数不能为空")] = None


def _single(value: float) -> float:
    """舍入到单精度（Java Float，超出范围为 Infinity）。"""
    try:
        result: float = struct.unpack("f", struct.pack("f", value))[0]
    except OverflowError:
        return math.copysign(math.inf, value)
    return result


def _bind_decimal(body: str) -> tuple[int, str, DecimalSaveReq | None]:
    """decode → model_validate → validate，同 bind_json。"""
    try:
        values = decode_object(body.encode("utf-8"), field_types(DecimalSaveReq), SHANGHAI)
        instance = DecimalSaveReq.model_validate(values)
        validate(instance)
    except ServiceException as error:
        return error.code, error.msg, None
    return 0, "", instance


def test_decimal_not_null_matches_java_mvc() -> None:
    """必填 BigDecimal、Double、Float 经 @Valid @RequestBody：空白、"null"、缺省与 null 都在绑定时成为 null，按 @NotNull
    报「请求参数不正确:xx不能为空」，不进 service。期望值是 corretto 17.0.17 + Spring 6.2.19 MockMvc + 芋道
    GlobalExceptionHandler 的实跑（fixtures/decimal_notnull_java_probe.tsv，DecimalNotNullProbe.java）。

    Double、Float 的 "NaN"、"Infinity" 与超出指数范围的写法（字符串与 JSON 数字）同 Java 读成 NaN、Infinity 或 0.0，
    逐行比较；价格 "1e2147483647" Java 绑定成功、探针回显 toPlainString 时内存不足报 500，只核对 Python 绑定成功（写库
    时两边都报错，第 13 节）；多个字段同时为空的行不比较（Java 报哪一个随校验器的集合顺序变化，Python 按声明顺序报第
    一个）。成功时数值按 Java 类型比较：Double 为双精度，Float 为舍入后的单精度。"""
    rows = (FIXTURES / "decimal_notnull_java_probe.tsv").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 159
    compared = 0
    for row in rows:
        field, value, body, result = row.split("\t")
        if field == "all" and value != "ok":
            continue
        if field == "price" and value == '"1e2147483647"':
            assert _bind_decimal(body)[0] == 0
            continue
        if field == "price" and value == "1e2147483648":
            # Jackson 抛 JsonMappingException，Java 按系统异常；Python 同样不是 ServiceException
            with pytest.raises(ValueError, match="Exponent overflow"):
                _bind_decimal(body)
            compared += 1
            continue
        status, _, payload = result.partition(" ")
        assert status == "200"
        want = json.loads(payload)
        code, msg, instance = _bind_decimal(body)
        assert (code, msg) == (want["code"], want["msg"]), row
        if code == 0:
            assert instance is not None
            data = want["data"]
            assert instance.price == Decimal(data["price"]), row
            assert _same(instance.rate, float(data["rate"])), row
            assert _same(instance.ratio, _single(float(data["ratio"]))), row
        compared += 1
    # 159 行减去多个字段同时为空的 2 行、回显失败的 1 行
    assert compared == 156


def _same(actual: float | None, expected: float) -> bool:
    """同一个 double（NaN 与 NaN 相同，0.0 与 -0.0 按符号区分）。"""
    if actual is None:
        return False
    return struct.pack("d", actual) == struct.pack("d", expected) or (math.isnan(actual) and math.isnan(expected))
