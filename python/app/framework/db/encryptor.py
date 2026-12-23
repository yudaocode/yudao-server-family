"""数据库字段加密（Java EncryptTypeHandler：hutool 5.8.48 `SecureUtil.aes(密钥字节)`，即 AES/ECB/PKCS5Padding），
规则同 Go 参照 `framework/db.Encryptor`。写入为标准 Base64；读取按 hutool `SecureUtil.decode` 先认十六进制、
否则按 hutool 的宽松 Base64 解码。"""

from __future__ import annotations

import base64
import re

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# Java application.yaml 的 mybatis-plus.encryptor.password
DEFAULT_ENCRYPTOR_PASSWORD = "XDV71a+xqStEA3WH"

_BLOCK = 16
_HEX = re.compile(r"[a-fA-F0-9]+")


class DecryptError(ValueError):
    """密文不合法（Java 抛 CryptoException 等，按系统异常处理）。"""


def _decode_table() -> list[int]:
    """hutool Base64Decoder.DECODE_TABLE：同时认标准与 URL 安全字母表，`=` 为 -2，其它为 -1；只覆盖到 'z'（0x7a）。"""
    table = [-1] * 0x7B
    for index, ch in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"):
        table[ord(ch)] = index
    table[ord("+")] = table[ord("-")] = 62
    table[ord("/")] = table[ord("_")] = 63
    table[ord("=")] = -2
    return table


_DECODE_TABLE = _decode_table()
_PADDING = -2


def hutool_base64_decode(data: bytes) -> bytes:
    """hutool 5.8.48 Base64Decoder#decode：跳过表外与 `=` 等无效字节（Java 的负字节即 0x80 以上），每 4 个有效字符
    一组，不足时按填充处理；0x7b 到 0x7f 的字节超出解码表，Java 抛 ArrayIndexOutOfBoundsException。"""
    pos = 0

    def next_value() -> int:
        nonlocal pos
        while pos < len(data):
            byte = data[pos]
            pos += 1
            if byte < 0x80:
                if byte >= len(_DECODE_TABLE):
                    raise DecryptError(f"Base64 解码表不含字节 0x{byte:02x}")
                if (decoded := _DECODE_TABLE[byte]) > -1:
                    return decoded
        return _PADDING

    out = bytearray()
    while pos < len(data):
        s0, s1, s2, s3 = next_value(), next_value(), next_value(), next_value()
        if s1 != _PADDING:
            out.append((s0 << 2 | s1 >> 4) & 0xFF)
        if s2 != _PADDING:
            out.append(((s1 & 0xF) << 4 | s2 >> 2) & 0xFF)
        if s3 != _PADDING:
            out.append(((s2 & 3) << 6 | s3) & 0xFF)
    return bytes(out)


class Encryptor:
    """密钥是口令的 UTF-8 字节，长度只能是 16、24、32 字节。Java 在第一次读写加密字段时才构造、长度不对时那次读写
    报错；这里在启动时检查（同 Go）。"""

    def __init__(self, password: str) -> None:
        key = password.encode("utf-8")
        if not key:
            raise ValueError("字段加密的密钥不能为空")
        if len(key) not in (16, 24, 32):
            raise ValueError("字段加密的密钥只能是 16、24、32 字节")
        self._algorithm = algorithms.AES(key)

    def encrypt_base64(self, plain: str) -> str:
        """AES#encryptBase64：PKCS5 填充后逐块加密，标准 Base64（带 `=`）。"""
        data = plain.encode("utf-8")
        padding = _BLOCK - len(data) % _BLOCK
        # ECB 与 Java hutool AES 的默认模式一致（已存的密文要能互认），不是新设计的加密方案
        encryptor = Cipher(self._algorithm, modes.ECB()).encryptor()
        encrypted = encryptor.update(data + bytes([padding]) * padding) + encryptor.finalize()
        return base64.b64encode(encrypted).decode("ascii")

    def decrypt_str(self, value: str) -> str:
        """AES#decryptStr：全是十六进制字符时按十六进制（奇数位前补 0），否则按 hutool Base64Decoder；解密结果按 UTF-8
        解释（非法字节与 Java 一样替换为 U+FFFD）。密文不合法、填充错误时抛 DecryptError；空密文同样不合法（Java
        应用带 BouncyCastle，实跑抛 DataLengthException）。"""
        if _HEX.fullmatch(value):
            data = bytes.fromhex(value if len(value) % 2 == 0 else "0" + value)
        else:
            data = hutool_base64_decode(value.encode("utf-8"))
        if not data or len(data) % _BLOCK:
            raise DecryptError("密文为空，或长度不是 AES 块大小的整数倍")
        decryptor = Cipher(self._algorithm, modes.ECB()).decryptor()
        plain = decryptor.update(data) + decryptor.finalize()
        padding = plain[-1]
        if padding == 0 or padding > _BLOCK or plain[-padding:] != bytes([padding]) * padding:
            raise DecryptError("密文的 PKCS5 填充不正确")
        return plain[:-padding].decode("utf-8", errors="replace")
