"""响应 JSON 的线格式，对应 yudao 的 ObjectMapper（YudaoJacksonAutoConfiguration）：

- 整数严格落在 ±9007199254740991 之间输出数字，等于边界或超出时输出字符串（NumberSerializer）；
- 带时区的 datetime 输出毫秒时间戳（TimestampLocalDateTimeSerializer），无时区的 datetime 视为缺陷直接报错；
- 空值照常输出 null，不省略；Pydantic 模型按字段声明顺序、camelCase 别名输出。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

MAX_SAFE_INTEGER = 9007199254740991


def to_jsonable(value: Any) -> Any:
    """转成只含 dict/list/str/int/float/bool/None 的结构，按线格式规则处理整数与时间。"""
    if value is None or isinstance(value, bool | str | float):
        return value
    if isinstance(value, int):
        return value if -MAX_SAFE_INTEGER < value < MAX_SAFE_INTEGER else str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("输出的 datetime 必须带时区")
        return epoch_millis(value)
    if isinstance(value, BaseModel):
        return {key: to_jsonable(item) for key, item in _model_items(value)}
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [to_jsonable(item) for item in value]
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"无法序列化 {type(value).__name__}")


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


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
    return json.dumps(to_jsonable(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
