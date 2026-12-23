"""响应 JSON 的线格式，对应 yudao 的 ObjectMapper（YudaoJacksonAutoConfiguration）：

- 整数严格落在 ±9007199254740991 之间输出数字，等于边界或超出时输出字符串（NumberSerializer）；
- 带时区的 datetime 输出毫秒时间戳（TimestampLocalDateTimeSerializer），无时区的 datetime 视为缺陷直接报错；
- date（LocalDate）输出 `[年,月,日]`，time（LocalTime）输出 `[时,分]`，秒或纳秒非 0 时依次加上秒、纳秒（jsr310 的
  LocalDateSerializer、LocalTimeSerializer，芋道 application.yaml 开着 write-dates-as-timestamps，
  Jackson 2.21.4 实跑）；
- Decimal（BigDecimal）按 `BigDecimal#toString` 的文本原样输出数字（如 `12.30`、`1E+3`），不经浮点；
- float（Double、Float）有限值按 Java `Double#toString` 的写法输出数字（`2.5`、`1.0E100`、`1.5E-35`；Float 的值
  先由 `JavaFloat` 换成单精度最短文本对应的 double，写法同 `Float#toString`；JDK 17 个别值如 1e23 不是最短十进制，
  与 Java 不同，第 13 节），Infinity、-Infinity、NaN 输出同名字符串（Jackson WRITE_NAN_AS_STRINGS）；
- 空值照常输出 null，不省略；Pydantic 模型按字段声明顺序、camelCase 别名输出；
- `RawJson` 是已按 Java 侧类型写好的 JSON 片段（如 `Map<String, Object>` 的值，见 framework.common.util.json），
  原样嵌入。
"""

from __future__ import annotations

import json
import math
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from app.framework.apilog.json_sanitize import double_text

MAX_SAFE_INTEGER = 9007199254740991


@dataclass(frozen=True, slots=True)
class RawJson:
    """原样写进响应的 JSON 片段（调用方保证是合法 JSON）。响应里都用于 `Map<String, Object>`，文档按可空对象描述。"""

    text: str

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: Any, handler: Any) -> dict[str, Any]:
        return {"anyOf": [{"type": "object", "additionalProperties": True}, {"type": "null"}]}


@dataclass(slots=True)
class _Fragments:
    """一次序列化里的 RawJson：先以「随机标记 + 序号」的字符串占位，json.dumps 之后再换回原文。"""

    token: str = field(default_factory=lambda: "rawjson" + secrets.token_hex(8))
    items: list[str] = field(default_factory=list)

    def hold(self, raw: RawJson) -> str:
        self.items.append(raw.text)
        return f"{self.token}{len(self.items) - 1}"

    def restore(self, text: str) -> str:
        if not self.items:
            return text
        return re.sub(f'"{self.token}([0-9]+)"', lambda match: self.items[int(match[1])], text)


def to_jsonable(value: Any, fragments: _Fragments | None = None) -> Any:
    """转成只含 dict/list/str/int/float/bool/None 的结构，按线格式规则处理整数与时间。RawJson 只在 dumps 里可用。"""
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, float):
        # Jackson 默认开着 WRITE_NAN_AS_STRINGS：非有限的 double、float 写成字符串
        if not math.isfinite(value):
            return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
        return value if fragments is None else fragments.hold(RawJson(double_text(value)))
    if isinstance(value, RawJson):
        if fragments is None:
            raise TypeError("RawJson 只能经 dumps 序列化")
        return fragments.hold(value)
    if isinstance(value, int):
        return value if -MAX_SAFE_INTEGER < value < MAX_SAFE_INTEGER else str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("输出的 datetime 必须带时区")
        return epoch_millis(value)
    if isinstance(value, date):
        return [value.year, value.month, value.day]
    if isinstance(value, time):
        return local_time_array(value)
    if isinstance(value, BaseModel):
        return {key: to_jsonable(item, fragments) for key, item in _model_items(value)}
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item, fragments) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [to_jsonable(item, fragments) for item in value]
    if isinstance(value, Decimal):
        if fragments is None:
            raise TypeError("Decimal 只能经 dumps 序列化")
        return fragments.hold(RawJson(big_decimal_text(value)))
    raise TypeError(f"无法序列化 {type(value).__name__}")


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def local_time_array(value: time) -> list[int]:
    """LocalTimeSerializer（时间戳形式）：时、分；秒或纳秒非 0 时加秒；纳秒非 0 时再加纳秒。"""
    parts = [value.hour, value.minute]
    if value.second or value.microsecond:
        parts.append(value.second)
        if value.microsecond:
            parts.append(value.microsecond * 1000)
    return parts


def big_decimal_text(value: Decimal) -> str:
    """BigDecimal#toString：与 Python 的科学计数规则相同（指数为正或调整后指数小于 -6 时用 E 写法）；
    BigDecimal 没有负零，负零按零输出。不是有限数时报错。"""
    if not value.is_finite():
        raise ValueError("输出的 Decimal 必须是有限数")
    if value.is_zero() and value.is_signed():
        value = value.copy_abs()
    return str(value)


def epoch_millis(value: datetime) -> int:
    """Instant#toEpochMilli：按整数运算向下取整到毫秒（不经浮点，避免舍入）。"""
    delta = value - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000


def _model_items(model: BaseModel) -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    for name, info in type(model).model_fields.items():
        key = info.serialization_alias or info.alias or name
        items.append((key, getattr(model, name)))
    return items


def dumps(value: Any) -> bytes:
    """紧凑 JSON（与 Jackson 默认输出一致，不转义非 ASCII 字符）。"""
    fragments = _Fragments()
    text = json.dumps(to_jsonable(value, fragments), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return fragments.restore(text).encode("utf-8")
