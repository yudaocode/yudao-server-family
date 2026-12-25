"""用户导入的行解析（ExcelUtils.read(file, UserImportExcelVO.class)）：表头匹配、字典标签转值、部门编号转换；CSV 逐条
对照固定 Java 9be291b8 的实跑结果（tests/framework/fixtures/csv_import_probe.jsonl，由同目录的 CsvImportProbe.java
生成）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.framework.dict import DictData, Dicts
from app.framework.excel import EMPTY, Sheet, boolean, integer, text
from app.system.user.router import IMPORT_HEADERS, read_import_rows
from app.system.user.schemas import UserImportExcelVO

CSV_PROBE = Path(__file__).parents[1] / "framework" / "fixtures" / "csv_import_probe.jsonl"


class _FakeDicts:
    async def get_dict_data_list(self, dict_type: str) -> list[DictData]:
        return {
            "system_user_sex": [DictData("1", "男"), DictData("2", "女")],
            "common_status": [DictData("0", "开启"), DictData("1", "关闭")],
        }.get(dict_type, [])


def _xlsx(*rows: tuple[object, ...]) -> bytes:
    sheet = Sheet("用户列表", *IMPORT_HEADERS)
    for row in rows:
        sheet.add(*row)  # type: ignore[arg-type]
    return sheet.xlsx()


async def test_rows_map_headers_and_dict_labels() -> None:
    content = _xlsx(
        (text("yunai"), text("芋道"), text("1"), text("a@b.cn"), text("15601691300"), text("男"), text("开启")),
        (text("yuanma"), text("源码"), integer(2), EMPTY, EMPTY, text("女"), text("关闭")),
        # 字典列只认文本单元格；找不到的标签为 None
        (text("x"), EMPTY, EMPTY, EMPTY, integer(15601691301), integer(1), text("未知")),
    )
    rows = await read_import_rows(Dicts(_FakeDicts()), content)
    assert rows == [
        UserImportExcelVO("yunai", "芋道", 1, "a@b.cn", "15601691300", 1, 0),
        UserImportExcelVO("yuanma", "源码", 2, None, None, 2, 1),
        UserImportExcelVO("x", None, None, None, "15601691301", None, None),
    ]


async def test_dept_id_follows_big_decimal() -> None:
    """Fesod 按 BigDecimal#longValue 转换文本，布尔为 1 或 0。"""
    cells = (text("101.9"), text("1e2"), text(" 103 "), boolean(True))
    content = _xlsx(*((text("u"), EMPTY, cell, EMPTY, EMPTY, EMPTY, EMPTY) for cell in cells))
    rows = await read_import_rows(Dicts(_FakeDicts()), content)
    assert [row.dept_id for row in rows] == [101, 100, 103, 1]


async def test_dept_id_not_long_fails_whole_file() -> None:
    content = _xlsx((text("u"), EMPTY, text("研发部"), EMPTY, EMPTY, EMPTY, EMPTY))
    with pytest.raises(ValueError, match="部门编号"):
        await read_import_rows(Dicts(_FakeDicts()), content)


async def test_empty_content_has_no_rows() -> None:
    assert await read_import_rows(Dicts(_FakeDicts()), b"") == []


async def test_csv_matches_java() -> None:
    """每行为 [内容, 各行字段或根因异常的类名]；内容里单独的 U+DC80..U+DCFF 是原始字节。"""
    lines = CSV_PROBE.read_text(encoding="utf-8").split("\n")[:-1]
    assert len(lines) == 136
    dicts = Dicts(_FakeDicts())
    for line in lines:
        text_content, expected = json.loads(line)
        content = text_content.encode("utf-8", "surrogateescape")
        if isinstance(expected, str):
            with pytest.raises(ValueError):
                await read_import_rows(dicts, content)
            continue
        rows = await read_import_rows(dicts, content)
        fields = [[row.username, row.nickname, row.dept_id, row.email, row.mobile, row.sex, row.status] for row in rows]
        assert fields == expected, text_content
