"""framework.db.encryptor：期望值来自 hutool 5.8.48（JDK 17.0.17）以默认密钥实跑（同 Go 参照
go/internal/framework/db/encrypt_test.go，来源 output/go/datasource-probe）。"""

from __future__ import annotations

import pytest

from app.framework.db.encryptor import DEFAULT_ENCRYPTOR_PASSWORD, DecryptError, Encryptor

ENCRYPTED = {
    "": "AOY0PxDQpIocg5/NKCUmKA==",
    "secret": "6SAQOExK582dHFVSfjvmMg==",
    "密码 p@ss": "vJR7JSXbnYzu31rJDjYZpA==",
    "0123456789abcdef": "hBn+JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=",
    "x" * 40: "SM7Oc/Aogw1gYhUCYNoDPkjOznPwKIMNYGIVAmDaAz4MzuubJVil4CoHaFqsR1Q4",
}


@pytest.fixture
def encryptor() -> Encryptor:
    return Encryptor(DEFAULT_ENCRYPTOR_PASSWORD)


@pytest.mark.parametrize(("plain", "cipher"), ENCRYPTED.items())
def test_matches_hutool(encryptor: Encryptor, plain: str, cipher: str) -> None:
    assert encryptor.encrypt_base64(plain) == cipher
    assert encryptor.decrypt_str(cipher) == plain


@pytest.mark.parametrize(
    ("value", "plain"),
    [
        ("6SAQOExK582dHFVSfjvmMg", "secret"),
        (" 6SAQOExK582dHFVSfjvmMg==\n", "secret"),
        ("e92010384c4ae7cd9d1c55527e3be632", "secret"),
        ("E92010384C4AE7CD9D1C55527E3BE632", "secret"),
        # URL 安全字母表同样可解（hutool 解码表兼容两种字母表）
        ("hBn-JwlGHvIIL9yceb3KRADmND8Q0KSKHIOfzSglJig=", "0123456789abcdef"),
    ],
)
def test_lenient_decode(encryptor: Encryptor, value: str, plain: str) -> None:
    assert encryptor.decrypt_str(value) == plain


@pytest.mark.parametrize(
    "value",
    [
        # 只用 hutool 时空密文解出空串；Java 应用带 BouncyCastle，用应用的依赖实跑时抛异常
        "",
        "=",
        "6SAQOExK582dHFVSfjvmMg=={",
        "zz6SAQOExK582dHFVSfjvmMg==",
        "92010384c4ae7cd9d1c55527e3be632",
        "abc",
        "AAAA",
        "6SAQOExK582dHFVSfjvm",
    ],
)
def test_invalid_cipher(encryptor: Encryptor, value: str) -> None:
    with pytest.raises(DecryptError):
        encryptor.decrypt_str(value)


def test_key_length() -> None:
    for password in ("", "short", "x" * 17):
        with pytest.raises(ValueError):
            Encryptor(password)
    Encryptor("x" * 24)
    Encryptor("x" * 32)
