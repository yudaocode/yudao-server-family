"""登录日志导出的 Excel 选型样板（openpyxl 候选，库仍待定，不进主工程依赖与默认检查）。

按 Java 9be291b8 `LoginLogController#exportLoginLog` 的写出调用写同一行：`ExcelUtils.write(response, "登录日志.xls",
"数据列表", LoginLogRespVO.class, ...)`。LoginLogRespVO 带 `@ExcelIgnoreUnannotated`，七个 `@ExcelProperty` 按字段声明
顺序成列：日志主键（Long，LONG_STRING_CONVERTER 写文本）、日志类型（DictConvert，system_login_type）、用户账号、登录
结果（DictConvert，system_login_result）、登录 IP、浏览器 UA、登录时间（LocalDateTime，日期格）。字典标签从本仓库的
初始化 SQL 读取（同 Java 样例的字典替身用种子数据的标签）。下载头照 ExcelUtils#write：`Content-Disposition:
attachment;filename=` 加 HttpUtils#encodeUtf8（URLEncoder.encode(UTF-8)）、`application/vnd.ms-excel;charset=UTF-8`。

用法（由 run.sh 调用）：
  login_log.py write <输出 xlsx> <输出 headers.json>
  login_log.py compare <Java 样例目录> <Python xlsx> <Python headers.json> <POI 检查 Python xlsx 的 JSON> <结果 JSON>
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook

SEED_SQL = Path(__file__).resolve().parents[2] / "sql" / "mysql" / "ruoyi-vue-pro.sql"
SHANGHAI = ZoneInfo("Asia/Shanghai")
FILENAME, SHEET = "登录日志.xls", "数据列表"
# LoginLogRespVO 的 @ExcelProperty（声明顺序）：表头、取值方式
COLUMNS = [
    ("日志主键", "id"),
    ("日志类型", "dict:system_login_type:log_type"),
    ("用户账号", "username"),
    ("登录结果", "dict:system_login_result:result"),
    ("登录 IP", "user_ip"),
    ("浏览器 UA", "user_agent"),
    ("登录时间", "create_time"),
]
# DateTimeFormat 未标注时 Fesod 2.1.0 对 LocalDateTime 用的格式（Java 工作簿 G2 的格式串）
DATE_FORMAT = "yyyy-MM-dd HH:mm:ss"
# 与 Java 样例相同的一行：文本长编号 2^53+1、账号登录、失败原因、闰日时间（Asia/Shanghai 墙上时间 2024-02-29 12:34:56）
ROW = {
    "id": 9007199254740993,
    "log_type": 100,
    "username": "excel-test",
    "result": 10,
    "user_ip": "127.0.0.1",
    "user_agent": "Family Excel Test",
    # 库里读出的 LocalDateTime 带服务端时区（app.framework.db.LocalDateTime），写格前换成墙上时间
    "create_time": datetime(2024, 2, 29, 4, 34, 56, tzinfo=UTC).astimezone(SHANGHAI),
}


def dict_labels(dict_type: str) -> dict[int, str]:
    """初始化 SQL 里 system_dict_data 的 (value → label)，只取未删除的行。"""
    pattern = re.compile(r"\(\d+, -?\d+, '([^']*)', '([^']*)', '" + re.escape(dict_type) + r"',.*?, b'([01])'\)")
    return {int(value): label for label, value, deleted in pattern.findall(SEED_SQL.read_text()) if deleted == "0"}


def encode_utf8(text: str) -> str:
    """HttpUtils#encodeUtf8 → URLEncoder.encode(text, UTF-8)：字母、数字与 `.-*_` 原样，空格为 `+`，其余按 UTF-8 百分号
    编码（大写十六进制）。quote_plus 另外放行 `~`，Java 编码成 `%7E`。"""
    return quote_plus(text, safe="*").replace("~", "%7E")


def export_headers(filename: str) -> dict[str, str]:
    return {
        "Content-Disposition": "attachment;filename=" + encode_utf8(filename),
        "contentType": "application/vnd.ms-excel;charset=UTF-8",
    }


def cell_values(row: dict[str, Any]) -> list[Any]:
    labels = {name: dict_labels(name) for name in ("system_login_type", "system_login_result")}
    values: list[Any] = []
    for _, source in COLUMNS:
        if source.startswith("dict:"):
            _, dict_type, field = source.split(":")
            # DictConvert：找不到标签时写空串（DictFrameworkUtils.parseDictDataLabel 返回 null，Fesod 写空单元格）
            values.append(labels[dict_type].get(row[field]))
        elif source == "id":
            values.append(str(row["id"]))  # LONG_STRING_CONVERTER：Long 写文本，避免丢精度
        elif source == "create_time":
            values.append(row["create_time"].astimezone(SHANGHAI).replace(tzinfo=None))
        else:
            values.append(row[source])
    return values


def write(path: Path, headers_path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = SHEET
    sheet.append([title for title, _ in COLUMNS])
    sheet.append(cell_values(ROW))
    sheet.cell(row=2, column=len(COLUMNS)).number_format = DATE_FORMAT
    workbook.save(path)
    headers_path.write_text(json.dumps(export_headers(FILENAME), ensure_ascii=False, indent=2) + "\n")


def read(path: Path) -> dict[str, Any]:
    """openpyxl 回读：工作表名、各格的类型（文本、数值、日期）与值。"""
    workbook = load_workbook(path)
    sheet = workbook.worksheets[0]
    rows = []
    for row in sheet.iter_rows():
        cells = []
        for cell in row:
            kind = "date" if cell.is_date else type(cell.value).__name__
            value = cell.value.isoformat() if isinstance(cell.value, datetime) else cell.value
            cells.append({"ref": cell.coordinate, "type": kind, "value": value, "format": cell.number_format})
        rows.append(cells)
    return {"sheets": [ws.title for ws in workbook.worksheets], "rows": rows}


def _poi_cells(inspected: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    [sheet] = inspected["sheets"]
    return sheet["name"], [cell for row in sheet["rows"] for cell in row["cells"]]


def compare(samples: Path, py_xlsx: Path, py_headers: Path, py_poi: Path, out: Path) -> bool:
    checks: list[dict[str, Any]] = []

    def check(name: str, want: Any, got: Any) -> None:
        checks.append({"check": name, "ok": want == got, "want": want, "got": got})

    java_cells = json.loads((samples / "login-log.cells.json").read_text())["login-log.xlsx"]
    java_sheet, java = _poi_cells(java_cells)
    py_sheet, py = _poi_cells(json.loads(py_poi.read_text()))
    # 1. POI 5.5.1 逐格读 Python 写出的工作簿，与 Java 工作簿的 POI 结果比较（样式编号、字体与列宽不比较）
    check("POI 工作表名", java_sheet, py_sheet)
    check("POI 单元格位置", [c["ref"] for c in java], [c["ref"] for c in py])
    check("POI 七列表头", [c["value"] for c in java[:7]], [c["value"] for c in py[:7]])
    check("POI 单元格类型", [c["type"] for c in java], [c["type"] for c in py])
    check("POI 首行值", [c["value"] for c in java[7:]], [c["value"] for c in py[7:]])
    check("POI 日期格", [c.get("date", False) for c in java], [c.get("date", False) for c in py])
    check("POI 日期格式串", java[-1]["format"], py[-1]["format"])
    # 2. openpyxl 回读两份工作簿：同一读取器看到的工作表、类型与值相同
    java_read, py_read = read(samples / "login-log.xlsx"), read(py_xlsx)
    check("openpyxl 工作表", java_read["sheets"], py_read["sheets"])

    def strip(rows: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
        return [[{k: v for k, v in c.items() if k != "format"} for c in row] for row in rows]

    check("openpyxl 各格类型与值", strip(java_read["rows"]), strip(py_read["rows"]))
    # 3. 下载头（ExcelUtils#write 的两项）
    check("下载头", json.loads((samples / "login-log.headers.json").read_text()), json.loads(py_headers.read_text()))
    ok = all(item["ok"] for item in checks)
    result = {"ok": ok, "checks": checks, "openpyxl": {"java": java_read, "python": py_read}}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    for item in checks:
        print(("一致  " if item["ok"] else "不一致") + " " + item["check"])
    return ok


def main(argv: list[str]) -> int:
    if argv[:1] == ["write"] and len(argv) == 3:
        write(Path(argv[1]), Path(argv[2]))
        return 0
    if argv[:1] == ["compare"] and len(argv) == 6:
        return 0 if compare(*(Path(arg) for arg in argv[1:])) else 3
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
