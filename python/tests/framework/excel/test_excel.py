"""Excel 读写与字典列，用例移植自 Go 参照 `go/internal/framework/excel/excel_test.go`。"""

from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest

from app.framework.dict import DictData, Dicts
from app.framework.excel import (
    EMPTY,
    ExcelFormatError,
    Sheet,
    UnsupportedFormatError,
    boolean,
    date_cell,
    date_time,
    dict_cell,
    dict_int,
    integer,
    long,
    multi_dict_cell,
    numeric,
    read,
    text,
    time_cell,
    write,
)
from app.framework.excel.read import column_index
from app.framework.excel.write import column_name, excel_serial, java_local_date_time

_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_ROOT_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="xl/workbook.xml"/></Relationships>'
)


def unzip(content: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}


def test_java_formats() -> None:
    cases = {
        datetime(2026, 1, 2, 3, 4): "2026-01-02T03:04",
        datetime(2026, 1, 2, 3, 4, 5): "2026-01-02T03:04:05",
        datetime(2026, 1, 2, 3, 4, 0, 120_000): "2026-01-02T03:04:00.120",
        datetime(2026, 1, 2, 3, 4, 5, 123_456): "2026-01-02T03:04:05.123456",
    }
    for value, want in cases.items():
        assert java_local_date_time(value) == want
    # POI DateUtil#getExcelDate：1900-03-01 为 61，时间部分按毫秒；带时区的值按墙上时间
    assert excel_serial(datetime(1900, 3, 1)) == 61
    assert excel_serial(datetime(2026, 12, 8, 12, tzinfo=timezone(timedelta(hours=8)))) == 46364.5
    for index, want in {0: "A", 25: "Z", 26: "AA", 701: "ZZ", 702: "AAA"}.items():
        assert column_name(index) == want
        assert column_index(want + "12") == index


def test_write_cells_styles_and_widths() -> None:
    big_id = 9007199254740993
    sheet = Sheet("数据 & <列表>", "编号", "名称", "状态", "创建时间")
    sheet.add(long(big_id), text("a\x01_x0041_<b>"), integer(1), date_time(datetime(2026, 1, 2, 3, 4, 5)))
    sheet.add(EMPTY, text("长" * 100), integer(None), date_time(None))
    content = sheet.xlsx()
    files = unzip(content)
    assert 'name="数据 &amp; &lt;列表&gt;"' in files["xl/workbook.xml"]
    sheet_xml = files["xl/worksheets/sheet1.xml"]
    # 编号：表头 6 字节、值 16 字节 → 18；名称：300 字节 → 255 封顶；状态：6 → 8；创建时间：12 与 19 → 21
    for want in (
        '<col min="1" max="1" width="18" customWidth="1"/>',
        '<col min="2" max="2" width="255" customWidth="1"/>',
        '<col min="3" max="3" width="8" customWidth="1"/>',
        '<col min="4" max="4" width="21" customWidth="1"/>',
        '<dimension ref="A1:D3"/>',
        '<c r="A1" s="1" t="s">',
        '<c r="C2"><v>1</v></c>',
        '<c r="D2" s="2"><v>46024.12783564815</v></c>',
        '<row r="3"><c r="B3" t="s">',
    ):
        assert want in sheet_xml
    assert 'r="A3"' not in sheet_xml and 'r="C3"' not in sheet_xml
    assert "a_x0001__x005F_x0041_&lt;b&gt;" in files["xl/sharedStrings.xml"]

    # 写出的文件能读回：Long 为文本、控制字符与 _xHHHH_ 原文还原
    rows = read(content)
    assert len(rows) == 2
    assert rows[0].string("名称") == "a\x01_x0041_<b>"
    assert rows[0].long("编号") == big_id
    assert rows[0].string("状态") == "1"
    assert rows[0].text("状态") is None  # 数值单元格不作为字典原文
    assert rows[1].long("编号") is None


def test_cell_too_long() -> None:
    sheet = Sheet("数据", "内容")
    sheet.add(text("😀" * 16384))
    with pytest.raises(ValueError, match="32767"):
        sheet.xlsx()


def test_row_width_must_match_headers() -> None:
    with pytest.raises(ValueError):
        Sheet("数据", "a", "b").add(text("x"))


async def test_write_response() -> None:
    sheet = Sheet("数据", "名称")
    sheet.add(text("x"))
    response = await write("API 访问日志.xls", sheet)
    assert response.status_code == 200
    assert response.headers["content-disposition"] == "attachment;filename=API+%E8%AE%BF%E9%97%AE%E6%97%A5%E5%BF%97.xls"
    assert response.headers["content-type"] == "application/vnd.ms-excel;charset=UTF-8"


def build_xlsx(shared: list[str], *sheets: str) -> bytes:
    """手工拼一个工作簿：各工作表的 sheetData 内容按顺序给出。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("_rels/.rels", _ROOT_RELS)
        book = [
            f'<workbook {_NS} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        ]
        rels = ['<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
        for index, data in enumerate(sheets, start=1):
            book.append(f'<sheet name="S{index}" sheetId="{index}" r:id="rId{index}"/>')
            rels.append(
                f'<Relationship Id="rId{index}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="/xl/worksheets/s{index}.xml"/>'
            )
            archive.writestr(
                f"xl/worksheets/s{index}.xml", f"<worksheet {_NS}><sheetData>{data}</sheetData></worksheet>"
            )
        book.append("</sheets></workbook>")
        rels.append("</Relationships>")
        archive.writestr("xl/workbook.xml", "".join(book))
        archive.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
        archive.writestr("xl/sharedStrings.xml", f"<sst {_NS}>" + "".join(shared) + "</sst>")
    return buffer.getvalue()


def test_read_sheets_headers_and_cell_types() -> None:
    shared = [
        "<si><t>登录名称</t></si>",
        "<si><r><t>部门</t></r><r><t>编号</t></r><rPh><t>ぶ</t></rPh></si>",
        '<si><t xml:space="preserve">  yunai  </t></si>',
        "<si><t>男</t></si>",
        "<si><t>   </t></si>",
    ]
    first = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
        '<c r="C1" t="inlineStr"><is><t>性别</t></is></c><c r="D1" t="inlineStr"><is><t>登录名称</t></is></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>1.9E1</v></c><c r="C2" t="s"><v>3</v></c>'
        '<c r="D2" t="str"><v>second</v></c></row>'
        '<row r="3"><c r="A3" t="s"><v>4</v></c><c r="C3" t="e"><v>#N/A</v></c></row>'
        '<row r="5"><c t="b"><v>1</v></c><c><v>0.000123</v></c><c t="inlineStr"><is><t>15601691300</t></is></c></row>'
    )
    # 第二个工作表的表头与第一个不同；只有表头的工作表没有数据
    second = (
        '<row r="1"><c r="B1" t="inlineStr"><is><t>登录名称</t></is></c></row>'
        '<row r="2"><c r="B2" t="inlineStr"><is><t>other</t></is></c></row>'
    )
    header_only = '<row r="1"><c r="A1" t="inlineStr"><is><t>x</t></is></c></row>'
    rows = read(build_xlsx(shared, first, second, header_only))
    assert len(rows) == 4  # 带错误单元格的行不是空行
    # 同名表头取第一列；文本去首尾空白
    assert rows[0].string("登录名称") == "yunai"
    assert rows[0].long("部门编号") == 19
    assert rows[0].text("性别") == "男"
    assert rows[1].string("登录名称") is None
    assert rows[1].string("性别") == "#N/A"
    assert rows[2].string("登录名称") == "true"
    assert rows[2].string("部门编号") == "0.000123"
    assert rows[2].long("性别") == 15601691300  # 文本数字按 BigDecimal#longValue
    assert rows[3].string("登录名称") == "other"
    assert rows[3].long("部门编号") is None

    bad = build_xlsx(
        [],
        '<row r="1"><c r="A1" t="inlineStr"><is><t>部门编号</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>1,500</t></is></c></row>',
    )
    with pytest.raises(ValueError):
        read(bad)[0].long("部门编号")


def test_read_rejects_broken_files() -> None:
    assert read(b"") == []
    with pytest.raises(UnsupportedFormatError):
        read(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1 xls")
    with pytest.raises(ExcelFormatError):
        read(b"PK\x03\x04 not a zip")
    # 第二个工作表结束标签不匹配：整体失败
    good = '<row r="1"><c r="A1" t="inlineStr"><is><t>a</t></is></c></row>'
    with pytest.raises(ExcelFormatError):
        read(build_xlsx([], good, '<row r="1"><c r="A1"><v>1</v></row></c>'))
    with pytest.raises(ExcelFormatError):
        read(build_xlsx([], '<row r="1"><c r="A1" t="s"><v>7</v></c></row>'))
    # 压缩比超过 100 倍
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/media/big.bin", bytes(2 << 20))
    with pytest.raises(ExcelFormatError, match="压缩比"):
        read(buffer.getvalue())


class FakeDicts:
    def __init__(self, data: dict[str, list[DictData]]) -> None:
        self.data = data

    async def get_dict_data_list(self, dict_type: str) -> list[DictData]:
        return self.data.get(dict_type, [])


async def test_dicts() -> None:
    dicts = Dicts(
        FakeDicts(
            {
                "status": [DictData("0", "开启"), DictData("1", "关闭"), DictData("1", "重复")],
                "bool": [DictData("true", "是"), DictData("x", "非整数")],
                "loose": [
                    DictData(" 1 ", "带空白"),
                    DictData("2.0", "小数"),
                    DictData("3abc", "尾部有字母"),
                    DictData(" ", "空白"),
                ],
            }
        )
    )
    for dict_type, value, want in (
        ("status", 1, "关闭"),
        ("status", 0, "开启"),
        ("status", 9, ""),
        ("bool", True, "是"),
    ):
        assert await dict_cell(dicts, dict_type, value) == text(want)
    assert await dict_cell(dicts, "status", None) == EMPTY
    assert await multi_dict_cell(dicts, "status", None) == EMPTY
    assert await multi_dict_cell(dicts, "status", [" 1", None, "", 0, 1]) == text("关闭、开启、关闭")
    assert await multi_dict_cell(dicts, "status", [1, 99]) == text("")
    assert await dict_int(dicts, "status", "重复") == 1
    assert await dict_int(dicts, "status", "无") is None
    assert await dict_int(dicts, "status", None) is None
    # hutool Convert 的宽松规则，逐条对照见 tests/framework/test_convert.py
    labels = ("带空白", "小数", "尾部有字母", "空白")
    assert [await dict_int(dicts, "loose", label) for label in labels] == [1, 2, 3, None]
    with pytest.raises(ValueError):
        await dict_int(dicts, "bool", "非整数")


def test_generated_column_types() -> None:
    """固定 Java ExcelUtils 实跑中 LocalDate 的日期格式与 LocalTime 的 1970-01-01 基准。"""
    sheet = Sheet("数据", "金额", "开关", "日期", "时刻")
    sheet.add(numeric(Decimal("123.450")), boolean(True), date_cell(date(2026, 2, 3)), time_cell(time(10, 20, 30)))
    sheet.add(numeric(0.125), boolean(False), date_cell(None), time_cell(None))
    files = unzip(sheet.xlsx())
    xml = files["xl/worksheets/sheet1.xml"]
    assert '<c r="A2"><v>123.450</v></c>' in xml
    assert '<c r="B2" t="b"><v>1</v></c>' in xml
    assert '<c r="C2" s="3"><v>46056</v></c>' in xml
    assert '<c r="D2" s="4"><v>25569.430902777778</v></c>' in xml
    assert '<c r="A3"><v>0.125</v></c>' in xml
    assert '<c r="B3" t="b"><v>0</v></c>' in xml
    assert 'formatCode="yyyy-MM-dd"' in files["xl/styles.xml"]
    assert 'formatCode="HH:mm:ss"' in files["xl/styles.xml"]
    with pytest.raises(ValueError):
        numeric(float("inf"))


@pytest.mark.parametrize("error", ["#N/A", "#DIV/0!"])
def test_error_cell_retains_text_but_rejects_long(error: str) -> None:
    xml = (
        '<row r="1"><c r="A1" t="str"><v>登录名称</v></c><c r="B1" t="str"><v>部门编号</v></c></row>'
        f'<row r="2"><c r="A2" t="e"><v>{error}</v></c><c r="B2" t="e"><v>{error}</v></c></row>'
    )
    [row] = read(build_xlsx([], xml))
    assert row.string("登录名称") == error
    with pytest.raises(ValueError, match="不能转换为 Long"):
        row.long("部门编号")
