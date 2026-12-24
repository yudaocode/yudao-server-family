"""`Set<Long>` 的遍历顺序与 JSON 列读写（Java `HashSet<Long>` + JacksonTypeHandler）。

接口里的 `Set<Long>`（CollectionUtils.convertSet、Jackson 反序列化的 Set）都是逐个 add 的 HashSet，序列化成 JSON
数组时按桶序输出：桶下标为 `spread(Long#hashCode) & (容量-1)`，同桶按插入顺序；容量从 16 起，元素数超过容量的
0.75 时翻倍（扩容拆桶保持相对顺序）。

已知边界（不模拟，与 Go `db.HashSetOrder` 相同）：同一个桶放到第 9 个元素时，Java 在容量小于 64 时提前翻倍、
容量达到 64 时树化，两种情况的遍历顺序都与这里不同；只有大量编号对容量同余时才会遇到。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from app.framework.common.util.text import has_text, is_java_identifier_part, trim_control

_MASK64 = (1 << 64) - 1
_LONG_MIN, _LONG_MAX = -(2**63), 2**63 - 1
# Long#parseLong 认 BMP 内的 Unicode 十进制数字；增补平面的数字在 Java 里是代理对，不认
_LONG_TEXT = re.compile(r"[+-]?[^\D\U00010000-\U0010FFFF]+")


def _bucket(value: int | None, mask: int) -> int:
    if value is None:
        # HashMap#hash(null) 为 0
        return 0
    unsigned = value & _MASK64
    h = (unsigned ^ (unsigned >> 32)) & 0xFFFFFFFF
    return (h ^ (h >> 16)) & mask


def _ordered[T: int | None](values: Iterable[T]) -> list[T]:
    unique = list(dict.fromkeys(values))
    capacity = 16
    while len(unique) > capacity * 3 // 4:
        capacity *= 2
    mask = capacity - 1
    # sorted 是稳定排序：同桶保持插入顺序
    return sorted(unique, key=lambda value: _bucket(value, mask))


def hash_set_order[T: int | None](values: Iterable[T]) -> list[T]:
    """去重后按 Java `new HashSet<Long>()` 逐个 add 后的遍历顺序排列（null 成员在 0 号桶）。"""
    return _ordered(values)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"非法的 JSON 字面量 {name}")


_DECODER = json.JSONDecoder(parse_constant=_reject_constant)


def _to_long(value: Any) -> int | None:
    """Jackson 默认规则把数组成员转成 Long：字符串去掉首尾空白与控制字符后，空串与 "null" 为 null；小数向零截断；超出
    范围、布尔、数组、对象报错。"""
    if isinstance(value, str):
        text = trim_control(value)
        if text in ("", "null"):
            return None
        if _LONG_TEXT.fullmatch(text) is None:
            raise ValueError("Set<Long> 列的成员不是整数")
        value = int(text)
    if isinstance(value, float) and abs(value) <= 2.0**63:
        return min(int(value), _LONG_MAX)
    if value is None or (type(value) is int and _LONG_MIN <= value <= _LONG_MAX):
        return value
    raise ValueError("Set<Long> 列的成员不是 Long")


def _long_members(text: str | None) -> list[int | None] | None:
    """只读第一个 JSON 值，它后面的内容不看（Jackson 默认不开 FAIL_ON_TRAILING_TOKENS）；根值 null 读成 null。"""
    if text is None or not has_text(text):
        return None
    start = len(text) - len(text.lstrip(" \t\n\r"))
    values, end = _DECODER.raw_decode(text, start)
    if values is None:
        # null 后面紧跟标识符字符时是非法记号（如 nullx）
        if end < len(text) and text[end] >= "0" and text[end] not in "]}" and is_java_identifier_part(text[end]):
            raise ValueError("Set<Long> 列含非法的 JSON 记号")
        return None
    if not isinstance(values, list):
        raise ValueError("Set<Long> 列不是 JSON 数组")
    return [_to_long(item) for item in values]


def parse_long_set(text: str | None) -> list[int] | None:
    """读取 `Set<Long>` 的 JSON 列：NULL 与空白文本读成 null；成员按 HashSet 顺序去重（null 成员丢弃）。"""
    values = _long_members(text)
    if values is None:
        return None
    return hash_set_order(item for item in values if item is not None)


def parse_long_set_keep_null(text: str | None) -> list[int | None] | None:
    """同 `parse_long_set`，但与 Java HashSet 一样保留 null 成员（只留一个，在 0 号桶）：用于含 null 成员的列（如
    套餐 menu_ids、角色 data_scope_dept_ids），对外原样返回；用到成员的地方按 Java 的结果处理（如部门数据权限遇到
    null 拆箱失败，见 DeptDataPermission）。"""
    values = _long_members(text)
    return None if values is None else _ordered(values)


def dump_long_set(values: Iterable[int | None]) -> str:
    """写入 `Set<Long>` 的 JSON 列：按 HashSet 顺序去重，紧凑格式（与 Jackson 一致，如 `[1,2]`）。null 成员同 Java
    JacksonTypeHandler 原样写成 `null`（HashSet 只留一个，在 0 号桶）。"""
    return json.dumps(_ordered(values), separators=(",", ":"))
