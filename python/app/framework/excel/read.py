"""Excel 导入，对应 Java ExcelUtils#read(file, head)，规则同 Go 参照 `go/internal/framework/excel/read.go`。

同 Fesod 按文件头识别 XLSX、XLS，其它内容都按 CSV 读（`csv_records.py`、`_read_csv`）；XLS（BIFF）不支持。XLSX 的规则：
读取全部工作表（不含图表页），每个工作表第一行为表头，按表头文字（同名时取第一列）匹配列，跳过空行；文本按 Java
String#trim 去首尾空白（Fesod autoTrim），去完为空按空单元格。任何一个工作表解析失败都整体报错，调用方在解析成功之后
才写库。压缩包逐条目解压检查，实际解压总量不超过 MAX_UNZIPPED_BYTES，单个条目解压超过 100 KB 后
压缩比不超过 100 倍（POI ZipSecureFile 的最小压缩比 0.01）；`.xml`、`.rels` 条目按严格 XML 检查（结束标签与嵌套不对
即失败，同 Java SAX）。
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

from app.framework.common.util.convert import NumberFormatError, big_decimal_int
from app.framework.common.util.text import has_text
from app.framework.excel.csv_records import read_records

# 导入文件解压后的总字节上限（Java 没有总量上限，与 Go、Rust 一致）
MAX_UNZIPPED_BYTES = 256 << 20
# POI ZipSecureFile：条目解压超过这个字节数后才检查压缩比
_ZIP_GRACE_ENTRY_BYTES = 100 << 10
# POI ZipSecureFile.MIN_INFLATE_RATIO = 0.01
_ZIP_MAX_INFLATE_RATIO = 100
_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
# Fesod ExcelTypeEnum 识别 XLSX、XLS 的文件头
_XLSX_MAGIC = b"PK\x03\x04"
_XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")


class ExcelFormatError(ValueError):
    """文件不是合法的 XLSX（Java Fesod 抛异常，按系统异常响应）。"""


class UnsupportedFormatError(ExcelFormatError):
    """内容是 XLS（BIFF），Java Fesod 能读。"""

    def __init__(self) -> None:
        super().__init__("不支持 xls（BIFF）格式的 Excel 文件")


_EMPTY = 0
_STRING = 1
_NUMBER = 2
_BOOL = 3


@dataclass(frozen=True, slots=True)
class _Value:
    kind: int = _EMPTY
    text: str = ""  # 文本；数值为 <v> 原文；布尔为 "true"/"false"


_NONE = _Value()


@dataclass(frozen=True, slots=True)
class Row:
    """导入的一行。"""

    columns: dict[str, int]
    cells: list[_Value]

    def _cell(self, header: str) -> _Value:
        index = self.columns.get(header)
        if index is None or index >= len(self.cells):
            return _NONE
        return self.cells[index]

    def string(self, header: str) -> str | None:
        """Java String 字段：文本原样，数值按 BigDecimal#toPlainString（整数不带小数点），布尔为 true/false；空单元格
        为 None。"""
        cell = self._cell(header)
        if cell.kind in (_STRING, _BOOL):
            return cell.text
        if cell.kind == _NUMBER:
            return plain_number(cell.text)
        return None

    def text(self, header: str) -> str | None:
        """字典列的原文：只取文本单元格（Fesod ReadCellData#getStringValue，数值与布尔单元格为 None）。"""
        cell = self._cell(header)
        return cell.text if cell.kind == _STRING else None

    def long(self, header: str) -> int | None:
        """Java Long 字段：数值与文本都按 BigDecimal#longValue（小数截断，超出范围时取低 64 位），布尔为 1 或 0；无法
        转换时报错（Fesod 抛 ExcelDataConvertException，Java 按系统异常响应）。"""
        cell = self._cell(header)
        if cell.kind == _EMPTY:
            return None
        if cell.kind == _BOOL:
            return 1 if cell.text == "true" else 0
        try:
            return big_decimal_int(cell.text, 64)
        except NumberFormatError as error:
            raise ValueError(f"Excel 列「{header}」的值({cell.text}) 不能转换为 Long") from error


def plain_number(raw: str) -> str:
    """BigDecimal#toPlainString（XLSX 的 <v> 原文按 BigDecimal 解析；整数值不带小数点）。"""
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return raw
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f")


def read(content: bytes) -> list[Row]:
    """ExcelUtils#read(file, head)：内容为空时返回空列表。"""
    if not content:
        return []
    if content.startswith(_XLS_MAGIC):
        raise UnsupportedFormatError
    if not content.startswith(_XLSX_MAGIC):
        return _read_csv(content)
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as error:
        raise ExcelFormatError(f"Excel 文件不是合法的 xlsx: {error}") from error
    with archive:
        entries = _check_package(archive)
    shared = _shared_strings(entries)
    rows: list[Row] = []
    for name, path in _worksheet_paths(entries):
        data = entries.get(path)
        if data is None:
            raise ExcelFormatError(f"Excel 工作表「{name}」缺少 {path}")
        try:
            sheet_rows = _read_sheet(data, shared)
        except ExcelFormatError as error:
            raise ExcelFormatError(f"Excel 工作表「{name}」解析失败: {error}") from error
        rows.extend(_to_rows(sheet_rows, skip_blank=True))
    return rows


def _read_csv(content: bytes) -> list[Row]:
    """第一条记录为表头。单元格都是文本：没有内容或全是空白（Character#isWhitespace）时为空单元格，否则按 String#trim
    去首尾空白，只剩控制字符时是空串。与工作表不同，全是空单元格的行（如 `,,`）也算一行数据。"""
    rows = [
        [_Value(_STRING, _java_trim(value)) if value and has_text(value) else _NONE for value in record]
        for record in read_records(content)
    ]
    return _to_rows(rows, skip_blank=False)


def _check_package(archive: zipfile.ZipFile) -> dict[str, ElementTree.Element]:
    """逐条目解压（按实际字节数计量，声明的大小可以伪造），检查总量、压缩比与 XML 结构，返回 XML 条目的解析结果。"""
    entries: dict[str, ElementTree.Element] = {}
    total = 0
    for info in archive.infolist():
        if info.filename.endswith("/"):
            continue
        is_xml = info.filename.endswith((".xml", ".rels"))
        chunks: list[bytes] = []
        read_bytes = 0
        try:
            with archive.open(info) as stream:
                while True:
                    chunk = stream.read(min(1 << 16, MAX_UNZIPPED_BYTES - total - read_bytes + 1))
                    if not chunk:
                        break
                    read_bytes += len(chunk)
                    if is_xml:
                        chunks.append(chunk)
                    if total + read_bytes > MAX_UNZIPPED_BYTES:
                        raise ExcelFormatError(f"Excel 文件解压后超过 {MAX_UNZIPPED_BYTES} 字节")
        except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError) as error:
            # zlib.error 是 Exception 的子类，单独处理
            raise ExcelFormatError(f"Excel 文件条目 {info.filename} 无法读取: {error}") from error
        except Exception as error:
            if isinstance(error, ExcelFormatError):
                raise
            raise ExcelFormatError(f"Excel 文件条目 {info.filename} 无法读取: {error}") from error
        total += read_bytes
        if read_bytes > _ZIP_GRACE_ENTRY_BYTES and read_bytes > info.compress_size * _ZIP_MAX_INFLATE_RATIO:
            raise ExcelFormatError(f"Excel 文件条目 {info.filename} 的压缩比超过 {_ZIP_MAX_INFLATE_RATIO} 倍")
        if is_xml:
            try:
                entries[info.filename] = ElementTree.fromstring(b"".join(chunks))
            except ElementTree.ParseError as error:
                raise ExcelFormatError(f"Excel 文件条目 {info.filename} 不是合法的 XML: {error}") from error
    return entries


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _relationships(root: ElementTree.Element) -> list[tuple[str, str, str]]:
    return [
        (item.get("Id", ""), item.get("Type", ""), item.get("Target", ""))
        for item in root
        if _local(item.tag) == "Relationship"
    ]


def _worksheet_paths(entries: dict[str, ElementTree.Element]) -> list[tuple[str, str]]:
    """按 workbook.xml 的顺序列出工作表（关系类型为 worksheet，图表页等不读）。"""
    workbook_path = "xl/workbook.xml"
    root_rels = entries.get("_rels/.rels")
    if root_rels is not None:
        for _, kind, target in _relationships(root_rels):
            if kind.endswith("/officeDocument"):
                workbook_path = target.removeprefix("/")
    workbook = entries.get(workbook_path)
    if workbook is None:
        raise ExcelFormatError(f"Excel 文件缺少 {workbook_path}")
    directory = posixpath.dirname(workbook_path)
    rels_path = posixpath.join(directory, "_rels", posixpath.basename(workbook_path) + ".rels")
    targets: dict[str, str] = {}
    rels = entries.get(rels_path)
    if rels is not None:
        for rel_id, kind, target in _relationships(rels):
            if kind.endswith("/worksheet"):
                targets[rel_id] = _resolve_part(directory, target)
    sheets: list[tuple[str, str]] = []
    for sheets_node in workbook:
        if _local(sheets_node.tag) != "sheets":
            continue
        for sheet in sheets_node:
            if _local(sheet.tag) != "sheet":
                continue
            for attr, value in sheet.attrib.items():
                if _local(attr) == "id" and value in targets:
                    sheets.append((sheet.get("name", ""), targets[value]))
    return sheets


def _resolve_part(directory: str, target: str) -> str:
    if target.startswith("/"):
        return target.removeprefix("/")
    return posixpath.normpath(posixpath.join(directory, target))


def _rich_text(node: ElementTree.Element) -> str:
    """<si> 与 <is>：直接的 <t> 或各 <r> 的 <t> 拼接；注音 <rPh> 不计入。"""
    parts: list[str] = []
    for child in node:
        name = _local(child.tag)
        if name == "t":
            parts.append(child.text or "")
        elif name == "r":
            for run_child in child:
                if _local(run_child.tag) == "t":
                    parts.append(run_child.text or "")
    return decode_escapes("".join(parts))


def decode_escapes(value: str) -> str:
    """还原 OOXML 的 `_xHHHH_` 转义（POI XSSFRichTextString#utfDecode）。"""
    if "_x" not in value:
        return value
    return _ESCAPE.sub(lambda match: chr(int(match.group(1), 16)), value)


def _shared_strings(entries: dict[str, ElementTree.Element]) -> list[str]:
    root = entries.get("xl/sharedStrings.xml")
    if root is None:
        return []
    return [_rich_text(item) for item in root if _local(item.tag) == "si"]


def _read_sheet(root: ElementTree.Element, shared: list[str]) -> list[list[_Value]]:
    """读出各行的单元格（按列下标放置），行按出现顺序。"""
    rows: list[list[_Value]] = []
    for data in root:
        if _local(data.tag) != "sheetData":
            continue
        for row in data:
            if _local(row.tag) != "row":
                continue
            cells: list[_Value] = []
            next_column = 0
            for cell in row:
                if _local(cell.tag) != "c":
                    continue
                column = next_column
                ref = cell.get("r")
                if ref:
                    parsed = column_index(ref)
                    if parsed is None:
                        raise ExcelFormatError(f"单元格引用 {ref!r} 不合法")
                    column = parsed
                next_column = column + 1
                value = _auto_trim(_cell_of(cell, shared))
                while len(cells) <= column:
                    cells.append(_NONE)
                cells[column] = value
            rows.append(cells)
    return rows


def _child_text(cell: ElementTree.Element, name: str) -> str | None:
    for child in cell:
        if _local(child.tag) == name:
            return child.text or ""
    return None


def _cell_of(cell: ElementTree.Element, shared: list[str]) -> _Value:
    kind = cell.get("t", "")
    value = _child_text(cell, "v")
    if kind == "s":
        if value is None:
            return _NONE
        text = value.strip()
        if not re.fullmatch(r"[+-]?[0-9]+", text) or not 0 <= int(text) < len(shared):
            raise ExcelFormatError(f"共享字符串编号 {value!r} 不存在")
        return _Value(_STRING, shared[int(text)])
    if kind == "inlineStr":
        for child in cell:
            if _local(child.tag) == "is":
                return _Value(_STRING, _rich_text(child))
        return _Value(_STRING, "")
    # Fesod 将错误单元格的原文交给字段转换器，String 保留 #N/A 等文本，Long 转换失败。
    if kind in ("str", "d", "e"):
        return _NONE if value is None else _Value(_STRING, decode_escapes(value))
    if kind == "b":
        if value is None:
            return _NONE
        return _Value(_BOOL, "true" if value.strip() == "1" else "false")
    if kind in ("", "n"):
        if value is None or not value.strip():
            return _NONE
        raw = value.strip()
        try:
            Decimal(raw)
        except InvalidOperation as error:
            raise ExcelFormatError(f"数值 {raw!r} 不合法") from error
        return _Value(_NUMBER, raw)
    raise ExcelFormatError(f"单元格类型 {kind!r} 不支持")


def column_index(ref: str) -> int | None:
    """单元格引用（如 AB12）的列下标，从 0 开始；不合法时为 None。"""
    index = letters = 0
    for ch in ref:
        upper = ch.upper()
        if not ("A" <= upper <= "Z") or not ch.isascii():
            break
        index = index * 26 + ord(upper) - ord("A") + 1
        letters += 1
        if index > 16384:
            return None
    return index - 1 if letters else None


def _auto_trim(cell: _Value) -> _Value:
    """Java String#trim 去掉首尾不大于空格的字符，去完为空按空单元格（ReadCellData#checkEmpty）。"""
    if cell.kind != _STRING:
        return cell
    trimmed = _java_trim(cell.text)
    return _Value(_STRING, trimmed) if trimmed else _NONE


def _java_trim(value: str) -> str:
    start, end = 0, len(value)
    while start < end and value[start] <= " ":
        start += 1
    while end > start and value[end - 1] <= " ":
        end -= 1
    return value[start:end]


def _to_rows(sheet_rows: list[list[_Value]], *, skip_blank: bool) -> list[Row]:
    """第一行为表头，其余为数据；skip_blank 为真时跳过空行。"""
    if not sheet_rows:
        return []
    columns: dict[str, int] = {}
    for index, cell in enumerate(sheet_rows[0]):
        if cell.kind in (_STRING, _BOOL):
            name = cell.text
        elif cell.kind == _NUMBER:
            name = plain_number(cell.text)
        else:
            continue
        if name and name not in columns:
            columns[name] = index
    return [
        Row(columns, cells) for cells in sheet_rows[1:] if not skip_blank or any(cell.kind != _EMPTY for cell in cells)
    ]


__all__ = ["MAX_UNZIPPED_BYTES", "ExcelFormatError", "Row", "UnsupportedFormatError", "read"]
