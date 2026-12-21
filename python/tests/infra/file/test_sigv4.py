"""S3 的 AWS Signature V4：对照 AWS 文档公布的示例与签名。

示例取自 AWS S3 文档「Signature Calculations for the Authorization Header: Transferring Payload in a Single Chunk」
与「Authenticating Requests: Using Query Parameters」，凭证为文档里的 AKIAIOSFODNN7EXAMPLE，区域 us-east-1，时间
2013-05-24T00:00:00Z。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from app.infra.file.client import sigv4
from app.infra.file.client.sigv4 import Credentials

CREDENTIALS = Credentials("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
NOW = datetime(2013, 5, 24, 0, 0, 0, tzinfo=UTC)
HOST = "examplebucket.s3.amazonaws.com"


def test_get_object_with_range() -> None:
    headers = {
        "host": HOST,
        "range": "bytes=0-9",
        "x-amz-content-sha256": sigv4.EMPTY_PAYLOAD_HASH,
        "x-amz-date": "20130524T000000Z",
    }
    value = sigv4.authorization(
        "GET", "/test.txt", [], headers, sigv4.EMPTY_PAYLOAD_HASH, CREDENTIALS, "us-east-1", NOW
    )
    assert value == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def test_put_object_with_special_key_and_storage_class() -> None:
    payload = hashlib.sha256(b"Welcome to Amazon S3.").hexdigest()
    assert payload == "44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072"
    headers = {
        "date": "Fri, 24 May 2013 00:00:00 GMT",
        "host": HOST,
        "x-amz-date": "20130524T000000Z",
        "x-amz-storage-class": "REDUCED_REDUNDANCY",
        "x-amz-content-sha256": payload,
    }
    # 键 test$file.text：`$` 编码为 %24
    uri = "/" + sigv4.uri_encode("test$file.text")
    assert uri == "/test%24file.text"
    value = sigv4.authorization("PUT", uri, [], headers, payload, CREDENTIALS, "us-east-1", NOW)
    assert value.endswith("Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd")
    assert "SignedHeaders=date;host;x-amz-content-sha256;x-amz-date;x-amz-storage-class," in value


def test_get_bucket_lifecycle() -> None:
    headers = {"host": HOST, "x-amz-content-sha256": sigv4.EMPTY_PAYLOAD_HASH, "x-amz-date": "20130524T000000Z"}
    value = sigv4.authorization(
        "GET", "/", [("lifecycle", "")], headers, sigv4.EMPTY_PAYLOAD_HASH, CREDENTIALS, "us-east-1", NOW
    )
    assert value.endswith("Signature=fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543")


def test_list_objects_query_is_sorted() -> None:
    headers = {"host": HOST, "x-amz-content-sha256": sigv4.EMPTY_PAYLOAD_HASH, "x-amz-date": "20130524T000000Z"}
    # 传入顺序与规范顺序不同
    value = sigv4.authorization(
        "GET",
        "/",
        [("prefix", "J"), ("max-keys", "2")],
        headers,
        sigv4.EMPTY_PAYLOAD_HASH,
        CREDENTIALS,
        "us-east-1",
        NOW,
    )
    assert value.endswith("Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")


def test_presigned_get_url() -> None:
    query = sigv4.presigned_query("GET", "/test.txt", HOST, [], CREDENTIALS, "us-east-1", 86400, NOW)
    assert query == (
        "X-Amz-Algorithm=AWS4-HMAC-SHA256"
        "&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20130524%2Fus-east-1%2Fs3%2Faws4_request"
        "&X-Amz-Date=20130524T000000Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host"
        "&X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
    )


def test_uri_encode() -> None:
    assert sigv4.uri_encode("a b+c/d~e-f_g.h") == "a%20b%2Bc%2Fd~e-f_g.h"
    assert sigv4.uri_encode("a b+c/d", keep_slash=True) == "a%20b%2Bc/d"
    assert sigv4.uri_encode("中文") == "%E4%B8%AD%E6%96%87"
    # 落单的代理项同 Java String#getBytes 写成 `?`
    assert sigv4.uri_encode("a\ud800") == "a%3F"


def test_canonical_query_sorts_by_encoded_key_then_value() -> None:
    assert sigv4.canonical_query([("b", "2"), ("a", "z y"), ("a", "1"), ("A", "x")]) == "A=x&a=1&a=z%20y&b=2"


def test_header_values_are_trimmed_and_collapsed() -> None:
    canonical, signed = sigv4._canonical_headers({"X-Test": "  a   b  ", "Host": "h"})
    assert canonical == "host:h\nx-test:a b\n"
    assert signed == "host;x-test"
