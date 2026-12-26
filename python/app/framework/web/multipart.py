"""multipart/form-data 请求体：按 Tomcat 10.1.55 解析成 Servlet 参数与上传文件（Spring MultipartFile）。

- `MultipartMiddleware` 在 API 日志中间件之外解析一次（Java ApiAccessLogFilter 取参数表时 Tomcat 已解析各部件），
  结果放进请求 state：没有 filename 的表单部件是参数（排在查询串参数之后），带 filename 的部件写入临时文件，
  请求结束时删除；
- 解析失败或超限时没有任何请求体参数，`check_multipart` 在过滤器（认证、租户守卫）之后、查找处理器之前报错
  （DispatcherServlet#checkMultipart）：超限 400「上传文件过大，请调整后重试」，其它格式错误按系统异常。

部件的取舍、Content-Disposition 的解析与上限同 Go 参照的 `web` 包（multipart.go），见 python/AGENTS.md 第 4、13 节。
"""

from __future__ import annotations

import asyncio
import enum
import os
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import BinaryIO

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.framework.common.exception import ServiceException
from app.framework.web.disposition import form_data_part, spring_disposition_valid, spring_filename

# 上限取固定 Java 的实际配置：spring.servlet.multipart 的 max-request-size 32MB、max-file-size 16MB（对每个部件生效），
# Tomcat Connector 默认的 maxPartCount 50、maxPartHeaderSize 512、maxPostSize 2 MiB（只算文本字段）
MAX_REQUEST_BYTES = 32 * 1024 * 1024
MAX_ITEM_BYTES = 16 * 1024 * 1024
MAX_PARTS = 50
MAX_HEADER_BYTES = 512
MAX_POST_SIZE = 2 * 1024 * 1024

_STATE_KEY = "yudao_multipart"
_FILE_PREFIX = "yudao-multipart-"
MULTIPART_FILE_TYPE = (
    "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile"
)


class MultipartError(enum.Enum):
    """解析失败的固定分类：响应与日志只用这些文案，不带请求头或正文的原文。"""

    LIMIT = "multipart 请求超出限制"
    BOUNDARY = "multipart 请求缺少合法的 boundary"
    MALFORMED = "multipart 请求体格式错误"
    DISPOSITION = "multipart 部件的 Content-Disposition 无法按 Spring ContentDisposition 解析"


class MultipartFailure(Exception):
    """multipart 请求格式错误（MultipartException），由兜底按系统异常处理。"""

    def __init__(self, kind: MultipartError) -> None:
        super().__init__(kind.value)
        self.kind = kind


class MissingPartError(Exception):
    """`@RequestParam MultipartFile` 缺少文件部件（MissingServletRequestPartException；请求不是 multipart 时是
    MultipartException）。固定 Java 的 GlobalExceptionHandler 没有单独处理，由兜底按系统异常处理。"""

    def __init__(self, name: str) -> None:
        super().__init__(f"缺少文件部件 {name}")


@dataclass
class UploadedFile:
    """带 filename 的部件，对应 Spring MultipartFile：`filename` 是 getOriginalFilename()（按 Spring ContentDisposition
    取，None 时 Spring 把部件当参数，不是 MultipartFile），`size` 是 getSize()。内容在临时文件里，请求结束时删除。"""

    field: str
    filename: str | None
    size: int
    path: str

    def open(self) -> BinaryIO:
        """打开内容（阻塞调用，放线程池），调用方负责关闭。"""
        return open(self.path, "rb")


@dataclass
class MultipartForm:
    """一次请求解析出的内容：`pairs` 是参数（按部件顺序），`files` 是 Tomcat 认定的文件部件。"""

    pairs: list[tuple[str, str]] = field(default_factory=list)
    files: list[UploadedFile] = field(default_factory=list)
    error: MultipartError | None = None

    def file(self, name: str) -> UploadedFile | None:
        """StandardMultipartHttpServletRequest#getFile：名为 name 的第一个文件部件（只含 Spring 取得到文件名的）。"""
        if self.error is not None:
            return None
        return next((item for item in self.files if item.field == name and item.filename is not None), None)

    def file_type(self, name: str) -> str | None:
        """同名文件部件在 Spring 参数转换文案中的来源类型；一个是 MultipartFile，多个是 ArrayList。"""
        count = sum(item.field == name and item.filename is not None for item in self.files)
        return None if count == 0 else MULTIPART_FILE_TYPE if count == 1 else "java.util.ArrayList"

    def remove_files(self) -> None:
        for item in self.files:
            try:
                os.remove(item.path)
            except FileNotFoundError:
                pass
        self.files = []


def is_multipart(content_type: str | None) -> bool:
    """Spring StandardServletMultipartResolver 按 `multipart/form-data` 前缀（不区分大小写）认定，随后 Tomcat 再找
    boundary，所以参数畸形或缺 boundary 的请求同样走解析失败，不当普通请求。其它 multipart 类型不解析。"""
    return (content_type or "").lower().startswith("multipart/form-data")


def multipart_form(scope: Scope) -> MultipartForm | None:
    value = (scope.get("state") or {}).get(_STATE_KEY)
    return value if isinstance(value, MultipartForm) else None


def check_multipart(request: Request) -> None:
    """DispatcherServlet#checkMultipart：解析失败时在查找处理器之前报错。超限类错误（整包、单个部件、部件数、部件头、
    文本字段合计）是 MaxUploadSizeExceededException，GlobalExceptionHandler 返回 400；其它是 MultipartException，
    按系统异常。"""
    form = multipart_form(request.scope)
    if form is None or form.error is None:
        return
    if form.error is MultipartError.LIMIT:
        raise ServiceException(400, "上传文件过大，请调整后重试")
    raise MultipartFailure(form.error)


class MultipartMiddleware:
    """放在 CORS 之内、API 日志中间件之外：解析 multipart 请求体，后面的处理读到的请求体为空。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        content_type = headers.get("content-type")
        if not is_multipart(content_type):
            await self.app(scope, receive, send)
            return
        form = await parse_multipart(receive, content_type or "", headers.get("content-length"))
        scope.setdefault("state", {})[_STATE_KEY] = form
        try:
            await self.app(scope, _consumed(receive), send)
        finally:
            await asyncio.to_thread(form.remove_files)


def _consumed(receive: Receive) -> Receive:
    """请求体已读完：先给一条空的请求体消息，之后交给原始 receive（只会等到断开）。"""
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return await receive()

    return replay


async def parse_multipart(receive: Receive, content_type: str, content_length: str | None) -> MultipartForm:
    """解析请求体。Tomcat FileItemIteratorImpl#init：声明的长度超过整包上限时不读请求体，直接失败；长度未知时按读到的
    字节数兜底；之后才取 boundary。失败时删除已写的临时文件，结果里没有参数。"""
    if content_length is not None and content_length.isdigit() and int(content_length) > MAX_REQUEST_BYTES:
        return MultipartForm(error=MultipartError.LIMIT)
    boundary = media_boundary(content_type)
    if not boundary:
        return MultipartForm(error=MultipartError.BOUNDARY)
    form = MultipartForm()
    try:
        await _Parser(_Body(receive), boundary.encode("utf-8"), form).run()
    except _Abort as abort:
        await asyncio.to_thread(form.remove_files)
        return MultipartForm(error=abort.kind)
    except Exception:
        await asyncio.to_thread(form.remove_files)
        return MultipartForm(error=MultipartError.MALFORMED)
    return form


# RFC 2045 的 tspecials
_TSPECIALS = frozenset('()<>@,;:\\"/[]?=')


def _is_token_char(ch: str) -> bool:
    return " " < ch < "\x7f" and ch not in _TSPECIALS


def _consume_token(text: str) -> tuple[str, str]:
    end = 0
    while end < len(text) and _is_token_char(text[end]):
        end += 1
    return text[:end], text[end:]


def _consume_value(text: str) -> tuple[str, str]:
    if not text.startswith('"'):
        return _consume_token(text)
    out: list[str] = []
    index = 1
    while index < len(text):
        ch = text[index]
        if ch == '"':
            return "".join(out), text[index + 1 :]
        if ch == "\\" and index + 1 < len(text) and text[index + 1] in _TSPECIALS:
            out.append(text[index + 1])
            index += 2
            continue
        if ch in "\r\n":
            return "", text
        out.append(ch)
        index += 1
    return "", text


def media_boundary(content_type: str) -> str | None:
    """按 Go `mime.ParseMediaType` 的严格语法取 boundary（与 Go 参照相同）：类型必须是 `token/token`，参数是
    `; token=token 或带引号的字符串`，同名参数重复、参数不合法时视为没有 boundary；只容忍结尾多余的 `;`。Tomcat 的宽松
    写法（逗号分隔、重复参数取后一个）不模拟（python/AGENTS.md 第 13 节）。"""
    base, _, _ = content_type.partition(";")
    media = base.strip().lower()
    kind, rest = _consume_token(media)
    if not kind or not rest.startswith("/"):
        return None
    subtype, rest = _consume_token(rest[1:])
    if not subtype or rest:
        return None
    params: dict[str, str] = {}
    text = content_type[len(base) :]
    while text:
        text = text.lstrip()
        if not text:
            break
        key, value, following = _consume_param(text)
        if not key:
            if following.strip() == ";":
                break
            return None
        if key in params:
            return None
        params[key] = value
        text = following
    return params.get("boundary") or None


def _consume_param(text: str) -> tuple[str, str, str]:
    rest = text.lstrip()
    if not rest.startswith(";"):
        return "", "", text
    rest = rest[1:].lstrip()
    name, rest = _consume_token(rest)
    if not name:
        return "", "", text
    rest = rest.lstrip()
    if not rest.startswith("="):
        return "", "", text
    rest = rest[1:].lstrip()
    value, following = _consume_value(rest)
    if not value and following == rest:
        return "", "", text
    return name.lower(), value, following


class _Abort(Exception):
    def __init__(self, kind: MultipartError) -> None:
        super().__init__(kind.value)
        self.kind = kind


class _Body:
    """逐块读取 ASGI 请求体，累计超过整包上限即失败。"""

    def __init__(self, receive: Receive) -> None:
        self.receive = receive
        self.buffer = bytearray()
        self.done = False
        self.total = 0

    async def fill(self) -> bool:
        """再读一块；请求体已读完时返回 False。"""
        if self.done:
            return False
        message = await self.receive()
        if message["type"] != "http.request":
            self.done = True
            raise _Abort(MultipartError.MALFORMED)
        chunk: bytes = message.get("body", b"")
        self.total += len(chunk)
        if self.total > MAX_REQUEST_BYTES:
            raise _Abort(MultipartError.LIMIT)
        self.buffer += chunk
        if not message.get("more_body", False):
            self.done = True
        return True

    async def take(self, size: int) -> bytes:
        while len(self.buffer) < size:
            if not await self.fill():
                raise _Abort(MultipartError.MALFORMED)
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data


Sink = Callable[[bytes], Awaitable[None]]


class _Parser:
    def __init__(self, body: _Body, boundary: bytes, form: MultipartForm) -> None:
        self.body = body
        self.dash_boundary = b"--" + boundary
        self.delimiter = b"\r\n--" + boundary
        self.form = form

    async def run(self) -> None:
        """MultipartStream：跳过前言到第一个 `--boundary`；每个分隔符之后是 `--`（结束）或 CRLF（下一个部件）。

        只有合法的顶层表单部件（form_data_part）是参数或文件，其余部件（没有 Content-Disposition、`attachment`、
        没有 name）跳过、不计部件数；带 name、Content-Type 为 multipart/mixed 的部件不展开，整个跳过。Tomcat 读完全部
        部件后 Spring 才对每个表单部件执行 ContentDisposition#parse，所以第一个不合法的部件在读到结尾、没有超限时再报。
        """
        await self._skip_preamble()
        count = 0
        post_size = 0
        disposition_error = False
        while True:
            tail = await self.body.take(2)
            if tail == b"--":
                break
            if tail != b"\r\n":
                raise _Abort(MultipartError.MALFORMED)
            headers = await self._read_headers()
            disposition = headers.get("content-disposition", "")
            part = form_data_part(disposition)
            if part is None or headers.get("content-type", "").lower().startswith("multipart/mixed"):
                await self._stream_part(_discard)
                continue
            if not disposition_error and not spring_disposition_valid(disposition):
                disposition_error = True
            if count >= MAX_PARTS:
                raise _Abort(MultipartError.LIMIT)
            count += 1
            name, _, is_file = part
            if is_file:
                await self._save_file(name, spring_filename(disposition))
                continue
            value = bytearray()

            async def collect(data: bytes, value: bytearray = value) -> None:
                value.extend(data)
                if len(value) > MAX_ITEM_BYTES:
                    raise _Abort(MultipartError.LIMIT)

            await self._stream_part(collect)
            post_size += len(name.encode("utf-8")) + 1 + len(value) + 1
            if post_size > MAX_POST_SIZE:
                raise _Abort(MultipartError.LIMIT)
            # 参数值按请求编码（Spring Boot 强制 UTF-8）解码
            self.form.pairs.append((name, value.decode("utf-8", "replace")))
        if disposition_error:
            raise _Abort(MultipartError.DISPOSITION)

    async def _skip_preamble(self) -> None:
        body = self.body
        keep = len(self.dash_boundary) - 1
        while True:
            index = body.buffer.find(self.dash_boundary)
            if index >= 0:
                del body.buffer[: index + len(self.dash_boundary)]
                return
            if len(body.buffer) > keep:
                del body.buffer[: len(body.buffer) - keep]
            if not await body.fill():
                raise _Abort(MultipartError.MALFORMED)

    async def _read_headers(self) -> dict[str, str]:
        """读到空行为止。部件头（含结尾的空行）超过 512 字节即超限；没有冒号的行按格式错误（同 Go 参照）。名称不区分
        大小写，同名取第一个（FileItemHeaders#getHeader），以空白开头的行接到上一行。"""
        body = self.body
        while True:
            if len(body.buffer) >= 2 and body.buffer.startswith(b"\r\n"):
                del body.buffer[:2]
                return {}
            index = body.buffer.find(b"\r\n\r\n")
            if index >= 0:
                if index + 4 > MAX_HEADER_BYTES:
                    raise _Abort(MultipartError.LIMIT)
                block = bytes(body.buffer[:index])
                del body.buffer[: index + 4]
                return _parse_headers(block.decode("utf-8", "replace"))
            if len(body.buffer) > MAX_HEADER_BYTES:
                raise _Abort(MultipartError.LIMIT)
            if not await body.fill():
                raise _Abort(MultipartError.MALFORMED)

    async def _stream_part(self, sink: Sink) -> None:
        """把部件内容交给 sink，直到下一个分隔符（不含分隔符前的 CRLF）。"""
        body = self.body
        keep = len(self.delimiter) - 1
        while True:
            index = body.buffer.find(self.delimiter)
            if index >= 0:
                await sink(bytes(body.buffer[:index]))
                del body.buffer[: index + len(self.delimiter)]
                return
            if len(body.buffer) > keep:
                cut = len(body.buffer) - keep
                await sink(bytes(body.buffer[:cut]))
                del body.buffer[:cut]
            if not await body.fill():
                raise _Abort(MultipartError.MALFORMED)

    async def _save_file(self, name: str, filename: str | None) -> None:
        fd, path = await asyncio.to_thread(tempfile.mkstemp, prefix=_FILE_PREFIX)
        handle = os.fdopen(fd, "wb")
        saved = UploadedFile(field=name, filename=filename, size=0, path=path)
        self.form.files.append(saved)

        async def write(data: bytes) -> None:
            if not data:
                return
            saved.size += len(data)
            if saved.size > MAX_ITEM_BYTES:
                raise _Abort(MultipartError.LIMIT)
            await asyncio.to_thread(handle.write, data)

        try:
            await self._stream_part(write)
        finally:
            await asyncio.to_thread(handle.close)


async def _discard(data: bytes) -> None:
    return None


def _parse_headers(text: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    last: str | None = None
    for line in text.split("\r\n"):
        if line[:1] in (" ", "\t") and last is not None:
            headers[last] = (headers[last] + " " + line.strip()).strip()
            continue
        name, sep, value = line.partition(":")
        if not sep:
            raise _Abort(MultipartError.MALFORMED)
        key = name.strip().lower()
        if key in headers:
            last = None
            continue
        headers[key] = value.strip()
        last = key
    return headers
