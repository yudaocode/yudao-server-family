"""AWS Signature Version 4（S3），对应 Java 里 AWS SDK v2 的 S3Client、S3Presigner 做的签名。

只实现 S3 用到的两种：请求头签名（Authorization）与查询串预签名（X-Amz-Signature）。S3 的规范 URI 只编码一次、保留 `/`，
调用方传入已按 uri_encode 编码好的路径；用例取自 AWS 文档「Signature Calculations for the Authorization Header」与
「Authenticating Requests: Using Query Parameters」里公布的示例与签名。
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

ALGORITHM = "AWS4-HMAC-SHA256"
# 没有请求体时的 x-amz-content-sha256：空串的 SHA-256
EMPTY_PAYLOAD_HASH = hashlib.sha256(b"").hexdigest()
# 预签名 URL 不签请求体
UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"

_UNRESERVED = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~")
_UPPER_HEX = "0123456789ABCDEF"
_SPACES = re.compile(r" +")


@dataclass(frozen=True, slots=True)
class Credentials:
    access_key: str
    secret_key: str


def uri_encode(text: str, *, keep_slash: bool = False) -> str:
    """AWS 的 UriEncode：UTF-8 字节里只有 `A-Za-z0-9-_.~` 原样保留（keep_slash 时 `/` 也保留），其余写成大写的 %XX
    （空格是 %20，`+` 是 %2B）。落单的代理项按 Java String#getBytes 写成 `?`。"""
    out: list[str] = []
    for byte in text.encode("utf-8", "replace"):
        if byte in _UNRESERVED or (keep_slash and byte == 0x2F):
            out.append(chr(byte))
        else:
            out.append("%" + _UPPER_HEX[byte >> 4] + _UPPER_HEX[byte & 0xF])
    return "".join(out)


def canonical_query(params: Sequence[tuple[str, str]]) -> str:
    """规范查询串：键与值各自 UriEncode，再按编码后的键、值排序，用 `&` 连接。"""
    encoded = sorted((uri_encode(key), uri_encode(value)) for key, value in params)
    return "&".join(f"{key}={value}" for key, value in encoded)


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret_key: str, date: str, region: str, service: str) -> bytes:
    key = _hmac(("AWS4" + secret_key).encode("utf-8"), date)
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    return key


def amz_date(now: datetime) -> str:
    """`yyyyMMdd'T'HHmmss'Z'`，按 UTC。"""
    return now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _canonical_headers(headers: Mapping[str, str]) -> tuple[str, str]:
    """规范头部（名称小写、值去掉首尾空白并把连续空格并成一个，按名称排序）与已签名头部列表。"""
    items = sorted((name.lower(), _SPACES.sub(" ", value.strip())) for name, value in headers.items())
    return "".join(f"{name}:{value}\n" for name, value in items), ";".join(name for name, _ in items)


def _signature(
    credentials: Credentials,
    region: str,
    service: str,
    stamp: str,
    canonical_request: str,
) -> tuple[str, str]:
    """返回（凭证范围，签名）。"""
    date = stamp[:8]
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join([ALGORITHM, stamp, scope, hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()])
    key = signing_key(credentials.secret_key, date, region, service)
    return scope, hmac.new(key, to_sign.encode("utf-8"), hashlib.sha256).hexdigest()


def authorization(
    method: str,
    canonical_uri: str,
    query: Sequence[tuple[str, str]],
    headers: Mapping[str, str],
    payload_hash: str,
    credentials: Credentials,
    region: str,
    now: datetime,
    service: str = "s3",
) -> str:
    """请求头签名，返回 Authorization 头的值。headers 是参与签名的全部头部（至少含 host、x-amz-content-sha256、
    x-amz-date，值与实际发送的一致）；canonical_uri 已按 uri_encode 编码。"""
    canonical_headers, signed_headers = _canonical_headers(headers)
    canonical_request = "\n".join(
        [method, canonical_uri, canonical_query(query), canonical_headers, signed_headers, payload_hash]
    )
    scope, signature = _signature(credentials, region, service, amz_date(now), canonical_request)
    return (
        f"{ALGORITHM} Credential={credentials.access_key}/{scope}, SignedHeaders={signed_headers}, "
        f"Signature={signature}"
    )


def presigned_query(
    method: str,
    canonical_uri: str,
    host: str,
    query: Sequence[tuple[str, str]],
    credentials: Credentials,
    region: str,
    expires_seconds: int,
    now: datetime,
    service: str = "s3",
) -> str:
    """查询串预签名，返回完整的查询串（调用方的 query 在前、认证参数随后、`X-Amz-Signature` 最后）。只签 host 头，
    请求体不签（UNSIGNED-PAYLOAD）。query 里不能已含 X-Amz-* 认证参数。"""
    stamp = amz_date(now)
    scope = f"{stamp[:8]}/{region}/{service}/aws4_request"
    auth_params = [
        ("X-Amz-Algorithm", ALGORITHM),
        ("X-Amz-Credential", f"{credentials.access_key}/{scope}"),
        ("X-Amz-Date", stamp),
        ("X-Amz-Expires", str(expires_seconds)),
        ("X-Amz-SignedHeaders", "host"),
    ]
    params = [*query, *auth_params]
    canonical_headers, signed_headers = _canonical_headers({"host": host})
    canonical_request = "\n".join(
        [method, canonical_uri, canonical_query(params), canonical_headers, signed_headers, UNSIGNED_PAYLOAD]
    )
    _, signature = _signature(credentials, region, service, stamp, canonical_request)
    return canonical_query(params) + "&X-Amz-Signature=" + signature
