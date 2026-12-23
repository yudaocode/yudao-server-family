"""邮件：Hutool 邮箱判定、收件人列、参数名与标题、邮件头折行、SMTP 投递（进程内的最小服务端）与后台发送的停机。

期望值同 Go 参照 `internal/system/mail` 的单元测试（Hutool 5.8.48 实跑样本、Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑的
SMTP 对话）。
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import email
import email.policy
import ipaddress
import socket
import ssl
from dataclasses import dataclass, field
from email.headerregistry import Address
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.framework.db import Database
from app.system.mail import repository, smtp
from app.system.mail.format import (
    MailSet,
    format_mail_title,
    is_email,
    parse_title_and_content_params,
    split_mails,
)
from app.system.mail.header import HEADER_LINE_LIMIT, address_list, address_text, subject_header
from app.system.mail.service import MailService, _Outgoing, smtp_account_of

FIXTURES = Path(__file__).parent / "fixtures"


def _unescape_probe(text: str) -> str:
    """还原探针输入：`\\uXXXX` 为一个 UTF-16 码元（样本里没有代理对）。"""
    out: list[str] = []
    index = 0
    while index < len(text):
        if text.startswith("\\u", index) and index + 6 <= len(text):
            out.append(chr(int(text[index + 2 : index + 6], 16)))
            index += 6
            continue
        out.append(text[index])
        index += 1
    return "".join(out)


def test_is_email_matches_hutool() -> None:
    """期望值来自 Hutool 5.8.48 Validator.isEmail 实跑（JDK 17，样本取自 Go 参照）。"""
    count = valid = 0
    mismatches: list[str] = []
    for line in (FIXTURES / "hutool_is_email.tsv").read_text(encoding="utf-8").splitlines():
        want, separator, raw = line.partition("\t")
        assert separator, line
        value = _unescape_probe(raw)
        if is_email(value) != (want == "true"):
            mismatches.append(f"{value!r}：Hutool 为 {want}")
        count += 1
        valid += want == "true"
    assert mismatches == []
    assert (count, valid) == (5039, 279)


def test_split_mails() -> None:
    assert split_mails(" a@b.c ,,\u3000x@y.z ,") == ["a@b.c", "x@y.z"]
    assert split_mails("") == []
    assert split_mails(None) is None
    # U+200C、U+180E 按 Hutool CharUtil.isBlankChar 去掉；U+0085、U+200B 不算空白
    edge = "\u200c\u180ea@b.c\u200c,\u0085p@q.r\u200b"
    assert split_mails(edge) == ["a@b.c", "\u0085p@q.r\u200b"]


def test_mail_set_keeps_first_valid_occurrence() -> None:
    mails = MailSet()
    mails.add("me@example.com")
    mails.add_all(["to@example.com", "me@example.com", "bad", None, "a@b", "to@example.com"])
    assert mails.items == ["me@example.com", "to@example.com"]
    mails.add(None)
    mails.add("")
    assert mails.items == ["me@example.com", "to@example.com"]


def test_parse_title_and_content_params() -> None:
    assert parse_title_and_content_params("{a}{b}{a}", "{c}{b}{c}{d}") == ["a", "b", "a", "c", "d"]


def test_format_mail_title() -> None:
    # 依次替换：&amp;lt; 先成 &lt; 再成 <；&nbsp; 为普通空格
    assert format_mail_title("&amp;lt;b&gt;&nbsp;&#39;&quot;", {}) == "<b> '\""
    assert format_mail_title("你好 {name} &amp;lt;", {"name": "张三"}) == "你好 张三 <"
    assert format_mail_title("", None) == ""


def test_header_folding_matches_java_mail() -> None:
    """期望值取自 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑的 DATA（Go 参照 long_headers、ascii_subject）。中文主题的
    编码字切分与 Java 不同（Java 按二分切分），只比较解码结果与行宽。"""
    to = [f"receiver-number-{i}@mail.example.org" for i in range(6)]
    assert address_list(len("To: "), to) == (
        "receiver-number-0@mail.example.org, receiver-number-1@mail.example.org,\r\n"
        "\treceiver-number-2@mail.example.org,\r\n\treceiver-number-3@mail.example.org,\r\n"
        "\treceiver-number-4@mail.example.org,\r\n\treceiver-number-5@mail.example.org"
    )
    cc = ["cc-a@example.org", "cc-receiver-with-long-name@sub.example.org"]
    assert address_list(len("Cc: "), cc) == "cc-a@example.org, cc-receiver-with-long-name@sub.example.org"
    assert (
        address_list(len("From: "), [address_text("芋道通知中心", "sender@example.com")])
        == "=?UTF-8?B?6IqL6YGT6YCa55+l5Lit5b+D?= <sender@example.com>"
    )
    long_ascii = "A very long plain ASCII subject line that goes on and on to exceed seventy six characters for folding"
    assert subject_header(long_ascii) == (
        "A very long plain ASCII subject line that goes on and on to exceed\r\n seventy six characters for folding"
    )
    assert address_text('a "b", c', "x@example.com") == '"a \\"b\\", c" <x@example.com>'
    subject = (
        "这是一封很长的中文主题，用来观察 MIME 编码后的折行方式，包含 ASCII words and 标点！还有更多的中文内容继续"
        "延长主题长度"
    )
    header = subject_header(subject)
    lines = ("Subject: " + header).split("\r\n")
    assert len(lines) >= 3
    for index, line in enumerate(lines):
        assert len(line) <= HEADER_LINE_LIMIT, line
        assert index == 0 or line.startswith(" "), line
    parsed = email.message_from_bytes(f"Subject: {header}\r\n\r\n".encode(), policy=email.policy.default)
    assert str(parsed["Subject"]) == subject


def test_new_message_id() -> None:
    for host, suffix in [
        ("mail-host.example", "@mail-host.example>"),
        ("", "@localhost>"),
        ("bad_host", "@localhost>"),
        ("主机", "@localhost>"),
        ("a" * 220, "@" + "a" * 220 + ">"),
        ("a" * 221, "@localhost>"),
    ]:
        message_id = smtp.new_message_id(host)
        assert message_id.startswith("<") and message_id.endswith(suffix), (host, message_id)
        assert len(message_id) <= smtp.MESSAGE_ID_LIMIT


def test_smtp_account_of_defaults() -> None:
    """Hutool MailAccount#defaultIfEmpty：用户名、主机按 StrUtil.isBlank 判空后回退到发件邮箱。"""
    row: dict[str, Any] = {
        "mail": "sender@example.com",
        "username": " \u3000",
        "password": "p",
        "host": "\u00a0",
        "port": 25,
        "ssl_enable": False,
        "starttls_enable": True,
        "timeout": 100,
    }
    got = smtp_account_of(cast(Any, row))
    assert (got.username, got.host, got.password, got.port, got.timeout_millis) == (
        "sender@example.com",
        "smtp.example.com",
        "p",
        25,
        100,
    )
    assert (got.ssl, got.starttls) == (False, True)
    row |= {"username": "u\u200b", "host": "mail.example.com"}
    got = smtp_account_of(cast(Any, row))
    assert (got.username, got.host) == ("u\u200b", "mail.example.com")
    # 端口 -1（固定版本的 Hutool、Angus Mail 实跑）：隐式 TLS 连 465，否则 25；其它越界值原样留给连接时报错
    for port, ssl_enable, want in ((-1, False, 25), (-1, True, 465), (-2, False, -2), (70000, True, 70000)):
        assert smtp_account_of(cast(Any, row | {"port": port, "ssl_enable": ssl_enable})).port == want


def _envelope(**overrides: Any) -> smtp.Envelope:
    values: dict[str, Any] = {
        "from_name": "芋道 测试",
        "from_addr": "from@example.com",
        "to": ["a@example.com", "b@example.com"],
        "cc": ["c@example.com"],
        "bcc": ["secret@example.com"],
        "subject": "标题 <b>&",
        "html": "<p>你好，" + "内容" * 50 + "</p>",
        "date": dt.datetime(2026, 12, 6, 10, 0, tzinfo=dt.UTC),
    }
    return smtp.Envelope(**(values | overrides))


def test_build_message_encodes_headers() -> None:
    data = smtp.build_message(_envelope(subject="a\r\nBcc: evil@example.com", from_name=""), "<id@example.com>")
    parsed = email.message_from_bytes(data, policy=email.policy.default)
    assert parsed["Bcc"] is None
    assert str(parsed["From"]) == "from@example.com"
    assert "=?UTF-8?B?" in data.decode().split("\r\nSubject: ", 1)[1].split("\r\n", 1)[0]
    assert parsed["Date"] == "Sun, 06 Dec 2026 10:00:00 +0000"


# ========== 进程内的最小 SMTP 服务端 ==========


@dataclass
class FakeServer:
    """按场景应答并记录收到的命令与邮件。"""

    ehlo: list[str] = field(default_factory=lambda: ["AUTH LOGIN PLAIN"])
    reject: dict[str, str] = field(default_factory=dict)  # 命令 → 应答（如 "RCPT" → "550 no such user"）
    stall: str = ""  # 收到以它开头的命令后不应答（模拟超时）
    plain_challenge: bool = False  # 对 AUTH PLAIN 再回 334，之后一律 535
    tls: ssl.SSLContext | None = None
    implicit: bool = False
    commands: list[str] = field(default_factory=list)
    data: str = ""
    auth: tuple[str, str] | None = None
    tls_used: bool = False
    server: asyncio.Server | None = None

    async def start(self) -> int:
        context = self.tls if self.implicit else None
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0, ssl=context)
        port: int = self.server.sockets[0].getsockname()[1]
        return port

    async def close(self) -> None:
        if self.server is not None:
            self.server.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.implicit:
            self.tls_used = True

        async def write(line: str) -> None:
            writer.write(line.encode() + b"\r\n")
            await writer.drain()

        async def read() -> str:
            return (await reader.readline()).decode().rstrip("\r\n")

        try:
            await write("220 fake ESMTP")
            while True:
                raw = await reader.readline()
                if not raw:
                    return
                line = raw.decode().rstrip("\r\n")
                self.commands.append(line)
                verb = line.split(" ", 1)[0].upper()
                if self.stall and line.upper().startswith(self.stall):
                    await asyncio.sleep(2)
                    return
                if verb in self.reject:
                    await write(self.reject[verb])
                    continue
                if verb == "EHLO":
                    lines = ["fake", *self.ehlo]
                    for index, item in enumerate(lines):
                        await write("250" + (" " if index == len(lines) - 1 else "-") + item)
                elif verb == "STARTTLS":
                    await write("220 ready")
                    assert self.tls is not None
                    await writer.start_tls(self.tls)
                    self.tls_used = True
                    self.ehlo = [item for item in self.ehlo if item != "STARTTLS"]
                elif verb == "AUTH":
                    fields = line.split()
                    if fields[1].upper() == "PLAIN":
                        if self.plain_challenge:
                            await write("334 bW9yZQ==")
                            self.commands.append(await read())
                            await write("535 rejected")
                            continue
                        parts = base64.b64decode(fields[2]).decode().split("\x00")
                        self.auth = (parts[1], parts[2])
                    else:
                        await write("334 VXNlcm5hbWU6")
                        user = base64.b64decode(await read()).decode()
                        await write("334 UGFzc3dvcmQ6")
                        self.auth = (user, base64.b64decode(await read()).decode())
                    await write("235 ok")
                elif verb in ("MAIL", "RCPT", "RSET", "NOOP"):
                    await write("250 ok")
                elif verb == "DATA":
                    await write("354 go")
                    chunks: list[str] = []
                    while True:
                        chunk = (await reader.readline()).decode()
                        if chunk in (".\r\n", ""):
                            break
                        chunks.append(chunk)
                    self.data = "".join(chunks)
                    await write("250 queued")
                elif verb == "QUIT":
                    await write("221 bye")
                    return
                else:
                    await write("502 unknown")
        except (ConnectionError, ssl.SSLError):
            return
        finally:
            writer.close()


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """为 127.0.0.1 与 localhost 签一张自签名证书，返回服务端配置与信任它的客户端配置。"""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fake smtp")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(hours=1))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    directory = tmp_path_factory.mktemp("smtp-tls")
    cert_file, key_file = directory / "cert.pem", directory / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert_file, key_file)
    client = ssl.create_default_context(cafile=str(cert_file))
    return server, client


def _account(port: int, **overrides: Any) -> smtp.SmtpAccount:
    values: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": port,
        "username": "u",
        "password": "p",
        "timeout_millis": 2000,
    }
    return smtp.SmtpAccount(**(values | overrides))


async def test_send_plain_with_login_auth() -> None:
    server = FakeServer()
    port = await server.start()
    try:
        message_id = await smtp.send(smtp.SmtpOptions(local_name="test"), _account(port, password="p@ss"), _envelope())
    finally:
        await server.close()
    assert message_id.startswith("<") and message_id.endswith("@test>")
    assert server.auth == ("u", "p@ss") and not server.tls_used
    assert [c for c in server.commands if c.startswith("RCPT TO:")] == [
        "RCPT TO:<a@example.com>",
        "RCPT TO:<b@example.com>",
        "RCPT TO:<c@example.com>",
        "RCPT TO:<secret@example.com>",
    ]
    assert server.commands[0] == "EHLO test"
    assert "MAIL FROM:<from@example.com>" in server.commands
    assert server.commands[-1] == "QUIT"
    message = email.message_from_string(server.data, policy=email.policy.default)
    assert str(message["Subject"]) == "标题 <b>&"
    sender = cast(Address, message["From"].addresses[0])
    assert (sender.display_name, sender.addr_spec) == ("芋道 测试", "from@example.com")
    assert str(message["To"]) == "a@example.com, b@example.com"
    assert str(message["Cc"]) == "c@example.com"
    assert message["Bcc"] is None and "secret@" not in server.data
    assert message["Message-ID"] == message_id
    part = next(p for p in message.walk() if p.get_content_type() == "text/html")
    assert "\r\nContent-Type: text/html; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n" in server.data
    assert part.get_content() == _envelope().html


@pytest.mark.parametrize(
    ("ehlo", "want", "error"),
    [
        (["AUTH PLAIN"], "AUTH PLAIN", None),
        (["AUTH=LOGIN", "AUTH CRAM-MD5 LOGIN"], "AUTH LOGIN", None),
        (["SIZE 100"], None, None),  # 没有 AUTH 扩展：不认证
        (["AUTH CRAM-MD5"], None, "SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证"),
        # Angus Mail 2.0.5 实跑：同时声明 AUTH 时 AUTH=LOGIN 让 LOGIN 优先于 PLAIN；只声明 AUTH=LOGIN 时认证失败、不投递
        (["AUTH PLAIN", "AUTH=LOGIN"], "AUTH LOGIN", None),
        (["AUTH=LOGIN"], None, "SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证"),
    ],
)
async def test_send_auth_mechanisms(ehlo: list[str], want: str | None, error: str | None) -> None:
    server = FakeServer(ehlo=ehlo)
    port = await server.start()
    try:
        if error is None:
            await smtp.send(smtp.SmtpOptions(), _account(port), _envelope())
        else:
            with pytest.raises(smtp.SendError) as raised:
                await smtp.send(smtp.SmtpOptions(), _account(port), _envelope())
            assert str(raised.value) == error
    finally:
        await server.close()
    auth = [" ".join(c.split()[:2]) for c in server.commands if c.startswith("AUTH")]
    assert auth == ([want] if want else [])
    assert any(c.startswith("MAIL") for c in server.commands) == (error is None)


async def test_send_plain_challenge_aborts() -> None:
    """PLAIN 收到额外的 334 时终止认证、不投递（Java PlainAuthenticator#doAuth 抛「PLAIN asked for more」）。"""
    server = FakeServer(ehlo=["AUTH PLAIN"], plain_challenge=True)
    port = await server.start()
    try:
        with pytest.raises(smtp.SendError) as raised:
            await smtp.send(smtp.SmtpOptions(), _account(port), _envelope())
    finally:
        await server.close()
    assert str(raised.value) == "SMTP 认证失败：服务器对 PLAIN 认证要求继续应答"
    assert not any(c.startswith("MAIL") or c == "" for c in server.commands)


async def test_send_cancel_and_quit() -> None:
    """取消时立即关闭连接；QUIT 不应答时按较短的时限收尾，结果仍是成功。"""
    server = FakeServer(stall="DATA")
    port = await server.start()
    loop = asyncio.get_running_loop()
    try:
        task = asyncio.create_task(smtp.send(smtp.SmtpOptions(), _account(port, timeout_millis=5000), _envelope()))
        await asyncio.sleep(0.1)
        start = loop.time()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert loop.time() - start < 1
    finally:
        await server.close()
    quit_server = FakeServer(stall="QUIT")
    port = await quit_server.start()
    try:
        start = loop.time()
        await smtp.send(smtp.SmtpOptions(), _account(port, timeout_millis=300), _envelope())
        assert loop.time() - start < 1
    finally:
        await quit_server.close()


async def test_send_starttls_and_implicit_tls(certificate: tuple[ssl.SSLContext, ssl.SSLContext]) -> None:
    server_context, client_context = certificate
    options = smtp.SmtpOptions(ssl_context=client_context)
    starttls = FakeServer(tls=server_context, ehlo=["STARTTLS", "AUTH PLAIN"])
    port = await starttls.start()
    try:
        await smtp.send(options, _account(port, starttls=True, timeout_millis=3000), _envelope())
    finally:
        await starttls.close()
    assert starttls.tls_used and starttls.auth == ("u", "p")
    # 没开 starttlsEnable：服务端支持也不升级
    plain = FakeServer(tls=server_context, ehlo=["STARTTLS", "AUTH PLAIN"])
    port = await plain.start()
    try:
        await smtp.send(options, _account(port, timeout_millis=3000), _envelope())
    finally:
        await plain.close()
    assert not plain.tls_used
    implicit = FakeServer(tls=server_context, implicit=True)
    port = await implicit.start()
    try:
        await smtp.send(options, _account(port, ssl=True, timeout_millis=3000), _envelope())
        assert implicit.tls_used
        # 不信任的证书：连接阶段失败
        with pytest.raises(smtp.SendError) as raised:
            await smtp.send(smtp.SmtpOptions(), _account(port, ssl=True, timeout_millis=3000), _envelope())
        assert str(raised.value) == "SMTP 连接失败：服务器证书校验失败"
    finally:
        await implicit.close()


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


@pytest.mark.parametrize(
    ("server", "want"),
    [
        (None, "SMTP 连接失败：服务器拒绝连接"),
        (FakeServer(reject={"AUTH": "535 bad credentials"}), "SMTP 认证失败：服务器永久拒绝，应答码 535"),
        (FakeServer(reject={"RCPT": "550 no such user"}), "SMTP 投递失败：服务器永久拒绝，应答码 550"),
        (FakeServer(reject={"MAIL": "451 try later"}), "SMTP 投递失败：服务器暂时拒绝，应答码 451"),
        (FakeServer(reject={"EHLO": "hello", "HELO": "hello"}), "SMTP 连接失败：服务器应答无法解析"),
        (FakeServer(stall="DATA"), "SMTP 投递超时（500 毫秒）"),
    ],
    ids=["拒绝连接", "认证被拒", "收件人被拒", "暂时拒绝", "应答无法解析", "DATA 超时"],
)
async def test_send_failures(server: FakeServer | None, want: str) -> None:
    port = _closed_port() if server is None else await server.start()
    try:
        with pytest.raises(smtp.SendError) as raised:
            await smtp.send(smtp.SmtpOptions(), _account(port, timeout_millis=500), _envelope())
    finally:
        if server is not None:
            await server.close()
    assert str(raised.value) == want


@pytest.mark.parametrize(
    ("host", "port", "want"),
    [
        ("127.0.0.1", 70000, "无法连接服务器"),
        ("127.0.0.1", -2, "无法连接服务器"),
        ("localhost", 65536, "无法连接服务器"),
        ("a..b", 25, "无法解析服务器地址"),
    ],
)
async def test_unusable_address_writes_failure(
    host: str, port: int, want: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """端口越界、主机名不合法时邮件日志写 FAILURE（Java doSendMail 捕获 IllegalArgumentException 等全部异常），不停在
    INIT。"""
    account = {
        "mail": "a@example.com",
        "username": "u",
        "password": "p",
        "host": host,
        "port": port,
        "ssl_enable": False,
        "starttls_enable": False,
        "timeout": 2000,
    }
    monkeypatch.setattr(MailService, "get_mail_account", AsyncMock(return_value=account))
    write = AsyncMock()
    monkeypatch.setattr(MailService, "_write_result", write)
    service = MailService(cast(Database, None))
    service._events.publish(_Outgoing(7, 5, 1, None, "t", "c", ["to@example.com"], [], []))
    assert await service.drain(5)
    write.assert_awaited_once_with(7, 5, {"send_status": 20, "send_exception": f"SMTP 连接失败：{want}"})


async def test_mail_event_only_after_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    database = MagicMock(spec=Database)
    session = MagicMock()
    database.session.return_value.__aenter__.return_value = session
    transaction = session.begin.return_value
    template = dict(id=7, code="tpl", account_id=1, params="[]", title="t", content="c", nickname=None, status=0)
    monkeypatch.setattr(repository, "select_template_by_code", AsyncMock(return_value=template))
    monkeypatch.setattr(repository, "select_account_by_id", AsyncMock(return_value={"id": 1, "mail": "a@example.com"}))
    monkeypatch.setattr(repository, "insert_log", AsyncMock(return_value=5))
    consume = AsyncMock()
    monkeypatch.setattr(MailService, "_do_send_mail", consume)
    service = MailService(database)

    async def send() -> int:
        return await service.send_single_mail(
            9,
            to_mails=["to@example.com"],
            cc_mails=[],
            bcc_mails=[],
            user_id=None,
            user_type=None,
            lookup=None,
            template_code="tpl",
            template_params={},
        )

    assert await send() == 5
    assert await service.drain(1)
    consume.assert_awaited_once()
    message = consume.await_args.args[0]
    assert (message.operator, message.log_id, message.to) == (9, 5, ["to@example.com"])
    template["status"] = 1
    assert await send() == 5
    template["status"] = 0
    transaction.__aexit__.side_effect = RuntimeError("commit failed")
    with pytest.raises(RuntimeError, match="commit failed"):
        await send()
    assert await service.drain(1)
    consume.assert_awaited_once()


async def test_background_send_survives_errors_and_stops(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """后台发送异常不影响服务，停止服务时取消仍在进行的发送。"""
    cancelled = asyncio.Event()

    async def consume(_service: MailService, message: _Outgoing) -> None:
        if message.log_id == 1:
            raise RuntimeError(message.content)
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(MailService, "_do_send_mail", consume)
    service = MailService(cast(Database, None))
    service._events.publish(_Outgoing(None, 1, 1, None, "t", "secret-body", [], [], []))
    assert await service.drain(1)
    assert "RuntimeError" in caplog.text
    assert "secret-body" not in caplog.text
    service._events.publish(_Outgoing(None, 2, 1, None, "t", "c", [], [], []))
    loop = asyncio.get_running_loop()
    start = loop.time()
    assert not await service.drain(0.2)
    assert cancelled.is_set()
    assert loop.time() - start < 2
