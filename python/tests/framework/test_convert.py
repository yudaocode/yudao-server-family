"""文本转整数与 Java 的逐条对照。`fixtures/java_integer_samples.tsv` 是固定 Java 9be291b8 的依赖在 JDK 17.0.17 上的
实跑（非 ASCII 与控制字符写成 `\\uXXXX`，抛异常写成 ERR）：

- int：`Convert.convert(Integer.class, 文本)`（字典值转 Integer 字段的最后一步）；
- port：文件配置的 JSON 值转成 FtpFileClientConfig 的 port；
- long、bool：ExcelUtils.read 读 UserImportExcelVO，部门编号为文本、布尔单元格；
- repeat-int、repeat-long：5000 个 7。
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.framework.common.util.convert import NumberFormatError, big_decimal_int, hutool_int
from app.framework.excel import Sheet, boolean, read, text
from app.infra.enums import FILE_STORAGE_FTP
from app.infra.file.client import class_of_storage, convert_config

_SAMPLES = [
    line.split("\t")
    for line in (Path(__file__).parent / "fixtures/java_integer_samples.tsv").read_text(encoding="utf-8").splitlines()
]
_JSON = json.JSONDecoder(parse_float=Decimal)
_BIG = "7" * 5000


def _port(value: str) -> int | None:
    config_class = class_of_storage(FILE_STORAGE_FTP)
    assert config_class is not None
    port = convert_config(config_class, {"port": _JSON.decode(value)}).values["port"]
    assert port is None or isinstance(port, int)
    return port


def _dept_id(value: str | bool) -> int | None:
    sheet = Sheet("用户列表", "登录名称", "部门编号")
    sheet.add(text("u"), boolean(value) if isinstance(value, bool) else text(value))
    [row] = read(sheet.xlsx())
    return row.long("部门编号")


def _convert(kind: str, value: str) -> int | None:
    if kind == "port":
        return _port(value)
    if kind == "bool":
        return _dept_id(value == "true")
    if kind == "repeat-int":
        return hutool_int(_BIG)
    if kind == "repeat-long":
        return _dept_id(_BIG)
    plain = json.loads(f'"{value}"')
    return hutool_int(plain) if kind == "int" else _dept_id(plain)


def test_java_samples() -> None:
    assert len(_SAMPLES) == 331
    mismatches = []
    for kind, value, want in _SAMPLES:
        try:
            result = _convert(kind, value)
            got = "null" if result is None else str(result)
        except ValueError:
            got = "ERR"
        if got != want:
            mismatches.append((kind, value, got, want))
    assert mismatches == []


def test_errors_hide_input() -> None:
    for convert in (hutool_int, lambda value: big_decimal_int(value, 64)):
        with pytest.raises(NumberFormatError) as raised:
            convert("secret-1x")
        assert str(raised.value) == "NumberFormatException"
