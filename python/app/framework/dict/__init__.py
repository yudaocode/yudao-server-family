"""字典数据的查找，对应 Java DictFrameworkUtils：按字典类型取数据，值与标签互查。数据由 system 实现 `DictApi`
提供（Java DictDataCommonApi），Excel 的字典列经它取数（同 Go 参照 `go/internal/framework/dict`）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class DictData:
    """字典数据的值与标签。"""

    value: str
    label: str


class DictApi(Protocol):
    """DictDataCommonApi#getDictDataList：某个字典类型的全部数据（含停用），按 sort 排序（同 sort 保持查询顺序）。"""

    async def get_dict_data_list(self, dict_type: str) -> list[DictData]: ...


class Dicts:
    """一次导出或导入内的字典（DictConvert 经 DictFrameworkUtils 取数）。Java 按字典类型缓存 1 分钟，这里每次请求
    现查、请求内复用，改字典后立即生效（同 Go）。"""

    def __init__(self, api: DictApi) -> None:
        self._api = api
        self._cache: dict[str, list[DictData]] = {}

    async def _list(self, dict_type: str) -> list[DictData]:
        found = self._cache.get(dict_type)
        if found is None:
            found = await self._api.get_dict_data_list(dict_type)
            self._cache[dict_type] = found
        return found

    async def parse_label(self, dict_type: str, value: str) -> str | None:
        """DictFrameworkUtils#parseDictDataLabel：第一条值等于 value 的数据的标签；找不到时为 None。"""
        for data in await self._list(dict_type):
            if data.value == value:
                return data.label
        return None

    async def parse_value(self, dict_type: str, label: str) -> str | None:
        """DictFrameworkUtils#parseDictDataValue：第一条标签等于 label 的数据的值；找不到时为 None。"""
        for data in await self._list(dict_type):
            if data.label == label:
                return data.value
        return None


__all__ = ["DictApi", "DictData", "Dicts"]
