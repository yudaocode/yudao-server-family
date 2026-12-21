"""FTP、SFTP 存储器：远程路径、目录创建、不存在时的处理（进程内替身，真实服务器见 HTTP E2E）。"""

from __future__ import annotations

import errno
import ftplib
import io
import posixpath
import socket
import stat
import threading
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from app.infra.enums import FILE_STORAGE_FTP, FILE_STORAGE_SFTP
from app.infra.file.client import ClientConfig, class_of_storage
from app.infra.file.client.ftp import FtpClient, FtpOperationError, new_ftp_client
from app.infra.file.client.remote import RemoteConfigError, remote_path, split_dirs
from app.infra.file.client.sftp import SftpClient, SftpOperationError, _Session, new_sftp_client


def test_remote_path() -> None:
    assert remote_path("/base", "a/b/c.png") == ("/base/a/b/c.png", "/base/a/b/", "c.png")
    assert remote_path("rel", "c.png") == ("rel/c.png", "rel/", "c.png")
    assert remote_path("/中文 dir", "x y.png") == ("/中文 dir/x y.png", "/中文 dir/", "x y.png")


@pytest.mark.parametrize(
    ("directory", "expected"),
    [
        ("/a/b/", ["", "a", "b"]),
        ("a//b\\c/", ["a", "b", "c"]),
        ("/", []),
        ("", [""]),
        ("a", ["a"]),
        ("  /a/b/  ", ["", "a", "b"]),
    ],
)
def test_split_dirs(directory: str, expected: list[str]) -> None:
    assert split_dirs(directory) == expected


def config_of(storage: int, **values: Any) -> ClientConfig:
    config_class = class_of_storage(storage)
    assert config_class is not None
    base = {
        "basePath": "/base",
        "domain": "http://h",
        "host": "127.0.0.1",
        "port": 21,
        "username": "u",
        "password": "p",
        "mode": "Passive",
    }
    return ClientConfig(config_class, {**base, **values})


@pytest.mark.parametrize("mode", ["Bogus", "passive", "PASSIVE", "active", ""])
def test_ftp_mode_must_match_hutool_enum(mode: str) -> None:
    with pytest.raises(RemoteConfigError):
        new_ftp_client(1, config_of(FILE_STORAGE_FTP, mode=mode))
    assert new_ftp_client(1, config_of(FILE_STORAGE_FTP, mode="Active")).active is True
    assert new_ftp_client(1, config_of(FILE_STORAGE_FTP, mode="Passive")).active is False


# ---------- FTP ----------


class FakeFtp:
    """内存里的 FTP 服务器：目录集合与文件字典，应答码同 vsftpd。"""

    def __init__(self, login_dir: str = "/home") -> None:
        self.dirs = {"/", login_dir}
        self.files: dict[str, bytes] = {}
        self.cwd_path = login_dir
        self.mkd_calls: list[str] = []
        self.closed = False
        self.race_dir: str | None = None

    def _resolve(self, name: str) -> str:
        return posixpath.normpath(name if name.startswith("/") else posixpath.join(self.cwd_path, name))

    def cwd(self, name: str) -> None:
        path = self._resolve(name)
        if path not in self.dirs:
            raise ftplib.error_perm("550 Failed to change directory.")
        self.cwd_path = path

    def mkd(self, name: str) -> str:
        self.mkd_calls.append(name)
        path = self._resolve(name)
        if self.race_dir == path:
            # 别的连接抢先建好：本次 MKD 被拒
            self.dirs.add(path)
            raise ftplib.error_perm("550 Create directory operation failed.")
        if path in self.dirs or posixpath.dirname(path) not in self.dirs:
            raise ftplib.error_perm("550 Create directory operation failed.")
        self.dirs.add(path)
        return path

    def storbinary(self, command: str, source: Any, blocksize: int) -> str:
        assert command.startswith("STOR ")
        self.files[self._resolve(command[5:])] = source.read()
        return "226"

    def delete(self, name: str) -> str:
        path = self._resolve(name)
        if path not in self.files:
            raise ftplib.error_perm("550 Delete operation failed.")
        del self.files[path]
        return "250"

    def voidcmd(self, command: str) -> str:
        return "200"

    def transfercmd(self, command: str) -> socket.socket:
        assert command.startswith("RETR ")
        path = self._resolve(command[5:])
        if path not in self.files:
            raise ftplib.error_perm("550 Failed to open file.")
        reader, writer = socket.socketpair()

        def feed() -> None:
            with writer:
                try:
                    writer.sendall(self.files[path])
                except OSError:
                    # 读的一方提前关闭
                    pass

        threading.Thread(target=feed, daemon=True).start()
        return reader

    def voidresp(self) -> str:
        return "226"

    def quit(self) -> str:
        self.closed = True
        return "221"

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeFtp]:
    fake = FakeFtp()
    monkeypatch.setattr(FtpClient, "_connect", lambda self: fake)
    yield fake
    assert fake.closed


def ftp_client(base_path: str = "/base") -> FtpClient:
    return new_ftp_client(3, config_of(FILE_STORAGE_FTP, basePath=base_path))


def test_ftp_upload_creates_directories_and_overwrites(server: FakeFtp) -> None:
    client = ftp_client("/srv/e2e")
    url = client.upload(io.BytesIO(b"v1"), "dir/20260102/中文 a.png")
    assert url == "http://h/admin-api/infra/file/3/get/dir/20260102/%E4%B8%AD%E6%96%87%20a.png"
    assert server.files == {"/srv/e2e/dir/20260102/中文 a.png": b"v1"}
    assert server.mkd_calls == ["srv", "e2e", "dir", "20260102"]
    client.upload(io.BytesIO(b"v2"), "dir/20260102/中文 a.png")
    assert server.files == {"/srv/e2e/dir/20260102/中文 a.png": b"v2"}
    # 目录已存在时不再创建
    assert server.mkd_calls == ["srv", "e2e", "dir", "20260102"]


def test_ftp_relative_base_path_is_relative_to_login_directory(server: FakeFtp) -> None:
    ftp_client("rel").upload(io.BytesIO(b"x"), "a.png")
    assert server.files == {"/home/rel/a.png": b"x"}


def test_ftp_concurrent_mkd_refusal_is_checked_by_cwd(server: FakeFtp) -> None:
    server.race_dir = "/srv"
    ftp_client("/srv").upload(io.BytesIO(b"x"), "a.png")
    assert server.files == {"/srv/a.png": b"x"}


def test_ftp_upload_fails_when_directory_cannot_be_created(server: FakeFtp, monkeypatch: pytest.MonkeyPatch) -> None:
    # MKD 被拒又没有别人建好：随后的 CWD 仍失败，抛出
    def refuse(name: str) -> str:
        raise ftplib.error_perm("550 Create directory operation failed.")

    monkeypatch.setattr(server, "mkd", refuse)
    with pytest.raises(ftplib.error_perm):
        ftp_client("/x/y").upload(io.BytesIO(b"x"), "a.png")


def test_ftp_delete(server: FakeFtp) -> None:
    client = ftp_client("/srv")
    client.upload(io.BytesIO(b"x"), "a/b.png")
    client.delete("a/b.png")
    assert server.files == {}
    # DELE 被服务器拒绝（文件不存在）不报错（hutool deleteFile 只返回 false）
    client.delete("a/b.png")
    # 目录进不去时抛出
    with pytest.raises(FtpOperationError):
        client.delete("none/b.png")


def test_ftp_open(server: FakeFtp) -> None:
    client = ftp_client("/srv")
    client.upload(io.BytesIO(b"hello" * 50000), "a/b.png")
    stream = client.open("a/b.png")
    assert stream is not None
    with stream:
        assert stream.read(7) == b"hellohe"
        assert stream.read() == (b"hello" * 50000)[7:]
    # 目录或文件不存在（550）返回 None，下载按 404
    assert client.open("a/none.png") is None
    assert client.open("none/b.png") is None


def test_ftp_open_other_failure_raises(server: FakeFtp, monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(name: str) -> None:
        raise ftplib.error_perm("530 Permission denied.")

    monkeypatch.setattr(server, "cwd", deny)
    with pytest.raises(FtpOperationError):
        ftp_client("/srv").open("a/b.png")


# ---------- SFTP ----------


class FakeSftp:
    """内存里的 SFTP 子系统：路径都是绝对路径或相对登录目录。"""

    def __init__(self) -> None:
        self.dirs = {"/", "/upload"}
        self.files: dict[str, bytes] = {}
        self.closed = False

    def _abs(self, path: str) -> str:
        return posixpath.normpath(path if path.startswith("/") else "/upload/" + path)

    def stat(self, path: str) -> SimpleNamespace:
        full = self._abs(path)
        if full in self.dirs:
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o755)
        if full in self.files:
            return SimpleNamespace(st_mode=stat.S_IFREG | 0o644)
        raise FileNotFoundError(errno.ENOENT, "No such file")

    def mkdir(self, path: str) -> None:
        full = self._abs(path)
        if full in self.dirs or posixpath.dirname(full) not in self.dirs:
            raise OSError(errno.EIO, "Failure")
        self.dirs.add(full)

    def open(self, path: str, mode: str) -> Any:
        full = self._abs(path)
        if mode == "wb":
            files = self.files

            class Writer(io.BytesIO):
                def close(self) -> None:
                    files[full] = self.getvalue()
                    super().close()

            return Writer()
        if full not in self.files:
            raise FileNotFoundError(errno.ENOENT, "No such file")
        return io.BytesIO(self.files[full])

    def remove(self, path: str) -> None:
        full = self._abs(path)
        if full not in self.files:
            raise FileNotFoundError(errno.ENOENT, "No such file")
        del self.files[full]

    def close(self) -> None:
        self.closed = True


class FakeTransport:
    closed = False

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def sftp_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSftp]:
    fake = FakeSftp()
    transport = FakeTransport()
    monkeypatch.setattr(SftpClient, "_connect", lambda self: _Session(transport, fake))
    yield fake
    assert fake.closed and transport.closed


def sftp_client(base_path: str = "/upload/e2e") -> SftpClient:
    return new_sftp_client(4, config_of(FILE_STORAGE_SFTP, basePath=base_path, port=22))


def test_sftp_upload_creates_directories_and_overwrites(sftp_server: FakeSftp) -> None:
    client = sftp_client()
    url = client.upload(io.BytesIO(b"v1"), "dir/20260102/a.png")
    assert url == "http://h/admin-api/infra/file/4/get/dir/20260102/a.png"
    assert sftp_server.files == {"/upload/e2e/dir/20260102/a.png": b"v1"}
    client.upload(io.BytesIO(b"v2"), "dir/20260102/a.png")
    assert sftp_server.files == {"/upload/e2e/dir/20260102/a.png": b"v2"}
    assert {"/upload/e2e", "/upload/e2e/dir", "/upload/e2e/dir/20260102"} <= sftp_server.dirs


def test_sftp_relative_base_path_is_relative_to_login_directory(sftp_server: FakeSftp) -> None:
    sftp_client("rel").upload(io.BytesIO(b"x"), "a.png")
    assert sftp_server.files == {"/upload/rel/a.png": b"x"}


def test_sftp_delete_requires_existing_regular_file(sftp_server: FakeSftp) -> None:
    client = sftp_client()
    client.upload(io.BytesIO(b"x"), "d/a.png")
    client.delete("d/a.png")
    assert sftp_server.files == {}
    # JSch 的 rm 对不存在的文件、目录都抛异常，记录因此保留
    with pytest.raises(FileNotFoundError):
        client.delete("d/a.png")
    with pytest.raises(SftpOperationError):
        client.delete("d")


def test_sftp_open_missing_or_directory_raises(sftp_server: FakeSftp) -> None:
    client = sftp_client()
    client.upload(io.BytesIO(b"hello"), "d/a.png")
    stream = client.open("d/a.png")
    with stream:
        assert stream.read() == b"hello"
    with pytest.raises(FileNotFoundError):
        client.open("d/none.png")
    with pytest.raises(SftpOperationError):
        client.open("d")
