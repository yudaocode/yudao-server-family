"""CSV 解析，规则同 commons-csv 1.14.1 的 CSVFormat.DEFAULT（Fesod 读取 CSV 的默认格式）。标准库 csv 对引号与换行的规则
不同，不能代替。"""

from __future__ import annotations

import re
from collections.abc import Iterator

from app.framework.common.util.text import is_whitespace

_BOM = b"\xef\xbb\xbf"
# 代理码（ED A0..BF 开头）：Java 整个序列替换为一个 U+FFFD，Python 逐字节替换；其余非法序列两边相同
_SURROGATE = re.compile(rb"\xed[\xa0-\xbf][\x80-\xbf]?")
_LINE_BREAKS = re.compile(r"[\r\n]*")
_PLAIN = re.compile(r"[^,\r\n]*")
_LINE = re.compile(r"[^\r\n]*")
# 占有量词不回溯：双引号没有配对时直接不匹配
_QUOTED = re.compile(r'"([^"]*+(?:""[^"]*+)*+)"')


class CsvFormatError(ValueError):
    """CSV 的双引号之后有多余字符（Java 抛异常，按系统异常响应）。"""


def read_records(content: bytes) -> Iterator[list[str]]:
    """按 UTF-8 解码（Java 用 JVM 的默认字符集），去掉开头的一个 BOM，然后逐条读出记录：

    - 逗号分隔，CR、LF、CRLF 都是换行，空行不算记录；
    - 字段以双引号开头时到配对的双引号结束，`""` 表示一个双引号，其间可以有逗号和换行，之后只能是空白；
    - 双引号没有配对时丢弃这条记录、正常结束（Fesod CsvExcelReadExecutor）。
    """
    text = _SURROGATE.sub(b"\xef\xbf\xbd", content.removeprefix(_BOM)).decode("utf-8", "replace")
    position = 0
    while True:
        position = _end(_LINE_BREAKS, text, position)
        if position == len(text):
            return
        end = _end(_LINE, text, position)
        line = text[position:end]
        if '"' not in line:
            # 没有双引号的行直接拆分，16 MiB 的文件逐字段匹配太慢
            yield line.split(",")
            position = end
            continue
        record: list[str] = []
        while True:
            if text.startswith('"', position):
                quoted = _QUOTED.match(text, position)
                if quoted is None:
                    return
                record.append(quoted[1].replace('""', '"'))
                position = _skip_blanks(text, quoted.end())
                if position < len(text) and text[position] not in ",\r\n":
                    raise CsvFormatError("CSV 的双引号之后有多余字符")
            else:
                end = _end(_PLAIN, text, position)
                record.append(text[position:end])
                position = end
            if not text.startswith(",", position):
                break
            position += 1
        yield record


def _end(pattern: re.Pattern[str], text: str, position: int) -> int:
    match = pattern.match(text, position)
    return position if match is None else match.end()


def _skip_blanks(text: str, position: int) -> int:
    while position < len(text) and text[position] not in "\r\n" and is_whitespace(text[position]):
        position += 1
    return position
