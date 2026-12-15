"""Excel 选型取证：把 xlsx 逐格转成与固定 Java 样例 login-log.cells.json（POI 逐格结果）相同结构的 JSON，并做比较。

只用标准库读工作簿 XML，不经被比较的 PHP 库。各字段照 POI 的取值：
- type：STRING（s、inlineStr、str）、NUMERIC、BOOLEAN、ERROR，有 <f> 为 FORMULA，没有值为 BLANK；
- value：文本或数值（<v> 原文按 double）；日期格式的数值单元格另带 date: true（DateUtil.isCellDateFormatted）；
- format：numFmtId 的自定义格式，否则内置格式（0 为 General）；
- font：字体名/字号[/bold][/italic]；fill：填充样式名/前景色（indexed:N、rgb:AARRGGBB、theme:N、none）；
- align：水平/垂直[/wrap]，缺省 GENERAL/BOTTOM；border：左、右、上、下的线型，缺省 NONE（样例四边相同，看不出 POI 的顺序）；
- 行高：<row ht>，否则 sheetFormatPr 的 defaultRowHeight；列宽：int(width * 256) // 256。两者都没有写出时记 null，
  不猜 POI 的缺省值（比较时按差异报出）。

用法：
  python3 -I cells.py dump <xlsx>                 逐格 JSON 写到标准输出（顶层键是文件名）
  python3 -I cells.py compare <实际.json> <预期.json> <文件名>  逐字段比较，有差异时退出码 1
"""

import json
import posixpath
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P = "{http://schemas.openxmlformats.org/package/2006/relationships}"
BUILTIN_FORMATS = {
    0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%", 11: "0.00E+00", 12: "# ?/?",
    13: "# ??/??", 14: "m/d/yy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM", 19: "h:mm:ss AM/PM",
    20: "h:mm", 21: "h:mm:ss", 22: "m/d/yy h:mm", 37: "#,##0 ;(#,##0)", 38: "#,##0 ;[Red](#,##0)",
    39: "#,##0.00;(#,##0.00)", 40: "#,##0.00;[Red](#,##0.00)", 45: "mm:ss", 46: "[h]:mm:ss", 47: "mm:ss.0",
    48: "##0.0E+0", 49: "@",
}
# POI FillPatternType
FILL_PATTERNS = {
    "none": "NO_FILL", "solid": "SOLID_FOREGROUND", "mediumGray": "FINE_DOTS", "darkGray": "ALT_BARS",
    "lightGray": "SPARSE_DOTS", "darkHorizontal": "THICK_HORZ_BANDS", "darkVertical": "THICK_VERT_BANDS",
    "darkDown": "THICK_BACKWARD_DIAG", "darkUp": "THICK_FORWARD_DIAG", "darkGrid": "BIG_SPOTS",
    "darkTrellis": "BRICKS", "lightHorizontal": "THIN_HORZ_BANDS", "lightVertical": "THIN_VERT_BANDS",
    "lightDown": "THIN_BACKWARD_DIAG", "lightUp": "THIN_FORWARD_DIAG", "lightGrid": "SQUARES",
    "lightTrellis": "DIAMONDS", "gray125": "LESS_DOTS", "gray0625": "LEAST_DOTS",
}
# 两个 PHP 库只能写 RGB：Fesod 默认表头的 GREY_25_PERCENT（调色板 22）在默认调色板里是 C0C0C0
PALETTE_EQUIVALENT = {"indexed:22": "rgb:FFC0C0C0"}


def truthy(element, name, default=False):
    if element is None:
        return default
    value = element.get(name)
    return default if value is None else value in ("1", "true")


def upper_snake(value):
    return re.sub(r"(?<!^)([A-Z])", r"_\1", value).upper()


def number_text(value):
    number = float(value)
    return int(number) if number.is_integer() else number


def color(element):
    if element is None:
        return "none"
    if element.get("indexed") is not None:
        return "indexed:" + element.get("indexed")
    if element.get("rgb") is not None:
        rgb = element.get("rgb").upper()
        return "rgb:" + ("FF" + rgb if len(rgb) == 6 else rgb)
    if element.get("theme") is not None:
        return "theme:" + element.get("theme")
    return "none"


def styles(z):
    if "xl/styles.xml" not in z.namelist():
        return lambda index: {"format": "General", "font": "Calibri/11", "fill": "NO_FILL/none",
                              "align": "GENERAL/BOTTOM", "border": "NONE,NONE,NONE,NONE"}
    root = ET.fromstring(z.read("xl/styles.xml"))
    formats = {int(f.get("numFmtId")): f.get("formatCode") for f in root.iter(M + "numFmt")}
    fonts = []
    for font in root.find(M + "fonts") or []:
        name = font.find(M + "name")
        size = font.find(M + "sz")
        text = f"{'' if name is None else name.get('val')}/{number_text(size.get('val')) if size is not None else 11}"
        if font.find(M + "b") is not None and truthy(font.find(M + "b"), "val", True):
            text += "/bold"
        if font.find(M + "i") is not None and truthy(font.find(M + "i"), "val", True):
            text += "/italic"
        fonts.append(text)
    fills = []
    for fill in root.find(M + "fills") or []:
        pattern = fill.find(M + "patternFill")
        kind = "none" if pattern is None else pattern.get("patternType", "none")
        fills.append(f"{FILL_PATTERNS.get(kind, upper_snake(kind))}/"
                     f"{color(None if pattern is None else pattern.find(M + 'fgColor'))}")
    borders = []
    for border in root.find(M + "borders") or []:
        sides = []
        for side in ("left", "right", "top", "bottom"):
            element = border.find(M + side)
            style = None if element is None else element.get("style")
            sides.append("NONE" if style in (None, "none") else upper_snake(style))
        borders.append(",".join(sides))
    xfs = list(root.find(M + "cellXfs") or [])

    def resolve(index):
        xf = xfs[index] if index < len(xfs) else None
        get = (lambda name: 0) if xf is None else (lambda name: int(xf.get(name, "0")))
        alignment = None if xf is None else xf.find(M + "alignment")
        horizontal = "GENERAL" if alignment is None else upper_snake(alignment.get("horizontal", "general"))
        vertical = "BOTTOM" if alignment is None else upper_snake(alignment.get("vertical", "bottom"))
        align = f"{horizontal}/{vertical}" + ("/wrap" if truthy(alignment, "wrapText") else "")
        number_format = formats.get(get("numFmtId"), BUILTIN_FORMATS.get(get("numFmtId"), "General"))
        return {"format": number_format, "font": fonts[get("fontId")], "fill": fills[get("fillId")],
                "align": align, "border": borders[get("borderId")]}

    return resolve


def is_date_format(number_format):
    """POI DateUtil.isADateFormat 的简化：内置日期格式，或去掉引号文字、转义、方括号后只剩日期时间字符。"""
    if number_format in {BUILTIN_FORMATS[i] for i in (14, 15, 16, 17, 18, 19, 20, 21, 22, 45, 46, 47)}:
        return True
    text = number_format.split(";")[0]
    if re.search(r"\[(h+|m+|s+)\]", text, re.I):
        return True
    text = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", text)
    text = re.sub(r"(?i)am/pm|a/p", "", text)
    return bool(re.search(r"[yYmMdDhHsS]", text)) and re.fullmatch(r"[yYmMdDhHsS\-/,. :T年月日]+0*", text) is not None


def column_index(ref):
    index = 0
    for letter in re.match(r"[A-Z]+", ref).group(0):
        index = index * 26 + ord(letter) - 64
    return index - 1


def dump(path):
    with zipfile.ZipFile(path) as z:
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        targets = {}
        for rel in rels.iter(P + "Relationship"):
            target = rel.get("Target")
            targets[rel.get("Id")] = target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target)
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(M + "si"):
                shared.append("".join(t.text or "" for t in si.findall(M + "t") + si.findall(f"{M}r/{M}t")))
        style = styles(z)
        sheets = []
        for sheet in ET.fromstring(z.read("xl/workbook.xml")).iter(M + "sheet"):
            root = ET.fromstring(z.read(targets[sheet.get(R + "id")]))
            format_pr = root.find(M + "sheetFormatPr")
            default_height = None if format_pr is None or format_pr.get("defaultRowHeight") is None \
                else float(format_pr.get("defaultRowHeight"))
            widths = {}
            for col in root.iter(M + "col"):
                for index in range(int(col.get("min")) - 1, int(col.get("max"))):
                    widths[index] = int(float(col.get("width")) * 256) // 256
            rows = []
            columns = 0
            for row in root.iter(M + "row"):
                cells = []
                for c in row.findall(M + "c"):
                    ref = c.get("r")
                    kind = c.get("t", "n")
                    v = c.find(M + "v")
                    if c.find(M + "f") is not None:
                        cell_type, value = "FORMULA", c.find(M + "f").text or ""
                    elif kind == "s":
                        cell_type, value = "STRING", shared[int(v.text)]
                    elif kind == "inlineStr":
                        is_ = c.find(M + "is")
                        cell_type = "STRING"
                        value = "" if is_ is None else "".join(
                            t.text or "" for t in is_.findall(M + "t") + is_.findall(f"{M}r/{M}t"))
                    elif kind == "str":
                        cell_type, value = "STRING", "" if v is None else v.text or ""
                    elif v is None:
                        cell_type, value = "BLANK", ""
                    elif kind == "b":
                        cell_type, value = "BOOLEAN", v.text == "1"
                    elif kind == "e":
                        cell_type, value = "ERROR", v.text
                    else:
                        cell_type, value = "NUMERIC", float(v.text)
                    columns = max(columns, column_index(ref) + 1)
                    cell = {"ref": ref, "type": cell_type, "value": value}
                    cell_style = style(int(c.get("s", "0")))
                    # POI 逐格结果只在日期格式的数值单元格上带 date
                    if cell_type == "NUMERIC" and is_date_format(cell_style["format"]):
                        cell["date"] = True
                    cells.append({**cell, **cell_style})
                height = float(row.get("ht")) if row.get("ht") is not None else default_height
                rows.append({"row": int(row.get("r")), "height": height, "cells": cells})
            sheets.append({
                "name": sheet.get("name"),
                "hidden": sheet.get("state", "visible") != "visible",
                "dataValidations": len(root.findall(f".//{M}dataValidation")),
                "mergedRegions": len(root.findall(f".//{M}mergeCell")),
                "columnWidths": [widths.get(index) for index in range(columns)],
                "rows": rows,
            })
    return {"sheets": sheets}


def compare(got, want):
    """逐字段比较；只把 PALETTE_EQUIVALENT 的填充色视为相同，另行列出。"""
    differences, equivalents = [], []

    def walk(path, a, b):
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(set(a) | set(b)):
                walk(f"{path}.{key}", a.get(key, "<缺>"), b.get(key, "<缺>"))
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                differences.append(f"{path} 长度 PHP {len(a)} Java {len(b)}")
            for index, (x, y) in enumerate(zip(a, b)):
                walk(f"{path}[{index}]", x, y)
        elif type(a) is not type(b) or a != b:
            if path.endswith(".fill") and isinstance(a, str) and isinstance(b, str):
                pattern_a, _, color_a = a.partition("/")
                pattern_b, _, color_b = b.partition("/")
                if pattern_a == pattern_b and PALETTE_EQUIVALENT.get(color_b) == color_a:
                    equivalents.append(f"{path} PHP {a} Java {b}")
                    return
            differences.append(f"{path} PHP {a!r} Java {b!r}")

    walk("", got, want)
    return differences, equivalents


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "dump":
        name = posixpath.basename(sys.argv[2])
        print(json.dumps({name: dump(sys.argv[2])}, ensure_ascii=False, indent=2))
        return 0
    if len(sys.argv) == 5 and sys.argv[1] == "compare":
        got = json.load(open(sys.argv[2], encoding="utf-8"))
        got = next(iter(got.values()))
        want = json.load(open(sys.argv[3], encoding="utf-8"))[sys.argv[4]]
        differences, equivalents = compare(got, want)
        for line in equivalents:
            print(f"  同色（调色板 22 与 FFC0C0C0）：{line}")
        for line in differences:
            print(f"  差异：{line}")
        return 1 if differences else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
