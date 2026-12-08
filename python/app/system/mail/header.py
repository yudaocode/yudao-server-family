"""邮件头的编码与折行（同 Go 参照 `system/mail/header.go`）。

目标是与固定 Java 基线（Hutool 6.0.0-M22 + Angus Mail 2.0.5，经 Spring Boot 3.5.16 引入）发出的邮件头有相同的折行
位置：宽度 76、在连续空白的起点折行、地址整个换行并以制表符续行。按 Go 参照实跑 SMTP 对话观察到的规则独立实现，没有
移植 Jakarta Mail 源码。编码字一律用 UTF-8 的 B 编码（Java 在 ASCII 占多数时选 Q 编码，编码字的切分也不同），解码结果
相同。宽度按字符计：编码之后的邮件头只有 ASCII，只有不需要编码的非 ASCII 发件地址与 Go 按字节计的宽度不同。
"""

from __future__ import annotations

import base64

# 折行的目标宽度（Java 实跑同为 76）
HEADER_LINE_LIMIT = 76
_WORD_OVERHEAD = len("=?UTF-8?B?") + len("?=")
_SPECIALS = frozenset('()<>@,;:\\".[]')


def needs_encoding(text: str) -> bool:
    """含控制字符（制表符除外）或非 ASCII 字符时要编码；CR、LF 也编码，避免邮件头注入。"""
    return any((ch < " " and ch != "\t") or ch >= "\x7f" for ch in text)


def utf8_bytes(text: str) -> bytes:
    """String#getBytes(UTF_8)：孤立代理项写成 `?`。"""
    return text.encode("utf-8", "replace")


def encode_words(used: int, text: str) -> str:
    """把文本编码成一组不超过 75 个字符的 UTF-8 B 编码字，用空格连接；首个编码字按 used 留出本行已用的宽度。多字节
    字符不拆开。"""
    data = utf8_bytes(text)
    avail = HEADER_LINE_LIMIT - used
    words: list[str] = []
    while data:
        # 编码后的长度是 overhead + 4*ceil(n/3)，取能放下的最大字节数，再退到字符边界
        n = min(max((avail - _WORD_OVERHEAD) // 4 * 3, 1), len(data))
        while 0 < n < len(data) and not _is_char_start(data[n]):
            n -= 1
        if n == 0:  # 单个字符超过可用宽度：整个字符单独成字
            n = 1
            while n < len(data) and not _is_char_start(data[n]):
                n += 1
        words.append("=?UTF-8?B?" + base64.b64encode(data[:n]).decode("ascii") + "?=")
        data = data[n:]
        avail = HEADER_LINE_LIMIT - 1  # 之后的编码字折到以空格开头的新行
    return " ".join(words)


def _is_char_start(byte: int) -> bool:
    return byte & 0xC0 != 0x80


def fold_text(used: int, text: str) -> str:
    """去掉末尾的空白；本行放不下（已用 used 个字符，宽度 76）时在空白处折行：CRLF 之后保留原来的那个空白字符，新行
    已用 1 个字符。没有可折的空白时余下部分整段保留。"""
    text = text.rstrip(" \t\r\n")
    out: list[str] = []
    after_space = False
    while used + len(text) > HEADER_LINE_LIMIT:
        cut = _fold_point(text, HEADER_LINE_LIMIT - used, after_space)
        if cut < 0:
            break
        out.append(text[:cut] + "\r\n" + text[cut])
        text, used, after_space = text[cut + 1 :], 1, True
    out.append(text)
    return "".join(out)


def _fold_point(text: str, width: int, after_space: bool) -> int:
    """折行位置是一段连续空白（空格、制表符）的第一个字符：取位置不超过 width 的最后一个，都超过时取第一个，没有
    空白时为 -1。after_space 表示 text 之前紧挨着空白（那时开头的空白不算新的一段）。"""
    cut = -1
    for index, ch in enumerate(text):
        space = ch in " \t"
        if space and not after_space:
            if index > width and cut >= 0:
                break
            cut = index
            if index > width:
                break
        after_space = space
    return cut


def subject_header(subject: str) -> str:
    """主题：需要时编码，再按 `Subject: ` 之后的宽度折行。"""
    used = len("Subject: ")
    return fold_text(used, encode_words(used, subject) if needs_encoding(subject) else subject)


def address_text(name: str, address: str) -> str:
    """一个地址：没有名称时只有地址（与 Java 相同，不加尖括号）；名称需要编码时用编码字，含 RFC 5322 特殊字符的
    ASCII 名称加引号。"""
    if not name:
        return address
    if needs_encoding(name):
        phrase = encode_words(0, name)
    elif any(ch in _SPECIALS for ch in name):
        phrase = '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
    else:
        phrase = name
    return f"{phrase} <{address}>"


def address_list(used: int, addresses: list[str]) -> str:
    """地址列表：用 `, ` 连接；某个地址（自身先折行）的第一行放不下时，去掉前面逗号后的空格，整个地址换到以制表符
    开头的新行（制表符按 8 个字符计宽）。"""
    out = ""
    for index, address in enumerate(addresses):
        if index > 0:
            out += ", "
            used += 2
        text = fold_text(0, address)
        first_line, separator, _ = text.partition("\r\n")
        if used + len(first_line) > HEADER_LINE_LIMIT:
            out = out.removesuffix(" ") + "\r\n\t"
            used = 8
        out += text
        used = len(text) - text.rfind("\r\n") - 2 if separator else used + len(text)
    return out
