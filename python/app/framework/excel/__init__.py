"""Excel 导出与导入，对应 Java yudao-spring-boot-starter-excel 的 ExcelUtils、DictConvert（Apache Fesod Sheet）。
只用标准库 zipfile 与 xml.etree 读写 XLSX，不引入第三方库（同 Go 参照 `go/internal/framework/excel`）。"""

from __future__ import annotations

import dataclasses

from app.framework.common.pojo import PAGE_SIZE_NONE, PageParam
from app.framework.excel.dict_convert import dict_cell, dict_int, java_string, multi_dict_cell
from app.framework.excel.read import MAX_UNZIPPED_BYTES, ExcelFormatError, Row, UnsupportedFormatError, read
from app.framework.excel.write import (
    CONTENT_TYPE,
    EMPTY,
    Cell,
    Sheet,
    boolean,
    date_cell,
    date_time,
    integer,
    long,
    numeric,
    text,
    time_cell,
    write,
)


def export_page(page: PageParam) -> PageParam:
    """导出接口在绑定（与校验）之后 `setPageSize(PageParam.PAGE_SIZE_NONE)`：查全部，pageNo 不再参与。"""
    return dataclasses.replace(page, page_size=PAGE_SIZE_NONE, size_null=False)


__all__ = [
    "CONTENT_TYPE",
    "EMPTY",
    "MAX_UNZIPPED_BYTES",
    "Cell",
    "ExcelFormatError",
    "Row",
    "Sheet",
    "UnsupportedFormatError",
    "boolean",
    "date_cell",
    "date_time",
    "dict_cell",
    "dict_int",
    "export_page",
    "integer",
    "java_string",
    "long",
    "multi_dict_cell",
    "numeric",
    "read",
    "text",
    "time_cell",
    "write",
]
