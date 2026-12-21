"""S3 存储器，对应 Java S3FileClient（AWS SDK v2 的 S3Client、S3Presigner）：MinIO、RustFS、阿里云、腾讯云等。

不引入 boto3、botocore：请求用 sigv4 自己签名，经 httpx 的 AsyncClient 发送，不占线程池。Java 每个配置各留一个
S3Client 与 S3Presigner，这里每次请求按库里的配置新建客户端（构造不访问网络），所以配置改动立即生效；每次操作新建
一条连接。

- 地址：domain 为空时按 endpoint 与 bucket 补全（buildDomain）；客户端用 endpoint 访问；预签名用另一个 endpoint
  （buildPresignerEndpoint：阿里云、七牛云的自定义域名只用于访问，签名要用服务商的 endpoint，其它按 domain 去掉桶
  得到）；enablePathStyleAccess 为 true 时路径风格（endpoint/bucket/key），否则虚拟主机风格（bucket.endpoint/key；
  endpoint 的主机是 IP 地址或桶名不能作主机名一部分时 SDK 退回路径风格，这里同样处理）；
- 区域：配置的 region，其次从 endpoint 解析（AWS、阿里云、腾讯云），都没有时 us-east-1；
- 公开访问（enablePublicAccess 不是 false，null 也算公开，兼容老版本）返回 `domain/按段编码的对象名`，私有访问
  返回 24 小时的预签名 GET 地址，对象名的扩展名可携带脚本（SVG、HTML、XML）时带
  `response-content-disposition=attachment`；
- presignGetUrl 能识别以 domain、presignDomain 开头的完整地址并还原对象名；
- 上传是一次 PutObject：先读一遍算 SHA-256（签名需要），再带 Content-Length 流式发送；可携带脚本的类型加
  `Content-Disposition: attachment`；
- 下载按对象名读取，先落到临时文件再返回（对象不存在、没有权限等在返回前就失败，抛 S3Error，下载接口按系统异常，
  同 Java 的 NoSuchKeyException）。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import re
import tempfile
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import BinaryIO
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from app.infra.file import filetype
from app.infra.file.client import sigv4
from app.infra.file.client.config import ClientConfig
from app.infra.file.url import decode_url_path, encode_url_path

# S3FileClient#EXPIRATION_DEFAULT：预签名地址的默认有效期 24 小时
EXPIRATION_DEFAULT_SECONDS = 24 * 3600
# 计算 presignDomain 时本地签名用的对象名（不访问存储）
_PRESIGN_DOMAIN_KEY = "presign-domain"
_DEFAULT_REGION = "us-east-1"
_ENDPOINT_QINIU = "qiniucs.com"
_ENDPOINT_ALIYUN = "aliyuncs.com"
_ENDPOINT_TENCENT = "myqcloud.com"
_CONTENT_DISPOSITION_ATTACHMENT = "attachment"

_CHUNK = 1024 * 1024
# 错误响应只读开头这一段来解析
_ERROR_BODY_LIMIT = 64 * 1024
_CONNECT_TIMEOUT = 10.0
_IO_TIMEOUT = 30.0
_VIRTUAL_HOSTABLE_BUCKET = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
# 主机（域名、IPv4 或方括号里的 IPv6）加可选端口，没有用户信息
_AUTHORITY = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[^\s:/@\[\]?#]+)(:[0-9]+)?$")


class S3ConfigError(ValueError):
    """S3 配置无法构造客户端（Java S3FileClient#doInit 失败，按系统异常）。固定文案，不带密钥。"""


class S3Error(RuntimeError):
    """S3 服务返回的错误（AWS SDK 的 S3Exception）：HTTP 状态与错误响应里的 Code、Message。"""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"S3 请求失败：HTTP {status} {code} {message}".rstrip())
        self.status = status
        self.code = code


def is_http_url(text: str) -> bool:
    """hutool HttpUtil.isHttp、isHttps：不区分大小写的 `http://`、`https://` 前缀。"""
    lowered = text[:8].lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def build_domain(endpoint: str, bucket: str) -> str:
    """S3FileClient#buildDomain：endpoint 已带协议（MinIO、RustFS）时为 `endpoint/bucket`，否则为 `https://bucket.endpoint`
    （阿里云、腾讯云、华为云）。"""
    if is_http_url(endpoint):
        return f"{endpoint}/{bucket}"
    return f"https://{bucket}.{endpoint}"


def build_endpoint(endpoint: str) -> str:
    """S3FileClient#buildEndpoint：补全协议头。"""
    if is_http_url(endpoint):
        return endpoint
    return f"https://{endpoint}"


def build_presigner_endpoint(endpoint: str, domain: str, bucket: str, path_style: bool) -> str:
    """S3FileClient#buildPresignerEndpoint：阿里云 OSS、七牛云的自定义域名只用于访问，签名用服务商的 endpoint；其它
    按 domain 去掉桶：路径风格去掉结尾的 `/bucket`，虚拟主机风格把 `://bucket.` 换成 `://`。domain 是补全之后的值。"""
    if _ENDPOINT_ALIYUN in endpoint or _ENDPOINT_QINIU in endpoint:
        return build_endpoint(endpoint)
    if path_style:
        suffix = "/" + bucket
        return domain[: -len(suffix)] if domain.endswith(suffix) else domain
    return domain.replace("://" + bucket + ".", "://")


def _host_of(endpoint: str) -> str | None:
    """`URI.create(endpoint).getHost()`：不改大小写；取不到时为 None。"""
    try:
        netloc = urlsplit(endpoint).netloc
    except ValueError:
        return None
    host = netloc.rpartition("@")[2]
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end >= 0 else None
    return host.partition(":")[0] or None


def _region_between(host: str, begin: int, marker: str) -> str | None:
    """取 host 从 begin 到 marker 第一次出现之前的部分；没有 marker 时为 None（Java 先判断 contains）。起点在终点
    之后时同 Java `String#substring` 抛 StringIndexOutOfBoundsException，客户端建不出来。"""
    end = host.find(marker)
    if end < 0:
        return None
    if begin > end:
        raise S3ConfigError("StringIndexOutOfBoundsException：无法从 endpoint 解析区域")
    return host[begin:end]


def resolve_region(region: str, endpoint: str) -> str:
    """S3FileClient#resolveRegion：配置的区域，其次从 endpoint 解析的区域，默认 us-east-1。"""
    if region:
        return region
    if not endpoint:
        return _DEFAULT_REGION
    host: str | None = endpoint
    if is_http_url(endpoint):
        host = _host_of(endpoint)
    if not host:
        return _DEFAULT_REGION
    # AWS：s3.{region}.amazonaws.com，s3-accelerate 等其它前缀用默认值
    if "amazonaws.com" in host:
        if host.startswith("s3."):
            part = _region_between(host, 3, ".amazonaws.com")
            if part not in (None, "", "accelerate"):
                assert part is not None
                return part
        return _DEFAULT_REGION
    # 阿里云 OSS：oss-{region}.aliyuncs.com；腾讯云 COS：cos.{region}.myqcloud.com
    for provider, prefix in ((_ENDPOINT_ALIYUN, "oss-"), (_ENDPOINT_TENCENT, "cos.")):
        if provider in host and host.startswith(prefix):
            part = _region_between(host, len(prefix), "." + provider)
            if part:
                return part
    # MinIO、RustFS、七牛云等
    return _DEFAULT_REGION


@dataclass(frozen=True, slots=True)
class _Base:
    """一个 endpoint 拆成协议、主机（含端口，默认端口已去掉）与路径前缀。"""

    scheme: str
    authority: str
    prefix: str

    @property
    def hostname(self) -> str:
        host = self.authority
        if host.startswith("["):
            return host[1 : host.find("]")]
        return host.partition(":")[0]


def _parse_base(endpoint: str) -> _Base:
    try:
        parts = urlsplit(endpoint)
    except ValueError as error:
        raise S3ConfigError("S3 endpoint 无法解析") from error
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not _AUTHORITY.match(parts.netloc) or parts.query or parts.fragment:
        raise S3ConfigError("S3 endpoint 必须是 http 或 https 地址，不带用户信息、查询串与片段")
    authority = parts.netloc
    default_port = ":80" if scheme == "http" else ":443"
    if authority.endswith(default_port):
        authority = authority[: -len(default_port)]
    return _Base(scheme, authority, parts.path.rstrip("/"))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _locate(base: _Base, bucket: str, key: str, path_style: bool) -> tuple[str, str, str]:
    """对象的地址，返回（不带查询串的 URL，Host 头，规范 URI）。虚拟主机风格要求桶名能作主机名的一部分、endpoint 的主机
    不是 IP 地址，否则同 SDK 退回路径风格。"""
    if path_style or _is_ip(base.hostname) or not _VIRTUAL_HOSTABLE_BUCKET.match(bucket):
        host = base.authority
        raw = f"{base.prefix}/{bucket}/{key}"
    else:
        host = f"{bucket}.{base.authority}"
        raw = f"{base.prefix}/{key}"
    canonical = sigv4.uri_encode(raw, keep_slash=True)
    return f"{base.scheme}://{host}{canonical}", host, canonical


def remove_url_path_query_and_fragment(path: str) -> str:
    """HttpUtils#removeUrlPathQueryAndFragment：从第一个 `?`，或在它之前出现的第一个 `#` 处截断。"""
    end = len(path)
    index = path.find("?")
    if index >= 0:
        end = index
    index = path.find("#")
    if 0 <= index < end:
        end = index
    return path[:end]


def _measure(source: BinaryIO) -> tuple[int, str]:
    """读完 source，返回（长度，SHA-256 十六进制），并回到开头。"""
    source.seek(0)
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(_CHUNK):
        digest.update(chunk)
        size += len(chunk)
    source.seek(0)
    return size, digest.hexdigest()


async def _iterate(source: BinaryIO) -> AsyncIterator[bytes]:
    while chunk := await asyncio.to_thread(source.read, _CHUNK):
        yield chunk


def _error_of(status: int, body: bytes) -> S3Error:
    """解析错误响应 `<Error><Code>…</Code><Message>…</Message></Error>`；HEAD 与解析不了的响应只有状态。"""
    code = message = ""
    if body:
        with contextlib.suppress(ElementTree.ParseError):
            root = ElementTree.fromstring(body[:_ERROR_BODY_LIMIT])
            code = (root.findtext("Code") or "").strip()
            message = (root.findtext("Message") or "").strip()
    return S3Error(status, code, message)


@dataclass(frozen=True, slots=True)
class S3Client:
    config_id: int
    bucket: str
    # 补全后的访问域名（config.domain，空时按 endpoint 与 bucket 推出）
    domain: str
    # 预签名地址的域名：对任意对象名本地签名一次，去掉对象名与签名参数后剩下的部分，入库的预签名地址靠它还原对象名
    presign_domain: str
    public: bool
    path_style: bool
    region: str
    credentials: sigv4.Credentials
    endpoint: _Base
    presigner: _Base

    # ---------- 预签名（本地计算，不访问存储） ----------

    def presign_put(self, path: str, now: datetime | None = None) -> str:
        """S3FileClient#presignPutUrl：PUT 预签名，24 小时。"""
        return self._presign("PUT", path, [], EXPIRATION_DEFAULT_SECONDS, now)

    def presign_get(self, url: str, expiration_seconds: int | None = None, now: datetime | None = None) -> str:
        """S3FileClient#presignGetUrl：公开访问返回 `domain/按段编码的对象名`，不签名；私有访问返回 GET 预签名地址，
        有效期默认 24 小时。url 是以 domain、presignDomain 加 `/` 开头的完整地址时，去掉域名、查询串与片段、按 URL
        路径解码（`+` 保持字面）还原对象名；其它输入按已经是未编码的对象名。"""
        path = self.object_name(url)
        if self.public:
            return self.domain + "/" + encode_url_path(path)
        query: list[tuple[str, str]] = []
        if filetype.is_scriptable(filetype.detect_by_name(path)):
            query.append(("response-content-disposition", _CONTENT_DISPOSITION_ATTACHMENT))
        expiry = EXPIRATION_DEFAULT_SECONDS if expiration_seconds is None else expiration_seconds
        return self._presign("GET", path, query, expiry, now)

    def object_name(self, url: str) -> str:
        domain = None
        if url.startswith(self.domain + "/"):
            domain = self.domain
        elif url.startswith(self.presign_domain + "/"):
            domain = self.presign_domain
        if domain is None:
            return url
        return decode_url_path(remove_url_path_query_and_fragment(url[len(domain) + 1 :]))

    def _presign(
        self, method: str, path: str, query: Sequence[tuple[str, str]], expires: int, now: datetime | None
    ) -> str:
        url, host, canonical_uri = _locate(self.presigner, self.bucket, path, self.path_style)
        signed = sigv4.presigned_query(
            method, canonical_uri, host, query, self.credentials, self.region, expires, now or _utc_now()
        )
        return f"{url}?{signed}"

    # ---------- 读写（访问存储） ----------

    async def upload(self, source: BinaryIO, path: str, content_type: str) -> str:
        """S3FileClient#upload：单次上传，返回 presignGet(path)：公开访问为拼接的地址，私有访问为 24 小时的预签名地址。
        source 必须可回读（读一遍算摘要再发送）。"""
        size, payload_hash = await asyncio.to_thread(_measure, source)
        headers = {"content-type": content_type}
        if filetype.is_scriptable(content_type):
            headers["content-disposition"] = _CONTENT_DISPOSITION_ATTACHMENT
        async with _http() as http:
            response = await self._send(http, "PUT", path, headers, payload_hash, content=_iterate(source), length=size)
            await _expect(response, 200, 204)
        return self.presign_get(path)

    async def delete(self, path: str) -> None:
        """S3FileClient#delete：S3 的删除对不存在的对象同样成功。"""
        async with _http() as http:
            response = await self._send(http, "DELETE", path, {}, sigv4.EMPTY_PAYLOAD_HASH)
            await _expect(response, 200, 204)

    async def open(self, path: str) -> BinaryIO:
        """S3FileClient#getStream：对象不存在时抛 S3Error（NoSuchKey），不返回 None。内容先落到临时文件再返回，
        调用方负责关闭（关闭即删除临时文件）。"""
        async with _http() as http:
            response = await self._send(http, "GET", path, {}, sigv4.EMPTY_PAYLOAD_HASH, stream=True)
            try:
                await _expect(response, 200)
                target = tempfile.TemporaryFile()
                try:
                    async for chunk in response.aiter_bytes(_CHUNK):
                        await asyncio.to_thread(target.write, chunk)
                    target.seek(0)
                except BaseException:
                    target.close()
                    raise
            finally:
                await response.aclose()
        return target

    async def _send(
        self,
        http: httpx.AsyncClient,
        method: str,
        path: str,
        headers: Mapping[str, str],
        payload_hash: str,
        *,
        content: AsyncIterator[bytes] | None = None,
        length: int | None = None,
        stream: bool = False,
    ) -> httpx.Response:
        url, host, canonical_uri = _locate(self.endpoint, self.bucket, path, self.path_style)
        now = _utc_now()
        signed = {
            **headers,
            "host": host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": sigv4.amz_date(now),
        }
        authorization = sigv4.authorization(
            method, canonical_uri, [], signed, payload_hash, self.credentials, self.region, now
        )
        send_headers = {**signed, "authorization": authorization, "accept-encoding": "identity"}
        if length is not None:
            send_headers["content-length"] = str(length)
        request = http.build_request(method, url, headers=send_headers, content=content)
        return await http.send(request, stream=stream)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _http() -> httpx.AsyncClient:
    """不跟随重定向（签过名的请求不应转发到别的地址）、不读代理环境变量（SDK 默认也不读）。"""
    return httpx.AsyncClient(
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(_IO_TIMEOUT, connect=_CONNECT_TIMEOUT),
    )


async def _expect(response: httpx.Response, *statuses: int) -> None:
    """状态不在 statuses 里时按 S3 错误响应抛出。"""
    if response.status_code in statuses:
        return
    raise _error_of(response.status_code, (await response.aread())[:_ERROR_BODY_LIMIT])


def new_s3_client(config_id: int, config: ClientConfig) -> S3Client:
    """S3FileClient#doInit。endpoint 不是 http、https 地址、签名地址无法拆解或 endpoint 里取区域失败时抛 S3ConfigError，
    读写文件的接口按系统异常返回。"""
    endpoint = config.text("endpoint")
    bucket = config.text("bucket")
    path_style = config.values.get("enablePathStyleAccess") is True
    region = resolve_region(config.text("region"), endpoint)
    domain = config.text("domain") or build_domain(endpoint, bucket)
    base = _parse_base(build_endpoint(endpoint))
    presigner = _parse_base(build_presigner_endpoint(endpoint, domain, bucket, path_style))
    presigned_sample = _locate(presigner, bucket, _PRESIGN_DOMAIN_KEY, path_style)[0]
    return S3Client(
        config_id=config_id,
        bucket=bucket,
        domain=domain,
        presign_domain=presigned_sample.removesuffix("/" + _PRESIGN_DOMAIN_KEY),
        # null 也算公开（兼容老版本），只有明确为 false 才签名
        public=config.values.get("enablePublicAccess") is not False,
        path_style=path_style,
        region=region,
        credentials=sigv4.Credentials(config.text("accessKey"), config.text("accessSecret")),
        endpoint=base,
        presigner=presigner,
    )
