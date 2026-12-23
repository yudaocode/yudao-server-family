"""SMTP 投递（同 Go 参照 `system/mail/smtp.go`），只用标准库 asyncio、ssl。

流程按 Hutool MailUtil.send（Angus Mail SMTPTransport）：连接（隐式 TLS 时握手）→ EHLO（失败时 HELO）→ 服务端支持
且开启 starttlsEnable 时 STARTTLS → 服务端声明 AUTH 时认证（见 `_pick_auth`）→ MAIL、RCPT（收件、抄送、密送）、DATA
→ QUIT（失败不影响结果）。每一步按账号的 timeout 限时（0 时 60 秒），整体不超过 10 分钟。取消（停止服务）时
CancelledError 照常抛出，连接随之关闭。

失败统一为 `SendError`：只有本地阶段、归一化的原因与数值应答码，不含服务端回复原文与底层异常文本。认证机制的选择与
失败只按 Angus Mail 的可观察行为实现，没有复制其源码。
"""

from __future__ import annotations

import asyncio
import base64
import secrets
import socket
import ssl
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import format_datetime
from typing import Any

from app.system.mail.header import address_list, address_text, subject_header, utf8_bytes

# 账号 timeout 为 0 时每一步的时限（Java 不限制，服务端不响应时后台线程一直挂起）
DEFAULT_STEP_SECONDS = 60.0
# 一次发送（连接到 DATA 结束）的总时限，不小于单步时限
MAX_SEND_SECONDS = 600.0
# 邮件已被接收后等 QUIT 应答的上限（不超过单步时限）
QUIT_SECONDS = 5.0
# 邮件日志 send_message_id 列的宽度（varchar(255)）
MESSAGE_ID_LIMIT = 255


@dataclass(frozen=True)
class SmtpOptions:
    """发送的可替换项，默认即生产配置。"""

    # TLS 信任的根证书；None 时用系统信任库（ssl.create_default_context，`SSL_CERT_FILE` 可指定）
    ssl_context: ssl.SSLContext | None = None
    # EHLO 用的本机名，空时取主机名（取不到或含空白时为 localhost）
    local_name: str = ""


@dataclass(frozen=True)
class SmtpAccount:
    """发件账号（MailSendServiceImpl#buildMailAccount：总是开启认证）。"""

    host: str
    port: int
    username: str
    password: str = field(repr=False)
    ssl: bool = False  # 隐式 TLS（mail.smtp.ssl.enable）
    starttls: bool = False  # 服务端支持时升级（mail.smtp.starttls.enable，不强制）
    timeout_millis: int = 0


@dataclass(frozen=True)
class Envelope:
    """一封邮件：密送只进 RCPT，不进邮件头。"""

    from_name: str
    from_addr: str
    to: list[str]
    cc: list[str]
    bcc: list[str]
    subject: str
    html: str
    date: datetime


class SendError(Exception):
    """发送失败：`SMTP <阶段><原因>`。"""

    def __init__(self, stage: str, reason: str) -> None:
        super().__init__(f"SMTP {stage}{reason}")


class _ReplyError(Exception):
    """服务端应答码不符合期望（Go textproto.Error）。"""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class _ProtocolError(Exception):
    """应答无法解析（Go textproto.ProtocolError）。"""


class _AuthError(Exception):
    """认证过程中本地判定的失败，原因是固定文案。"""


class _ClosedError(Exception):
    """读到 EOF：连接被服务器关闭。"""


# 每一步可能出现、需要归一的异常（取消不在其中）
_STEP_ERRORS = (
    TimeoutError,
    OSError,
    asyncio.IncompleteReadError,
    _ReplyError,
    _ProtocolError,
    _AuthError,
    _ClosedError,
    OverflowError,  # 端口越界
    ValueError,  # 主机名不能按 IDNA 编码、应答行超过 StreamReader 的上限
)

_NO_MECHANISM = "服务器没有声明 LOGIN 或 PLAIN 认证"
_PLAIN_CHALLENGE = "服务器对 PLAIN 认证要求继续应答"
_LOGIN_EXTRA_REPLY = "LOGIN 认证的应答次数过多"


def local_name(options: SmtpOptions) -> str:
    if options.local_name:
        return options.local_name
    try:
        name = socket.gethostname()
    except OSError:
        return "localhost"
    if name and not any(ch in name for ch in " \r\n"):
        return name
    return "localhost"


def _message_id_host(host: str) -> bool:
    return bool(host) and all(ch.isascii() and (ch.isalnum() or ch in "-.") for ch in host)


def new_message_id(host: str) -> str:
    """`<随机串@本机名>`：与 JavaMail UniqueValue#getUniqueMessageIDValue 一样取本机名（EHLO 用的同一个）。本机名
    含字母、数字、`-`、`.` 以外的字符或总长超过 send_message_id 列宽时用 localhost，避免服务端已接收而写库失败。"""
    unique = secrets.token_hex(16)
    if not _message_id_host(host) or len(f"<{unique}@{host}>") > MESSAGE_ID_LIMIT:
        host = "localhost"
    return f"<{unique}@{host}>"


def build_message(envelope: Envelope, message_id: str) -> bytes:
    """组装 MIME：multipart/mixed 里一段 UTF-8 的 text/html（Base64），对应 Hutool Mail 的 HTML 正文；主题与发件人名称
    按 RFC 2047 编码，From、To、Cc、Subject 按 JavaMail 的规则折行，密送不写进邮件头。"""
    boundary = "----=_Part_" + secrets.token_hex(12)
    lines = [
        "Date: " + format_datetime(envelope.date),
        "From: " + address_list(len("From: "), [address_text(envelope.from_name, envelope.from_addr)]),
    ]
    if envelope.to:
        lines.append("To: " + address_list(len("To: "), envelope.to))
    if envelope.cc:
        lines.append("Cc: " + address_list(len("Cc: "), envelope.cc))
    lines += [
        "Message-ID: " + message_id,
        "Subject: " + subject_header(envelope.subject),
        "MIME-Version: 1.0",
        # 与 Java 一样把 boundary 折到下一行
        f'Content-Type: multipart/mixed; \r\n\tboundary="{boundary}"',
        "",
        "--" + boundary,
        "Content-Type: text/html; charset=UTF-8",
        "Content-Transfer-Encoding: base64",
        "",
    ]
    encoded = base64.b64encode(utf8_bytes(envelope.html)).decode("ascii")
    lines += [encoded[index : index + 76] for index in range(0, len(encoded), 76)]
    lines.append(f"--{boundary}--")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _dot_stuff(data: bytes) -> bytes:
    """DATA 的透明处理：行首的 `.` 写成 `..`，再以 `.` 单独一行结束。"""
    if data.startswith(b"."):
        data = b"." + data
    return data.replace(b"\r\n.", b"\r\n..") + b".\r\n"


def _pick_auth(extensions: dict[str, str]) -> str:
    """SMTPTransport#authenticate：按 LOGIN、PLAIN、DIGEST-MD5、NTLM 的顺序取第一个服务端支持的机制（XOAUTH2 默认
    关闭），这里只实现前两种。LOGIN 另外兼容只写成 `AUTH=LOGIN` 的旧服务端，但前提是也声明了 AUTH 扩展（只声明
    `AUTH=LOGIN` 时 Angus Mail 认证失败、不再投递）。与 JavaMail 一样，明文连接上也会认证。"""
    if "AUTH" not in extensions:
        raise _AuthError(_NO_MECHANISM)
    offered = set(extensions["AUTH"].upper().split())
    if "LOGIN" in offered or "AUTH=LOGIN" in extensions:
        return "LOGIN"
    if "PLAIN" in offered:
        return "PLAIN"
    raise _AuthError(_NO_MECHANISM)


def _classify(stage: str, step_millis: int, error: BaseException) -> SendError:
    """把底层异常归一成「阶段 + 原因」。"""
    if isinstance(error, TimeoutError):
        return SendError(stage, f"超时（{step_millis} 毫秒）")
    if isinstance(error, _ReplyError):
        kind = {4: "服务器暂时拒绝", 5: "服务器永久拒绝"}.get(error.code // 100, "服务器应答异常")
        return SendError(stage, f"失败：{kind}，应答码 {error.code}")
    reason = "网络错误"
    if isinstance(error, _AuthError):
        reason = str(error)
    elif isinstance(error, _ProtocolError):
        reason = "服务器应答无法解析"
    elif isinstance(error, socket.gaierror | UnicodeError):
        reason = "无法解析服务器地址"
    elif isinstance(error, ssl.SSLCertVerificationError):
        reason = "服务器证书校验失败"
    elif isinstance(error, ssl.SSLError):
        reason = "TLS 握手失败"
    elif isinstance(error, ConnectionRefusedError):
        reason = "服务器拒绝连接"
    elif isinstance(error, _ClosedError | asyncio.IncompleteReadError | ConnectionResetError | BrokenPipeError):
        reason = "连接被服务器关闭"
    elif isinstance(error, OSError | OverflowError) and stage == "连接":
        reason = "无法连接服务器"
    return SendError(stage, "失败：" + reason)


async def send(options: SmtpOptions, account: SmtpAccount, envelope: Envelope) -> str:
    """投递一封 HTML 邮件，返回 Message-ID；失败时抛出 SendError。"""
    step = account.timeout_millis / 1000 if account.timeout_millis > 0 else DEFAULT_STEP_SECONDS
    total = max(MAX_SEND_SECONDS, step)
    session = _Session(options, account, step)
    try:
        async with asyncio.timeout(total) as scope:
            return await session.run(envelope)
    except TimeoutError:
        if scope.expired():
            raise SendError(session.stage, f"超时（整体超过 {round(total * 1000)} 毫秒）") from None
        raise
    finally:
        session.close()


class _Session:
    def __init__(self, options: SmtpOptions, account: SmtpAccount, step: float) -> None:
        self._options = options
        self._account = account
        self._step = step
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._extensions: dict[str, str] = {}
        self.stage = "连接"

    def close(self) -> None:
        if self._writer is not None:
            self._writer.close()

    async def run(self, envelope: Envelope) -> str:
        account = self._account
        context = self._options.ssl_context or _default_context()
        name = local_name(self._options)
        self.stage = "连接"
        await self._guard(self._connect())
        if account.ssl:
            await self._guard(self._start_tls(context))
        await self._guard(self._expect(220))
        await self._guard(self._hello(name))
        if not account.ssl and account.starttls and "STARTTLS" in self._extensions:
            self.stage = "STARTTLS "
            await self._guard(self._command("STARTTLS", 220))
            await self._guard(self._start_tls(context))
            await self._guard(self._hello(name))
        if "AUTH" in self._extensions or "AUTH=LOGIN" in self._extensions:
            self.stage = "认证"
            await self._guard(self._authenticate())
        self.stage = "投递"
        message_id = new_message_id(name)
        data = build_message(envelope, message_id)
        await self._guard(self._command(f"MAIL FROM:<{envelope.from_addr}>", 250))
        for rcpt in [*envelope.to, *envelope.cc, *envelope.bcc]:
            await self._guard(self._command(f"RCPT TO:<{rcpt}>", 25))
        await self._guard(self._command("DATA", 354))
        await self._guard(self._data(data))
        # 邮件已被接收：QUIT 只短暂等待，失败不影响结果
        try:
            async with asyncio.timeout(min(self._step, QUIT_SECONDS)):
                await self._command("QUIT", 221)
        except _STEP_ERRORS:
            pass
        return message_id

    async def _guard(self, operation: Coroutine[Any, Any, object]) -> None:
        """每一步按单步时限执行，异常归一成 SendError（取消照常抛出）。"""
        try:
            async with asyncio.timeout(self._step):
                await operation
        except _STEP_ERRORS as error:
            raise _classify(self.stage, round(self._step * 1000), error) from None

    async def _connect(self) -> None:
        """先校验端口再解析主机（同 Java InetSocketAddress）：Linux 的 getaddrinfo 会把 70000 截断成 4464，连到别的
        服务上。"""
        host, port = self._account.host, self._account.port
        if not 0 <= port <= 65535:
            raise OverflowError(f"端口越界：{port}")
        self._reader, self._writer = await asyncio.open_connection(host, port)

    async def _start_tls(self, context: ssl.SSLContext) -> None:
        assert self._writer is not None
        await self._writer.start_tls(context, server_hostname=self._account.host)

    async def _hello(self, name: str) -> None:
        """EHLO 失败（应答码不符或无法解析）时改用 HELO，HELO 没有扩展。"""
        try:
            lines = await self._command(f"EHLO {name}", 250)
        except (_ReplyError, _ProtocolError):
            await self._command(f"HELO {name}", 250)
            self._extensions = {}
            return
        extensions: dict[str, str] = {}
        for line in lines[1:]:
            key, _, value = line.partition(" ")
            extensions[key.upper()] = value
        self._extensions = extensions

    async def _authenticate(self) -> None:
        mechanism = _pick_auth(self._extensions)
        account = self._account
        if mechanism == "PLAIN":
            credentials = utf8_bytes("\x00" + account.username + "\x00" + account.password)
            code, _ = await self._exchange(f"AUTH PLAIN {base64.b64encode(credentials).decode('ascii')}")
            if code == 334:
                # PlainAuthenticator#doAuth 抛「PLAIN asked for more」：不发送空应答、不当作认证成功
                raise _AuthError(_PLAIN_CHALLENGE)
            if code != 235:
                raise _ReplyError(code)
            return
        answers = [account.username, account.password]
        code, _ = await self._exchange("AUTH LOGIN")
        while code == 334:
            if not answers:
                raise _AuthError(_LOGIN_EXTRA_REPLY)
            code, _ = await self._exchange(base64.b64encode(utf8_bytes(answers.pop(0))).decode("ascii"))
        if code != 235:
            raise _ReplyError(code)

    async def _data(self, data: bytes) -> None:
        assert self._writer is not None
        self._writer.write(_dot_stuff(data))
        await self._writer.drain()
        await self._expect(250)

    async def _command(self, line: str, expect: int) -> list[str]:
        code, lines = await self._exchange(line)
        _check_code(code, expect)
        return lines

    async def _exchange(self, line: str) -> tuple[int, list[str]]:
        assert self._writer is not None
        self._writer.write(utf8_bytes(line) + b"\r\n")
        await self._writer.drain()
        return await self._read_reply()

    async def _expect(self, expect: int) -> list[str]:
        code, lines = await self._read_reply()
        _check_code(code, expect)
        return lines

    async def _read_reply(self) -> tuple[int, list[str]]:
        """读一个（可能多行的）应答：每行是三位应答码加 `-`（未完）或空格/行尾（结束），各行应答码相同。"""
        assert self._reader is not None
        code = -1
        lines: list[str] = []
        while True:
            raw = await self._reader.readline()
            if not raw:
                raise _ClosedError
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            head = text[:3]
            if len(head) != 3 or not head.isascii() or not head.isdigit() or (len(text) > 3 and text[3] not in " -"):
                raise _ProtocolError
            if code not in (-1, int(head)):
                raise _ProtocolError
            code = int(head)
            lines.append(text[4:])
            if len(text) == 3 or text[3] == " ":
                return code, lines


def _check_code(code: int, expect: int) -> None:
    """Go textproto 的 expectCode：三位时精确匹配，两位时比较前两位。"""
    digits = len(str(expect))
    if code // 10 ** (3 - digits) != expect:
        raise _ReplyError(code)


def _default_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context
