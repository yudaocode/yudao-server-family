"""Excel 的字典列，对应 Java DictConvert（@DictFormat）。"""

from __future__ import annotations

from collections.abc import Sequence

from app.framework.common.util.convert import NumberFormatError, hutool_int
from app.framework.dict import Dicts
from app.framework.excel.write import EMPTY, Cell, text


def java_string(value: object) -> str | None:
    """String#valueOf：布尔写 true/false，整数写十进制；None 为 None（字段为 null）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | str):
        return str(value)
    raise TypeError(f"字典列不支持的字段类型 {type(value).__name__}")


async def dict_cell(dicts: Dicts, dict_type: str, value: object) -> Cell:
    """DictConvert#convertToExcelData：找不到标签时写空串文本，否则写第一条值相同的数据的标签。值为 null 时 Fesod
    不调用转换器（DictConvert 不是 NullableObjectConverter），为空单元格。"""
    key = java_string(value)
    if key is None:
        return EMPTY
    label = await dicts.parse_label(dict_type, key)
    return text("" if label is None else label)


async def multi_dict_cell(dicts: Dicts, dict_type: str, values: Sequence[object] | None) -> Cell:
    """MultiDictConvert：过滤空值，按原顺序以顿号连接；任意值找不到时整格写空串。"""
    if values is None:
        return EMPTY
    labels: list[str] = []
    for value in values:
        key = java_string(value)
        if key is None or not key.strip():
            continue
        label = await dicts.parse_label(dict_type, key.strip())
        if label is None:
            return text("")
        labels.append(label)
    return text("、".join(labels))


async def dict_int(dicts: Dicts, dict_type: str, label: str | None) -> int | None:
    """DictConvert#convertToJavaData（Integer 字段）：按标签找第一条数据的值，再按 hutool Convert 转成整数（` 1 `、
    `1.0`、`1abc` 都是 1，空白为 None）；label 为 None 或找不到时为 None。值里没有数字等不能转换时报错（Java 按系统异常
    响应）。"""
    if label is None:
        return None
    value = await dicts.parse_value(dict_type, label)
    if value is None:
        return None
    try:
        return hutool_int(value)
    except NumberFormatError as error:
        raise ValueError(f"字典 {dict_type} 的值 {value!r} 不能转换为 Integer") from error
