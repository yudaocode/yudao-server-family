"""分页参数与结果，对应 Java PageParam、PageResult，以及 MyBatis-Plus 分页插件 + BaseMapperX#selectPage 的查询方式。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import RowMapping, Select, func
from sqlalchemy.ext.asyncio import AsyncSession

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
    """Java PageResult：Jackson 输出 `{list, total}`。"""

    items: Sequence[T]
    total: int

    def to_wire(self) -> dict[str, Any]:
        """响应里的 data：字段顺序 list、total。"""
        return {"list": list(self.items), "total": self.total}

    def map[R](self, convert: Callable[[T], R]) -> PageResult[R]:
        return PageResult([convert(item) for item in self.items], self.total)


async def paginate(
    session: AsyncSession, stmt: Select[Any], order_by: Sequence[Any], page: PageParam
) -> PageResult[RowMapping]:
    """先 COUNT，为 0 时不查列表；PAGE_SIZE_NONE 时查全部、总数取列表长度。pageNo 小于 1 时偏移按 0，pageSize 为 0
    时列表为空。只有不做 @Valid 的接口会遇到：pageSize 为 null，或不是 PAGE_SIZE_NONE 时 pageNo 为 null，按系统异常；
    pageSize 为其它负数时分页插件不统计总数、不加 LIMIT，查全部、总数为 0。"""
    if page.page_size == PAGE_SIZE_NONE and not page.size_null:
        rows = list((await session.execute(stmt.order_by(*order_by))).mappings())
        return PageResult(rows, len(rows))
    if page.size_null or page.no_null:
        raise PageParamNullError("分页参数为 null（MyBatisUtils#buildPage 拆箱 NPE）")
    if page.page_size < 0:
        return PageResult(list((await session.execute(stmt.order_by(*order_by))).mappings()), 0)
    count_stmt = stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    total = int((await session.execute(count_stmt)).scalar_one())
    if total == 0 or page.page_size == 0:
        return PageResult([], total)
    offset = (page.page_no - 1) * page.page_size if page.page_no > 0 else 0
    rows = list((await session.execute(stmt.order_by(*order_by).offset(offset).limit(page.page_size))).mappings())
    return PageResult(rows, total)
