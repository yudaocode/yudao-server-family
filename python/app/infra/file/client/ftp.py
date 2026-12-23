"""FTP 存储器，对应 Java FtpFileClient（hutool Ftp，底层 commons-net）。用标准库 ftplib，是阻塞调用，调用方放进线程池。

每次操作新建一条连接（连接、登录、操作、QUIT），不复用：FTP 的控制连接一次只能处理一条命令，数据传输期间还占着
控制连接的应答，不是并发安全的；Java 的共享连接要靠 synchronized 与 reconnectIfTimeout，这里每次请求本来就按库里的
配置新建客户端，配置改动立即生效，也没有失效连接要处理，代价是每次多一次 TCP 与登录往返。

- 被动模式（Passive）：ftplib 默认不信任 PASV 应答里的 IPv4 地址，数据连接连控制连接的对端地址（同 commons-net 在
  应答是内网地址时的做法，容器、NAT 后面的服务器都能用）；主动模式（Active）用 PORT，地址取控制连接的本地地址，
  服务器要能连回来；
- 连接 3 秒、每次读写 10 秒（FtpFileClient#CONNECTION_TIMEOUT、SO_TIMEOUT）；
- 上传按 hutool Ftp#mkDirs 逐级进入目录、进不去就创建；同时有人建同一级目录时 MKD 会被拒（550），以随后能否进入为准；
- 下载时目录或文件不存在（应答 550）返回 None，其它失败抛出；删除时目录进不去抛出，DELE 被服务器拒绝（含文件不存在）
  不报错（hutool deleteFile 只返回 false）。
"""

from __future__ import annotations

import contextlib
import ftplib
import io
import socket
from dataclasses import dataclass
from typing import Any, BinaryIO

from app.infra.file.client.clients import format_file_url
from app.infra.file.client.config import ClientConfig
from app.infra.file.client.remote import CHUNK, CONNECT_TIMEOUT, IO_TIMEOUT, RemoteConfigError, remote_path, split_dirs

# FTPReply.FILE_UNAVAILABLE：文件或目录不存在、不可用
_FILE_UNAVAILABLE = "550"


class FtpOperationError(RuntimeError):
    """FTP 操作失败（hutool FtpException）。"""


def _quit(ftp: ftplib.FTP) -> None:
    """QUIT 后断开；服务器不应答或已断开时直接关闭。"""
    try:
        ftp.quit()
    except (ftplib.Error, OSError, EOFError):
        ftp.close()


def _change_dir(ftp: ftplib.FTP, directory: str) -> None:
    """进入目录；空串（相对登录目录）不动。"""
    if directory:
        ftp.cwd(directory)


def _make_dirs(ftp: ftplib.FTP, directory: str) -> None:
    """hutool Ftp#mkDirs 之后 cd：绝对路径先进入根目录，逐级进入，进不去就创建后再进入；创建失败（例如并发上传已经建好）
    不单独报错，以随后能否进入为准。结束时当前目录就是 directory。"""
    parts = split_dirs(directory)
    if parts and parts[0] == "":
        ftp.cwd("/")
    for part in parts:
        if part == "":
            continue
        try:
            ftp.cwd(part)
            continue
        except ftplib.error_perm:
            pass
        with contextlib.suppress(ftplib.error_perm):
            ftp.mkd(part)
        ftp.cwd(part)


class _FtpStream(io.RawIOBase):
    """下载流：读数据连接；关闭时结束传输、读掉服务器的收尾应答，再退出登录、断开控制连接。"""

    def __init__(self, ftp: ftplib.FTP, data: socket.socket) -> None:
        super().__init__()
        self._ftp = ftp
        self._data: socket.socket | None = data

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        if self._data is None:
            return 0
        return self._data.recv_into(buffer)

    def close(self) -> None:
        if self.closed:
            return
        try:
            if self._data is not None:
                self._data.close()
                self._data = None
                # 没读完就关闭时服务器可能回 426，Java 的 completePendingCommand 结果同样不检查，只关心资源释放
                with contextlib.suppress(ftplib.Error, OSError, EOFError):
                    self._ftp.voidresp()
            _quit(self._ftp)
        finally:
            super().close()


@dataclass(frozen=True, slots=True)
class FtpClient:
    config_id: int
    base_path: str
    domain: str
    host: str
    port: int
    username: str
    password: str
    active: bool

    def _connect(self) -> ftplib.FTP:
        """连接并登录，控制连接按 UTF-8，传输按二进制（STOR、RETR 前设置）。连接 3 秒，连上后每次读写 10 秒。"""
        ftp = ftplib.FTP(encoding="utf-8")
        try:
            ftp.connect(self.host, self.port, timeout=CONNECT_TIMEOUT)
            # 数据连接取 ftp.timeout，控制连接取套接字自己的超时
            ftp.timeout = IO_TIMEOUT
            if ftp.sock is not None:
                ftp.sock.settimeout(IO_TIMEOUT)
            ftp.login(self.username, self.password)
            ftp.set_pasv(not self.active)
        except BaseException:
            ftp.close()
            raise
        return ftp

    def check(self) -> None:
        """FtpFileClient#doInit：Java 构造客户端时就连接并登录，连不上时构造失败。"""
        _quit(self._connect())

    def upload(self, source: BinaryIO, path: str) -> str:
        """FtpFileClient#upload：逐级进入目录（不存在则创建），再按文件名写入，同名文件覆盖。返回访问 URL。"""
        _, directory, name = remote_path(self.base_path, path)
        ftp = self._connect()
        try:
            _make_dirs(ftp, directory)
            ftp.storbinary("STOR " + name, source, CHUNK)
        finally:
            _quit(ftp)
        return format_file_url(self.domain, self.config_id, path)

    def delete(self, path: str) -> None:
        """FtpFileClient#delete（hutool Ftp#delFile）：进入文件所在目录，进不去时抛出；DELE 被服务器拒绝（含文件不存在）
        不报错，只有连接类错误才抛出。"""
        file_path, directory, name = remote_path(self.base_path, path)
        ftp = self._connect()
        try:
            try:
                _change_dir(ftp, directory)
            except ftplib.Error as error:
                raise FtpOperationError(f"切换到目录 ({directory}) 删除文件 ({file_path}) 失败") from error
            with contextlib.suppress(ftplib.error_perm, ftplib.error_temp, ftplib.error_reply):
                ftp.delete(name)
        finally:
            _quit(ftp)

    def open(self, path: str) -> BinaryIO | None:
        """FtpFileClient#getStream：目录或文件不存在（应答 550）返回 None，其它失败抛出。流读完（或提前关闭）时结束
        传输并断开连接，调用方负责关闭。"""
        file_path, directory, name = remote_path(self.base_path, path)
        ftp = self._connect()
        try:
            try:
                _change_dir(ftp, directory)
            except ftplib.error_perm as error:
                if str(error).startswith(_FILE_UNAVAILABLE):
                    _quit(ftp)
                    return None
                raise FtpOperationError(f"切换到目录 ({directory}) 失败") from error
            ftp.voidcmd("TYPE I")
            try:
                data = ftp.transfercmd("RETR " + name)
            except ftplib.error_perm as error:
                if str(error).startswith(_FILE_UNAVAILABLE):
                    _quit(ftp)
                    return None
                raise FtpOperationError(f"读取文件 ({file_path}) 失败") from error
        except BaseException:
            ftp.close()
            raise
        return io.BufferedReader(_FtpStream(ftp, data), CHUNK)


def new_ftp_client(config_id: int, config: ClientConfig) -> FtpClient:
    """FtpFileClient#doInit：连接模式按 hutool FtpMode.valueOf 精确匹配 Active、Passive（区分大小写），其它值报错。"""
    mode = config.text("mode")
    if mode not in ("Active", "Passive"):
        raise RemoteConfigError(f"No enum constant cn.hutool.extra.ftp.FtpMode.{mode}")
    port = config.values.get("port")
    return FtpClient(
        config_id=config_id,
        base_path=config.text("basePath"),
        domain=config.text("domain"),
        host=config.text("host"),
        port=port if isinstance(port, int) else 0,
        username=config.text("username"),
        password=config.text("password"),
        active=mode == "Active",
    )
