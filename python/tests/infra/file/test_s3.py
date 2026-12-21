"""S3 存储器：地址与区域的推导、预签名、经 httpx 的读写（用进程内的替身服务校验签名，真实 MinIO 见 HTTP E2E）。"""

from __future__ import annotations

import hashlib
import hmac
import io
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlsplit

import httpx
import pytest

from app.infra.enums import FILE_STORAGE_S3
from app.infra.file.client import ClientConfig, class_of_storage
from app.infra.file.client import s3 as s3_module
from app.infra.file.client.s3 import (
    S3Client,
    S3ConfigError,
    S3Error,
    build_domain,
    build_endpoint,
    build_presigner_endpoint,
    new_s3_client,
    remove_url_path_query_and_fragment,
    resolve_region,
)

ACCESS_KEY = "ak-test"
SECRET_KEY = "sk-test/secret"
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def make_client(**overrides: Any) -> S3Client:
    config_class = class_of_storage(FILE_STORAGE_S3)
    assert config_class is not None
    values: dict[str, Any] = {
        "endpoint": "http://127.0.0.1:9000",
        "domain": None,
        "bucket": "bkt",
        "accessKey": ACCESS_KEY,
        "accessSecret": SECRET_KEY,
        "enablePathStyleAccess": True,
        "enablePublicAccess": False,
        "region": None,
        **overrides,
    }
    return new_s3_client(7, ClientConfig(config_class, values))


@pytest.mark.parametrize(
    ("region", "endpoint", "expected"),
    [
        ("eu-west-1", "https://s3.us-west-2.amazonaws.com", "eu-west-1"),
        ("", "", "us-east-1"),
        ("", "https://s3.us-west-2.amazonaws.com", "us-west-2"),
        ("", "s3.ap-southeast-1.amazonaws.com", "ap-southeast-1"),
        ("", "https://s3.accelerate.amazonaws.com", "us-east-1"),
        ("", "https://s3-accelerate.amazonaws.com", "us-east-1"),
        ("", "oss-cn-beijing.aliyuncs.com", "cn-beijing"),
        ("", "https://oss-cn-hangzhou.aliyuncs.com", "cn-hangzhou"),
        ("", "https://oss-.aliyuncs.com", "us-east-1"),
        ("", "cos.ap-shanghai.myqcloud.com", "ap-shanghai"),
        ("", "https://s3-cn-east-1.qiniucs.com", "us-east-1"),
        ("", "http://127.0.0.1:9000", "us-east-1"),
        ("", "play.min.io", "us-east-1"),
        ("", "https://oss-cn-beijing.aliyuncs.com:8443/path", "cn-beijing"),
    ],
)
def test_resolve_region(region: str, endpoint: str, expected: str) -> None:
    assert resolve_region(region, endpoint) == expected


@pytest.mark.parametrize("endpoint", ["https://s3.amazonaws.com", "cos.myqcloud.com"])
def test_resolve_region_substring_out_of_bounds(endpoint: str) -> None:
    # Java `host.substring(begin, indexOf(...))` 起点大于终点，抛 StringIndexOutOfBoundsException，客户端建不出来
    with pytest.raises(S3ConfigError):
        resolve_region("", endpoint)


def test_address_building() -> None:
    assert build_domain("http://127.0.0.1:9000", "b") == "http://127.0.0.1:9000/b"
    assert build_domain("HTTPS://host", "b") == "HTTPS://host/b"
    assert build_domain("oss-cn-beijing.aliyuncs.com", "b") == "https://b.oss-cn-beijing.aliyuncs.com"
    assert build_endpoint("http://h:9000") == "http://h:9000"
    assert build_endpoint("oss-cn-beijing.aliyuncs.com") == "https://oss-cn-beijing.aliyuncs.com"
    # 路径风格去掉结尾的 /bucket；虚拟主机风格把 ://bucket. 换成 ://
    assert build_presigner_endpoint("http://h:9000", "http://h:9000/b", "b", True) == "http://h:9000"
    assert build_presigner_endpoint("http://h:9000", "http://custom/x", "b", True) == "http://custom/x"
    assert build_presigner_endpoint("http://localhost:9000", "http://b.localhost:9000", "b", False) == (
        "http://localhost:9000"
    )
    # 阿里云、七牛云的自定义域名不能作签名节点
    assert build_presigner_endpoint("oss-cn-beijing.aliyuncs.com", "https://cdn.example.com", "b", False) == (
        "https://oss-cn-beijing.aliyuncs.com"
    )
    assert build_presigner_endpoint("s3-cn-east-1.qiniucs.com", "https://cdn.example.com", "b", False) == (
        "https://s3-cn-east-1.qiniucs.com"
    )


def test_remove_url_path_query_and_fragment() -> None:
    assert remove_url_path_query_and_fragment("a/b.png?x=1#f") == "a/b.png"
    assert remove_url_path_query_and_fragment("a/b#f?x=1") == "a/b"
    assert remove_url_path_query_and_fragment("a/b") == "a/b"


@pytest.mark.parametrize("endpoint", ["ftp://host", "http://", "http://user@host", "http://host?x=1"])
def test_invalid_endpoint(endpoint: str) -> None:
    with pytest.raises(S3ConfigError):
        make_client(endpoint=endpoint)


def test_presign_put_path_style() -> None:
    client = make_client()
    url = client.presign_put("dir/20260102/中文 a+b.png", NOW)
    parts = urlsplit(url)
    assert url.startswith("http://127.0.0.1:9000/bkt/dir/20260102/%E4%B8%AD%E6%96%87%20a%2Bb.png?X-Amz-Algorithm=")
    query = parse_qs(parts.query)
    assert query["X-Amz-Expires"] == ["86400"]
    assert query["X-Amz-Date"] == ["20260102T030405Z"]
    assert query["X-Amz-Credential"] == [f"{ACCESS_KEY}/20260102/us-east-1/s3/aws4_request"]
    assert query["X-Amz-SignedHeaders"] == ["host"]
    assert list(parse_qs(parts.query))[-1] == "X-Amz-Signature"


def test_presign_virtual_host_style_and_ip_fallback() -> None:
    client = make_client(
        endpoint="http://localhost:9000", domain="http://bkt.localhost:9000", enablePathStyleAccess=False
    )
    assert client.presign_put("a/b.png", NOW).startswith("http://bkt.localhost:9000/a/b.png?X-Amz-")
    assert client.presign_domain == "http://bkt.localhost:9000"
    # endpoint 的主机是 IP 地址时，SDK 退回路径风格
    ip_client = make_client(domain="http://127.0.0.1:9000", enablePathStyleAccess=False)
    assert ip_client.presign_put("a/b.png", NOW).startswith("http://127.0.0.1:9000/bkt/a/b.png?X-Amz-")
    # 桶名不能作主机名的一部分时同样退回路径风格
    odd = make_client(
        endpoint="http://localhost:9000",
        domain="http://localhost:9000",
        bucket="My_Bucket",
        enablePathStyleAccess=False,
    )
    assert odd.presign_put("a.png", NOW).startswith("http://localhost:9000/My_Bucket/a.png?X-Amz-")


def test_endpoint_with_path_prefix_and_default_port() -> None:
    client = make_client(endpoint="http://host:80/minio/", domain="http://host/minio/bkt")
    assert client.presign_put("a.png", NOW).startswith("http://host/minio/bkt/a.png?X-Amz-")


def test_presign_get_public_and_private() -> None:
    public = make_client(enablePublicAccess=True)
    assert public.domain == "http://127.0.0.1:9000/bkt"
    assert public.presign_get("dir/中文 a+b.png") == "http://127.0.0.1:9000/bkt/dir/%E4%B8%AD%E6%96%87%20a+b.png"
    # null 也算公开（兼容老版本）
    assert make_client(enablePublicAccess=None).public is True

    private = make_client()
    url = private.presign_get("dir/a.png", now=NOW)
    assert url.startswith("http://127.0.0.1:9000/bkt/dir/a.png?X-Amz-Algorithm=")
    assert parse_qs(urlsplit(url).query)["X-Amz-Expires"] == ["86400"]
    assert parse_qs(urlsplit(private.presign_get("dir/a.png", 60, NOW)).query)["X-Amz-Expires"] == ["60"]
    # 可携带脚本的扩展名要求按附件下载，并参与签名
    svg = parse_qs(urlsplit(private.presign_get("dir/v.svg", now=NOW)).query)
    assert svg["response-content-disposition"] == ["attachment"]
    assert "response-content-disposition" not in parse_qs(urlsplit(url).query)


def test_presign_get_recognizes_issued_urls() -> None:
    private = make_client(domain="http://127.0.0.1:9000/bkt")
    signed = private.presign_get("dir/中文 a+b.png", now=NOW)
    # 已签发的预签名地址（presignDomain 开头）与 domain 开头的直链都还原成同一个对象名
    again = private.presign_get(signed, now=NOW)
    assert again == signed
    direct = private.presign_get("http://127.0.0.1:9000/bkt/dir/%E4%B8%AD%E6%96%87%20a+b.png", now=NOW)
    assert direct == signed
    # 裸 path 按未编码的对象名，不解码
    assert private.object_name("a%20b.png") == "a%20b.png"

    # 自定义域名与签名节点不同（阿里云）：两种地址都认
    aliyun = make_client(
        endpoint="oss-cn-beijing.aliyuncs.com", domain="https://cdn.example.com", enablePathStyleAccess=False
    )
    assert aliyun.region == "cn-beijing"
    assert aliyun.presign_domain == "https://bkt.oss-cn-beijing.aliyuncs.com"
    assert aliyun.object_name("https://cdn.example.com/a/b.png?x=1") == "a/b.png"
    assert aliyun.object_name("https://bkt.oss-cn-beijing.aliyuncs.com/a/b.png?X-Amz-Date=1") == "a/b.png"
    assert aliyun.presign_get("a/b.png", now=NOW).startswith("https://bkt.oss-cn-beijing.aliyuncs.com/a/b.png?X-Amz-")


# ---------- 经 httpx 的读写：替身服务按 SigV4 校验签名 ----------


def check_signature(request: httpx.Request, body: bytes) -> None:
    """独立重算请求头签名（按 AWS 文档的步骤逐步写出，不复用被测的 sigv4 模块）。"""
    auth = request.headers["authorization"]
    algorithm, _, rest = auth.partition(" ")
    assert algorithm == "AWS4-HMAC-SHA256"
    fields = dict(item.strip().split("=", 1) for item in rest.split(","))
    access_key, date, region, service, terminator = fields["Credential"].split("/")
    assert (access_key, service, terminator) == (ACCESS_KEY, "s3", "aws4_request")
    signed_names = fields["SignedHeaders"].split(";")
    assert {"host", "x-amz-content-sha256", "x-amz-date"} <= set(signed_names)
    payload_hash = request.headers["x-amz-content-sha256"]
    assert payload_hash == hashlib.sha256(body).hexdigest()
    headers = "".join(f"{name}:{' '.join(request.headers[name].split())}\n" for name in signed_names)
    query = "&".join(
        f"{quote(key, safe='-_.~')}={quote(value, safe='-_.~')}"
        for key, value in sorted(parse_qsl(request.url.query.decode(), keep_blank_values=True))
    )
    canonical = "\n".join(
        [
            request.method,
            request.url.raw_path.split(b"?")[0].decode(),
            query,
            headers,
            fields["SignedHeaders"],
            payload_hash,
        ]
    )
    stamp = request.headers["x-amz-date"]
    scope = f"{date}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + SECRET_KEY).encode()
    for part in (date, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    expected = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    assert fields["Signature"] == expected


class FakeS3:
    """进程内的对象存储：校验签名后按 PUT、GET、DELETE 读写字典。"""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = request.read()
        check_signature(request, body)
        path = unquote(request.url.path)
        if request.method == "PUT":
            self.objects[path] = (
                body,
                {
                    name: request.headers[name]
                    for name in ("content-type", "content-disposition")
                    if name in request.headers
                },
            )
            assert request.headers["content-length"] == str(len(body))
            return httpx.Response(200)
        if request.method == "DELETE":
            self.objects.pop(path, None)
            return httpx.Response(204)
        if path not in self.objects:
            xml = "<Error><Code>NoSuchKey</Code><Message>The specified key does not exist.</Message></Error>"
            return httpx.Response(404, content=xml.encode(), headers={"content-type": "application/xml"})
        return httpx.Response(200, content=self.objects[path][0])


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeS3:
    server = FakeS3()
    monkeypatch.setattr(
        s3_module, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(server), trust_env=False)
    )
    return server


async def test_upload_download_delete(fake: FakeS3) -> None:
    client = make_client()
    data = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 5000
    url = await client.upload(io.BytesIO(data), "dir/20260102/中文 a+b.png", "image/png")
    # 私有桶返回 24 小时的预签名地址
    assert url.startswith("http://127.0.0.1:9000/bkt/dir/20260102/%E4%B8%AD%E6%96%87%20a%2Bb.png?X-Amz-Algorithm=")
    stored, headers = fake.objects["/bkt/dir/20260102/中文 a+b.png"]
    assert stored == data
    assert headers == {"content-type": "image/png"}

    stream = await client.open("dir/20260102/中文 a+b.png")
    with stream:
        assert stream.read() == data

    await client.delete("dir/20260102/中文 a+b.png")
    assert fake.objects == {}
    # 删除对不存在的对象同样成功
    await client.delete("dir/20260102/中文 a+b.png")


async def test_upload_scriptable_type_is_attachment(fake: FakeS3) -> None:
    client = make_client(enablePublicAccess=True)
    url = await client.upload(io.BytesIO(b"<svg/>"), "a/v.svg", "image/svg+xml")
    assert url == "http://127.0.0.1:9000/bkt/a/v.svg"
    assert fake.objects["/bkt/a/v.svg"][1] == {"content-type": "image/svg+xml", "content-disposition": "attachment"}


async def test_virtual_host_requests(fake: FakeS3) -> None:
    client = make_client(
        endpoint="http://localhost:9000", domain="http://bkt.localhost:9000", enablePathStyleAccess=False
    )
    await client.upload(io.BytesIO(b"x"), "a/b.txt", "text/plain")
    request = fake.requests[0]
    assert (request.url.host, request.url.path, request.headers["host"]) == (
        "bkt.localhost",
        "/a/b.txt",
        "bkt.localhost:9000",
    )


async def test_missing_object_raises_s3_error(fake: FakeS3) -> None:
    client = make_client()
    with pytest.raises(S3Error) as caught:
        await client.open("none.png")
    assert (caught.value.status, caught.value.code) == (404, "NoSuchKey")
    assert "The specified key does not exist" in str(caught.value)


async def test_error_without_xml_keeps_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        s3_module,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(403, content=b"nope"))),
    )
    with pytest.raises(S3Error) as caught:
        await make_client().delete("a.png")
    assert (caught.value.status, caught.value.code) == (403, "")


async def test_connection_failure_propagates() -> None:
    # 没有服务监听的端口：连接被拒绝，不重试、不挂起，由调用方按系统异常处理
    client = make_client(endpoint="http://127.0.0.1:1")
    with pytest.raises(httpx.TransportError):
        await client.delete("a.png")
