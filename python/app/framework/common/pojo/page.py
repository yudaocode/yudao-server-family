"""分页参数与结果，对应 Java PageParam、PageResult。按分页查询见 app.framework.db 的 paginate。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

PAGE_SIZE_NONE = -1


class PageParamNullError(RuntimeError):
    """分页参数为 null 时 MyBatisUtils#buildPage 拆箱 NPE（系统异常）。"""


@dataclass(frozen=True, slots=True)
class PageParam:
    """Java PageParam：pageNo 从 1 开始，pageSize 默认 10。no_null、size_null 为请求显式传了空值（Spring 绑定为
    null），只有不做 @Valid 校验的接口会带着它们走到分页。"""

    page_no: int = 1
    page_size: int = 10
    no_null: bool = False
    size_null: bool = False


@dataclass(frozen=True, slots=True)
class PageResult[T]:
    """Java PageResult，响应是 `{list, total}`（Java 先输出 total，JSON 对象不分先后，不对齐）。"""

    items: Sequence[T]
    total: int

    def to_wire(self) -> dict[str, Any]:
        """响应里的 data：字段顺序 list、total。"""
        return {"list": list(self.items), "total": self.total}

    def map[R](self, convert: Callable[[T], R]) -> PageResult[R]:
        return PageResult([convert(item) for item in self.items], self.total)
