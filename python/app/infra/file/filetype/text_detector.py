"""对应 Tika 的 `TextDetector` 与 `TextStatistics`：统计各字节出现次数，判断像不像 ASCII 或 UTF-8 文本。

Java 逐字节累加计数；这里先用 `bytes.translate` 把每个字节归到几个区间类别，再用 `bytes.count` 统计，
结果相同、速度快得多。
"""

from __future__ import annotations

# 允许出现在文本里的控制字符：制表、换行、回车、换页、ESC
_SAFE_CONTROLS = frozenset({0x09, 0x0A, 0x0D, 0x0C, 0x1B})


def _build_table() -> bytes:
    table = bytearray(256)
    for b in range(256):
        if b < 0x20:
            table[b] = ord("s") if b in _SAFE_CONTROLS else ord("c")
        elif b < 0x80:
            table[b] = ord("p")
        elif b < 0xC0:
            table[b] = ord("k")
        elif b < 0xE0:
            table[b] = ord("2")
        elif b < 0xF0:
            table[b] = ord("3")
        elif b < 0xF8:
            table[b] = ord("4")
        else:
            table[b] = ord("x")
    return bytes(table)


_TABLE = _build_table()


def detect_text(data: bytes, bytes_to_test: int) -> bool:
    """对应 TextDetector.detect：没有任何 magic 命中时的兜底，只看开头 bytes_to_test 个字节，
    像文本返回 True（text/plain），否则 False（application/octet-stream）。"""
    sample = data[:bytes_to_test].translate(_TABLE)
    total = len(sample)
    unsafe_control = sample.count(b"c")
    safe = sample.count(b"s")
    printable = sample.count(b"p")
    return _is_mostly_ascii(total, unsafe_control, safe, printable) or _looks_like_utf8(
        unsafe_control,
        printable,
        sample.count(b"k"),
        sample.count(b"2"),
        sample.count(b"3"),
        sample.count(b"4"),
        sample.count(b"x"),
    )


def _is_mostly_ascii(total: int, unsafe_control: int, safe: int, printable: int) -> bool:
    """对应 isMostlyAscii：不安全的控制字符少于 2%，可打印 ASCII 加安全控制字符超过 90%。"""
    return total > 0 and unsafe_control * 100 < total * 2 and (printable + safe) * 100 > total * 90


def _looks_like_utf8(
    unsafe_control: int, printable: int, continuation: int, lead2: int, lead3: int, lead4: int, invalid: int
) -> bool:
    """对应 looksLikeUTF8：UTF-8 起始字节与续字节数量大致对应，且没有 0xF8 以上的字节。"""
    utf8 = printable + lead2 + lead3 + lead4
    expected = lead2 + 2 * lead3 + 3 * lead4
    return utf8 > 0 and expected - 3 <= continuation <= expected and invalid == 0 and unsafe_control * 100 < utf8 * 2
