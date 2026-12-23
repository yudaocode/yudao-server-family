"""SFTP 存储器，对应 Java SftpFileClient（hutool Sftp，底层 JSch）。用 paramiko，是阻塞调用，调用方放进线程池。

每次操作新建一条 SSH 连接与 SFTP 子系统（连接、认证、操作、关闭），不复用：每次请求本来就按库里的配置新建客户端，
配置改动立即生效，没有失效连接要处理，代价是每次多一次握手与认证。

- 只支持密码认证（服务器只开 keyboard-interactive 时，所有提问都回答密码，JSch 的 UserInfo 同样处理）；
- 不校验服务器的主机密钥（与 Java 一致：hutool 的 JschUtil 把 StrictHostKeyChecking 设为 no；中间人可以冒充服务器，
  python/AGENTS.md 第 13 节）；
- TCP 连接 3 秒，SSH 握手、认证与之后的每次读写各 10 秒（SftpFileClient#CONNECTION_TIMEOUT、SO_TIMEOUT）；
- 上传先逐级创建父目录，再按文件名写入，同名文件截断后覆盖；
- 文件不存在时下载与删除都抛出（JSch 的 get、rm 抛 SftpException，Java 包成 JschRuntimeException，不返回 null）；
  删除目录同样抛出。
"""

from __future__ import annotations

import contextlib
import io
import socket
import stat
from dataclasses import dataclass
from typing import Any, BinaryIO

import paramiko

from app.infra.file.client.clients import format_file_url
from app.infra.file.client.config import ClientConfig
from app.infra.file.client.remote import CHUNK, CONNECT_TIMEOUT, IO_TIMEOUT, remote_path, split_dirs


class SftpOperationError(RuntimeError):
    """SFTP 操作失败（hutool、JSch 的异常）。"""


class _Session:
    """一条已认证的 SSH 连接与其上的 SFTP 子系统，关闭时依次释放。"""

    def __init__(self, transport: paramiko.Transport, sftp: paramiko.SFTPClient) -> None:
        self.transport = transport
        self.sftp = sftp

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.sftp.close()
        with contextlib.suppress(Exception):
            self.transport.close()


def _authenticate(transport: paramiko.Transport, username: str, password: str) -> None:
    """密码认证；服务器不接受密码、只开 keyboard-interactive 时，所有提问都回答密码。"""
    try:
        transport.auth_password(username, password)
        return
    except paramiko.BadAuthenticationType as error:
        if "keyboard-interactive" not in error.allowed_types:
            raise

    def answer(_title: str, _instructions: str, prompts: list[tuple[str, bool]]) -> list[str]:
        return [password] * len(prompts)

    transport.auth_interactive(username, answer)


class _SftpStream(io.RawIOBase):
    """下载流：读远程文件；关闭时释放文件、SFTP 子系统与 SSH 连接（由 close_with 登记）。"""

    def __init__(self, file: paramiko.SFTPFile) -> None:
        super().__init__()
        self._file = file
        self._session: _Session | None = None

    def close_with(self, session: _Session) -> None:
        self._session = session

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        data = self._file.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)

    def close(self) -> None:
        if self.closed:
            return
        try:
            with contextlib.suppress(Exception):
                self._file.close()
            if self._session is not None:
                self._session.close()
        finally:
            super().close()


@dataclass(frozen=True, slots=True)
class SftpClient:
    config_id: int
    base_path: str
    domain: str
    host: str
    port: int
    username: str
    password: str

    def _connect(self) -> _Session:
        """连接并用密码认证。主机密钥不校验（Transport 只在调用方取远端密钥比对时才校验）。"""
        sock = socket.create_connection((self.host, self.port), timeout=CONNECT_TIMEOUT)
        transport: paramiko.Transport | None = None
        try:
            sock.settimeout(IO_TIMEOUT)
            transport = paramiko.Transport(sock)
            transport.banner_timeout = IO_TIMEOUT
            transport.auth_timeout = IO_TIMEOUT
            transport.start_client(timeout=IO_TIMEOUT)
            _authenticate(transport, self.username, self.password)
            sftp = paramiko.SFTPClient.from_transport(transport)
            if sftp is None:
                raise SftpOperationError("无法打开 SFTP 子系统")
            channel = sftp.get_channel()
            if channel is not None:
                channel.settimeout(IO_TIMEOUT)
        except BaseException:
            if transport is not None:
                transport.close()
            sock.close()
            raise
        return _Session(transport, sftp)

    def check(self) -> None:
        """SftpFileClient#doInit：Java 构造客户端时就连接并认证，连不上时构造失败。"""
        self._connect().close()

    def upload(self, source: BinaryIO, path: str) -> str:
        """SftpFileClient#upload：先创建父目录，再写入，同名文件截断后覆盖。返回访问 URL。"""
        file_path, directory, _ = remote_path(self.base_path, path)
        session = self._connect()
        try:
            _make_dirs(session.sftp, directory)
            with session.sftp.open(file_path, "wb") as target:
                while chunk := source.read(CHUNK):
                    target.write(chunk)
        finally:
            session.close()
        return format_file_url(self.domain, self.config_id, path)

    def delete(self, path: str) -> None:
        """SftpFileClient#delete（hutool Sftp#delFile 即 ChannelSftp#rm）：文件不存在或是目录时抛出。"""
        file_path, _, _ = remote_path(self.base_path, path)
        session = self._connect()
        try:
            info = session.sftp.stat(file_path)
            if stat.S_ISDIR(info.st_mode or 0):
                raise SftpOperationError(f"删除文件 ({file_path}) 失败：是目录")
            session.sftp.remove(file_path)
        finally:
            session.close()

    def open(self, path: str) -> BinaryIO:
        """SftpFileClient#getStream：文件不存在或是目录时抛出（不返回 None）。流读完（或提前关闭）时断开连接，调用方负责
        关闭。"""
        file_path, _, _ = remote_path(self.base_path, path)
        session = self._connect()
        try:
            info = session.sftp.stat(file_path)
            if stat.S_ISDIR(info.st_mode or 0):
                raise SftpOperationError(f"读取文件 ({file_path}) 失败：是目录")
            file = session.sftp.open(file_path, "rb")
        except BaseException:
            session.close()
            raise
        stream = _SftpStream(file)
        stream.close_with(session)
        return io.BufferedReader(stream, CHUNK)


def _make_dirs(sftp: paramiko.SFTPClient, directory: str) -> None:
    """hutool Sftp#mkDirs：绝对路径从根目录起，逐级进入，不存在就创建；创建失败（例如并发上传已经建好）不单独
    报错，以随后能否看到该目录为准。相对路径按登录目录。"""
    parts = split_dirs(directory)
    current = "/" if parts and parts[0] == "" else ""
    for part in parts:
        if part == "":
            continue
        current = current + part if current in ("", "/") else current + "/" + part
        try:
            if stat.S_ISDIR(sftp.stat(current).st_mode or 0):
                continue
        except FileNotFoundError:
            pass
        try:
            sftp.mkdir(current)
        except OSError:
            if not stat.S_ISDIR(sftp.stat(current).st_mode or 0):
                raise


def new_sftp_client(config_id: int, config: ClientConfig) -> SftpClient:
    port = config.values.get("port")
    return SftpClient(
        config_id=config_id,
        base_path=config.text("basePath"),
        domain=config.text("domain"),
        host=config.text("host"),
        port=port if isinstance(port, int) else 0,
        username=config.text("username"),
        password=config.text("password"),
    )
