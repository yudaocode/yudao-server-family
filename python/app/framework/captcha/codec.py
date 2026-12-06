"""AJ-Captcha 的编解码：AESUtil（AES/ECB/PKCS5Padding + 标准 Base64）、PointVO 的手写解析与 Java 数值转换。"""

from __future__ import annotations

import base64
import binascii
import math
import re
import secrets
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

KEY_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_BLOCK = 16
_INT_MIN, _INT_MAX = -(2**31), 2**31 - 1


class CaptchaCodecError(ValueError):
    """AES 失败；message 与 Java 异常信息一致，作为 repCode 0001 的 repMsg 返回。"""


def random_int(n: int) -> int:
    """[0, n) 的随机整数；n <= 0 时返回 0。"""
    return secrets.randbelow(n) if n > 0 else 0


def random_range(low: int, high: int) -> int:
    """[low, high) 的随机整数；high <= low 时返回 low。"""
    return low if high <= low else low + random_int(high - low)


def generate_key() -> str:
    """AESUtil.getKey()：16 个字母数字字符。"""
    return "".join(KEY_CHARS[random_int(len(KEY_CHARS))] for _ in range(16))


def _cipher(key: str) -> Cipher[modes.ECB]:
    raw = key.encode("utf-8")
    if len(raw) not in (16, 24, 32):
        raise CaptchaCodecError(f"Invalid AES key length: {len(raw)} bytes")
    return Cipher(algorithms.AES(raw), modes.ECB())


def encrypt(plain: str, key: str) -> str:
    """AES/ECB/PKCS5Padding 后标准 Base64；key 为空白时原样返回。"""
    if not key.strip():
        return plain
    data = plain.encode("utf-8")
    pad = _BLOCK - len(data) % _BLOCK
    data += bytes([pad]) * pad
    encryptor = _cipher(key).encryptor()
    return base64.b64encode(encryptor.update(data) + encryptor.finalize()).decode("ascii")


def decrypt(encrypted: str, key: str) -> str | None:
    """解密；key 为空白时原样返回，密文为空时返回 None（Java 返回 null）。"""
    if not key.strip():
        return encrypted
    if not encrypted:
        return None
    cipher = _cipher(key)
    try:
        data = base64.b64decode(encrypted, validate=True)
    except (binascii.Error, ValueError) as error:
        raise CaptchaCodecError("Illegal base64 character") from error
    if not data or len(data) % _BLOCK:
        raise CaptchaCodecError("Input length must be multiple of 16 when decrypting with padded cipher")
    decryptor = cipher.decryptor()
    plain = decryptor.update(data) + decryptor.finalize()
    pad = plain[-1]
    if pad == 0 or pad > _BLOCK or plain[-pad:] != bytes([pad]) * pad:
        raise CaptchaCodecError(
            "Given final block not properly padded. Such issues can arise if a bad key is used during decryption."
        )
    return plain[:-pad].decode("utf-8", "replace")


@dataclass(frozen=True, slots=True)
class Point:
    """AJ PointVO。"""

    secret_key: str
    x: int
    y: int

    def to_json(self) -> str:
        """PointVO#toJsonString。"""
        return f'{{"secretKey":"{self.secret_key}","x":{self.x},"y":{self.y}}}'


# Double.valueOf 只认 ASCII 数字
_DOUBLE_RE = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")


def parse_double_as_int(value: str) -> int | None:
    """Double.valueOf(s).intValue()：去掉首尾空白，可带 d/D/f/F 后缀；向零截断，越界饱和，NaN 为 0。

    无法解析时返回 None（Java NumberFormatException）。
    """
    text = value.strip("".join(chr(code) for code in range(0x21)))
    if text and text[-1] in "dDfF":
        text = text[:-1]
    if text in ("NaN", "+NaN", "-NaN"):
        return 0
    if text in ("Infinity", "+Infinity"):
        return _INT_MAX
    if text == "-Infinity":
        return _INT_MIN
    if not _DOUBLE_RE.fullmatch(text):
        return None
    number = float(text)
    if math.isnan(number):
        return 0
    if number >= _INT_MAX:
        return _INT_MAX
    if number <= _INT_MIN:
        return _INT_MIN
    return int(number)


def split_drop_trailing(text: str, separator: str) -> list[str]:
    """String#split（字面分隔符）：去掉末尾的空串。"""
    parts = text.split(separator)
    while len(parts) > 1 and parts[-1] == "":
        parts.pop()
    if len(parts) == 1 and parts[0] == "" and text != "":
        return []
    return parts


def parse_point(text: str) -> Point | None:
    """PointVO#parse：手写的宽松解析，格式不对时返回 None（Java 捕获异常后返回 null）。"""
    text = text.replace(",{", "{", 1).replace("{", "", 1).replace("}", "", 1).replace('"', "")
    secret_key = ""
    x_text: str | None = None
    y_text: str | None = None
    for item in split_drop_trailing(text, ","):
        parts = split_drop_trailing(item, ":")
        if len(parts) < 2:
            return None
        key, value = parts[0], parts[1]
        if key == "x":
            x_text = value
        elif key == "y":
            y_text = value
        elif key == "secretKey":
            secret_key = value
    x = y = 0
    if x_text is not None:
        parsed = parse_double_as_int(x_text)
        if parsed is None:
            return None
        x = parsed
    if y_text is not None:
        parsed = parse_double_as_int(y_text)
        if parsed is None:
            return None
        y = parsed
    return Point(secret_key, x, y)


def parse_points(text: str) -> list[Point | None]:
    """JsonUtil#parseArray：去掉第一个 [ 与 ]，按 } 拆分逐个解析；解析失败的元素为 None。"""
    text = text.replace("[", "", 1).replace("]", "", 1)
    return [parse_point(item) for item in split_drop_trailing(text, "}")]
