"""Excel 导出，对应 Java ExcelUtils#write（Apache Fesod Sheet）。只用标准库 zipfile 写 XLSX，规则同 Go 参照
`go/internal/framework/excel/write.go`：

- 文件是 XLSX，文件名沿用 Java 的 `.xls`；只有一个工作表、一行表头；
- 表头样式同 Fesod DefaultStyle：宋体 14 号加粗、25% 灰（POI 索引色 22）实心填充、细边框、水平垂直居中、自动换行；
  内容单元格没有样式，日期另用数字格式 `yyyy-MM-dd HH:mm:ss`；
- 单元格类型按 Java 字段类型：Long 写文本（LongStringConverter）、Integer 写数值、LocalDateTime 写日期、String 写文本、
  null 不写；
- 列宽同 ColumnWidthMatchStyleStrategy：表头与各单元格的 UTF-8 字节数加 2 取最大，上限 255；数值按 BigDecimal#toString、
  日期按 LocalDateTime#toString 计长度；
- 响应头 `Content-Disposition: attachment;filename=<URLEncoder 编码>`、
  `Content-Type: application/vnd.ms-excel;charset=UTF-8`。整个文件在内存里生成后一次写出（放线程池），生成失败时按统一的
  JSON 错误响应（Java 写完才设置响应头，失败同样是 JSON）。
"""

from __future__ import annotations

import asyncio
import io
import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from xml.sax.saxutils import escape as _xml_escape

from starlette.responses import Response

from app.framework.web.request import java_url_encode

CONTENT_TYPE = "application/vnd.ms-excel;charset=UTF-8"
# ColumnWidthMatchStyleStrategy.MAX_COLUMN_WIDTH
_MAX_COLUMN_WIDTH = 255
# POI SpreadsheetVersion.EXCEL2007#getMaxTextLength：超过时 POI 抛 IllegalArgumentException
_MAX_CELL_LENGTH = 32767
_STYLE_HEADER = 1
_STYLE_DATE_TIME = 2
_EXCEL_EPOCH = date(1899, 12, 30)


class _Kind(Enum):
    EMPTY = 0
    TEXT = 1
    NUMBER = 2
    DATE_TIME = 3
    BOOLEAN = 4
    DATE = 5
    TIME = 6


@dataclass(frozen=True, slots=True)
class Cell:
    """导出的一个单元格；EMPTY 为空单元格（Java 字段为 null）。"""

    kind: _Kind
    text: str = ""
    number: int | float | Decimal = 0
    time: datetime | None = None

    def width(self) -> int | None:
        """参与列宽计算的 UTF-8 字节数；空单元格不参与。"""
        if self.kind is _Kind.TEXT:
            return len(self.text.encode("utf-8", "replace"))
        if self.kind is _Kind.NUMBER:
            return len(str(self.number))
        if self.kind is _Kind.BOOLEAN:
            return 4 if self.number else 5
        if self.kind in (_Kind.DATE_TIME, _Kind.DATE, _Kind.TIME):
            assert self.time is not None
            return len(java_local_date_time(self.time))
        return None


EMPTY = Cell(_Kind.EMPTY)


def text(value: str | None) -> Cell:
    """Java String：文本单元格；None 为空单元格。"""
    return EMPTY if value is None else Cell(_Kind.TEXT, text=value)


def long(value: int | None) -> Cell:
    """Java Long：写成文本，避免 Excel 按双精度丢失精度（LongStringConverter）。"""
    return EMPTY if value is None else Cell(_Kind.TEXT, text=str(value))


def integer(value: int | bool | None) -> Cell:
    """Java Integer（以及 Short、Byte）：数值单元格。"""
    return EMPTY if value is None else Cell(_Kind.NUMBER, number=int(value))


def numeric(value: Decimal | float | None) -> Cell:
    """Java BigDecimal、Double、Float 写数值。"""
    if value is None:
        return EMPTY
    if not Decimal(value).is_finite():
        raise ValueError("Excel 不支持非有限数字")
    return Cell(_Kind.NUMBER, number=value)


def boolean(value: bool | None) -> Cell:
    return EMPTY if value is None else Cell(_Kind.BOOLEAN, number=int(value))


def date_cell(value: date | None) -> Cell:
    return EMPTY if value is None else Cell(_Kind.DATE, time=datetime.combine(value, time()))


def time_cell(value: time | None) -> Cell:
    """Fesod LocalTime 以 1970-01-01 作为日期，仅显示时间。"""
    return EMPTY if value is None else Cell(_Kind.TIME, time=datetime.combine(date(1970, 1, 1), value))


def date_time(value: datetime | None) -> Cell:
    """Java LocalDateTime：日期单元格，按墙上时间写入（带时区的值取其本地字段）。"""
    return EMPTY if value is None else Cell(_Kind.DATE_TIME, time=value)


def java_local_date_time(value: datetime) -> str:
    """LocalDateTime#toString：秒与纳秒都为 0 时省略秒，小数按 3、6 位输出（Python 只到微秒）。"""
    result = value.strftime("%Y-%m-%dT%H:%M")
    if value.second == 0 and value.microsecond == 0:
        return result
    result += f":{value.second:02d}"
    if value.microsecond == 0:
        return result
    if value.microsecond % 1000 == 0:
        return result + f".{value.microsecond // 1000:03d}"
    return result + f".{value.microsecond:06d}"


def excel_serial(value: datetime) -> float:
    """POI DateUtil#getExcelDate（1900 日期系统）：墙上时间距 1899-12-30 的天数，时间部分精确到毫秒。"""
    days = (value.date() - _EXCEL_EPOCH).days
    millis = ((value.hour * 60 + value.minute) * 60 + value.second) * 1000 + value.microsecond // 1000
    return days + millis / 86_400_000


def _serial_text(value: float) -> str:
    """strconv.FormatFloat(v, 'f', -1, 64)：最短还原的定点写法。"""
    text_value = repr(value)
    if "e" in text_value or "E" in text_value:
        text_value = format(value, "f")
    return text_value[:-2] if text_value.endswith(".0") else text_value


class Sheet:
    """一个工作表的表头与数据，对应 ExcelUtils#write 的 sheetName、head、data。"""

    def __init__(self, name: str, *headers: str) -> None:
        self.name = name
        self.headers = list(headers)
        self.rows: list[Sequence[Cell]] = []

    def add(self, *cells: Cell) -> None:
        """追加一行，列数必须与表头相同。"""
        if len(cells) != len(self.headers):
            raise ValueError(f"Excel 行有 {len(cells)} 列，表头有 {len(self.headers)} 列")
        self.rows.append(cells)

    def xlsx(self) -> bytes:
        """生成 XLSX 文件的字节。单元格文本超过 32767 个 UTF-16 码元时报错（POI 同样抛异常，响应为系统异常）。"""
        shared = _SharedStrings()
        sheet_xml = self._sheet_xml(shared)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in (
                ("[Content_Types].xml", _CONTENT_TYPES_XML),
                ("_rels/.rels", _ROOT_RELS_XML),
                ("xl/workbook.xml", _workbook_xml(self.name)),
                ("xl/_rels/workbook.xml.rels", _WORKBOOK_RELS_XML),
                ("xl/styles.xml", _STYLES_XML),
                ("xl/sharedStrings.xml", shared.xml()),
                ("xl/worksheets/sheet1.xml", sheet_xml),
            ):
                archive.writestr(name, content.encode("utf-8", "surrogatepass"))
        return buffer.getvalue()

    def _sheet_xml(self, shared: _SharedStrings) -> str:
        widths = [0] * len(self.headers)
        data: list[str] = []

        def write_row(row: int, cells: Sequence[Cell], header: bool) -> None:
            data.append(f'<row r="{row}">')
            for col, cell in enumerate(cells):
                size = cell.width()
                if size is not None:
                    widths[col] = max(widths[col], min(size + 2, _MAX_COLUMN_WIDTH))
                ref = column_name(col) + str(row)
                if cell.kind is _Kind.TEXT:
                    if _utf16_length(cell.text) > _MAX_CELL_LENGTH:
                        raise ValueError(f"Excel 单元格 {ref} 的文本超过 {_MAX_CELL_LENGTH} 个字符")
                    style = f' s="{_STYLE_HEADER}"' if header else ""
                    data.append(f'<c r="{ref}"{style} t="s"><v>{shared.index(cell.text)}</v></c>')
                elif cell.kind is _Kind.NUMBER:
                    data.append(f'<c r="{ref}"><v>{cell.number}</v></c>')
                elif cell.kind is _Kind.BOOLEAN:
                    data.append(f'<c r="{ref}" t="b"><v>{cell.number}</v></c>')
                elif cell.kind in (_Kind.DATE_TIME, _Kind.DATE, _Kind.TIME):
                    assert cell.time is not None
                    serial = _serial_text(excel_serial(cell.time))
                    date_style = {_Kind.DATE_TIME: _STYLE_DATE_TIME, _Kind.DATE: 3, _Kind.TIME: 4}[cell.kind]
                    data.append(f'<c r="{ref}" s="{date_style}"><v>{serial}</v></c>')
            data.append("</row>")

        write_row(1, [text(header) for header in self.headers], True)
        for index, row in enumerate(self.rows):
            write_row(index + 2, row, False)

        out = [_XML_HEADER, '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
        if self.headers:
            out.append(f'<dimension ref="A1:{column_name(len(self.headers) - 1)}{len(self.rows) + 1}"/>')
        out.append('<sheetViews><sheetView workbookViewId="0"/></sheetViews><sheetFormatPr defaultRowHeight="15"/>')
        if widths:
            out.append("<cols>")
            for col, width in enumerate(widths):
                out.append(f'<col min="{col + 1}" max="{col + 1}" width="{width}" customWidth="1"/>')
            out.append("</cols>")
        out.append("<sheetData>")
        out.extend(data)
        out.append("</sheetData></worksheet>")
        return "".join(out)


def column_name(index: int) -> str:
    """列下标（从 0 开始）转列名：0 → A，26 → AA。"""
    name = ""
    while index >= 0:
        name = chr(ord("A") + index % 26) + name
        index = index // 26 - 1
    return name


def _utf16_length(value: str) -> int:
    return len(value) if value.isascii() else len(value.encode("utf-16-le", "surrogatepass")) // 2


class _SharedStrings:
    def __init__(self) -> None:
        self.values: list[str] = []
        self.seen: dict[str, int] = {}

    def index(self, value: str) -> int:
        found = self.seen.get(value)
        if found is not None:
            return found
        self.seen[value] = len(self.values)
        self.values.append(value)
        return len(self.values) - 1

    def xml(self) -> str:
        count = len(self.values)
        out = [
            _XML_HEADER,
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            f'count="{count}" uniqueCount="{count}">',
        ]
        for value in self.values:
            out.append('<si><t xml:space="preserve">')
            out.append(escape_text(value))
            out.append("</t></si>")
        out.append("</sst>")
        return "".join(out)


_ESCAPE_AT = re.compile(r"_x[0-9A-Fa-f]{4}_")
_NEEDS_ESCAPE = re.compile(r"[&<>_\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")


def escape_text(value: str) -> str:
    """XML 转义；XML 1.0 不允许的控制字符按 OOXML 的 `_xHHHH_` 写出（POI 同样如此），文本里原有的 `_xHHHH_` 写成
    `_x005F_xHHHH_`，读取时还原为原文。落单的代理项同样写成 `_xHHHH_`。"""
    if not _NEEDS_ESCAPE.search(value):
        return value
    out: list[str] = []
    for index, ch in enumerate(value):
        if ch == "&":
            out.append("&amp;")
        elif ch == "<":
            out.append("&lt;")
        elif ch == ">":
            out.append("&gt;")
        elif ch == "_" and _ESCAPE_AT.match(value, index):
            out.append("_x005F_")
        elif ch in "\t\n\r":
            out.append(ch)
        elif ch < " " or ch in "\ufffe\uffff" or "\ud800" <= ch <= "\udfff":
            out.append(f"_x{ord(ch):04X}_")
        else:
            out.append(ch)
    return "".join(out)


def _workbook_xml(sheet_name: str) -> str:
    return (
        _XML_HEADER + '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="'
        + _xml_escape(sheet_name, {'"': "&quot;"})
        + '" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )


async def write(filename: str, sheet: Sheet) -> Response:
    """ExcelUtils#write：生成文件并以附件响应；生成失败时抛出，由统一异常处理按系统异常响应 JSON。"""
    content = await asyncio.to_thread(sheet.xlsx)
    headers = {"Content-Disposition": "attachment;filename=" + java_url_encode(filename)}
    return Response(content, headers=headers, media_type=CONTENT_TYPE)


_XML_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

_CONTENT_TYPES_XML = (
    _XML_HEADER + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    '<Override PartName="/xl/sharedStrings.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
    "</Types>"
)

_ROOT_RELS_XML = (
    _XML_HEADER + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="xl/workbook.xml"/></Relationships>'
)

_WORKBOOK_RELS_XML = (
    _XML_HEADER + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
    'Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/>'
    '<Relationship Id="rId3" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
    'Target="sharedStrings.xml"/></Relationships>'
)

# cellXfs：0 默认，1 表头（Fesod DefaultStyle#headCellStyle），2 日期时间，3 日期，4 时间
_STYLES_XML = (
    _XML_HEADER + '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<numFmts count="3"><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd\\ hh:mm:ss"/>'
    '<numFmt numFmtId="165" formatCode="yyyy-MM-dd"/><numFmt numFmtId="166" formatCode="HH:mm:ss"/></numFmts>'
    '<fonts count="2"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
    '<font><b/><sz val="14"/><name val="宋体"/></font></fonts>'
    '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor indexed="22"/></patternFill></fill></fills>'
    '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>'
    '<border><left style="thin"><color indexed="8"/></left><right style="thin"><color indexed="8"/></right>'
    '<top style="thin"><color indexed="8"/></top><bottom style="thin"><color indexed="8"/></bottom><diagonal/>'
    "</border></borders>"
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" '
    'applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/><protection locked="1"/></xf>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="166" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)
