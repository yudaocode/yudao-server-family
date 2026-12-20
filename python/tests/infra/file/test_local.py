"""LOCAL 存储器：读写删、临时文件改名替换、限定在 basePath 之内（规则同 Go 参照 local_test.go）。"""

from __future__ import annotations

import io
import os
import threading
from pathlib import Path
from typing import BinaryIO

import pytest

from app.framework.common.exception import ServiceException
from app.infra.error_code import FILE_PATH_INVALID
from app.infra.file.client import LocalClient


class FailingReader(io.RawIOBase):
    """先给出一部分内容，再抛出读取错误（模拟上传中断）。"""

    def __init__(self, head: bytes) -> None:
        self.head = head
        self.done = False

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        if not self.done:
            self.done = True
            buffer[: len(self.head)] = self.head
            return len(self.head)
        raise OSError("注入的读取错误")


def new_local(tmp_path: Path) -> tuple[LocalClient, Path]:
    base = tmp_path / "store"
    return LocalClient(7, str(base), "http://h"), base


def read_local(client: LocalClient, path: str) -> bytes | None:
    handle = client.open(path)
    if handle is None:
        return None
    with handle:
        return handle.read()


def entries(base: Path) -> list[str]:
    """目录下的所有文件（相对 base，含隐藏文件），用于确认没有残留的临时文件。"""
    return sorted(str(path.relative_to(base)) for path in base.rglob("*") if not path.is_dir())


def upload(client: LocalClient, data: bytes | BinaryIO, path: str) -> str:
    return client.upload(io.BytesIO(data) if isinstance(data, bytes) else data, path)


def test_upload_open_delete(tmp_path: Path) -> None:
    client, base = new_local(tmp_path)
    # basePath 不存在时读与删按不存在处理，上传时创建
    assert read_local(client, "a/b.txt") is None
    client.delete("a/b.txt")
    assert upload(client, b"one", "a/b.txt") == "http://h/admin-api/infra/file/7/get/a/b.txt"
    upload(client, b"two", "a/b.txt")
    assert read_local(client, "a/b.txt") == b"two"
    assert entries(base) == ["a/b.txt"]
    # 目录、不存在、某一级是普通文件：都按不存在
    for path in ("a", "a/none.txt", "a/b.txt/c.txt", "x/y.txt"):
        assert read_local(client, path) is None, path
    # 删除目录递归删除
    client.delete("a")
    assert entries(base) == []
    for path in ("", "../a.txt", "/a.txt", "a//b.txt", "./a.txt"):
        with pytest.raises(ServiceException) as raised:
            upload(client, b"x", path)
        assert raised.value.code == FILE_PATH_INVALID.code
        with pytest.raises(ServiceException):
            client.open(path)


def test_upload_long_name(tmp_path: Path) -> None:
    """文件名写满文件系统的单级上限（255 字节）时照常上传、覆盖、读取：临时名长度固定。"""
    client, base = new_local(tmp_path)
    for name in ("a" * 251 + ".txt", "中" * 83 + "ab.txt"):
        assert len(name.encode()) == 255
        path = "long/" + name
        for content in (b"one", b"two"):
            upload(client, content, path)
            assert read_local(client, path) == content
        assert entries(base) == [path]
        client.delete("long")


def test_upload_failure_keeps_old_content(tmp_path: Path) -> None:
    """写入中断或改名失败：抛出错误，原有内容不变，不留临时文件。"""
    client, base = new_local(tmp_path)
    upload(client, b"old", "d/a.txt")
    with pytest.raises(OSError, match="注入的读取错误"):
        upload(client, io.BufferedReader(FailingReader(b"new partial")), "d/a.txt")
    assert read_local(client, "d/a.txt") == b"old"
    # 目标是非空目录：改名失败
    (base / "d" / "dir" / "x").mkdir(parents=True)
    with pytest.raises(OSError):
        upload(client, b"x", "d/dir")
    assert entries(base) == ["d/a.txt"]


def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    """basePath 之下的符号链接一律不跟随：经符号链接的读、写都失败，删除只删链接本身，不会走出 basePath。"""
    client, base = new_local(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    upload(client, b"x", "a.txt")
    os.symlink(outside, base / "link")
    os.symlink(outside / "secret.txt", base / "file-link.txt")
    with pytest.raises(OSError):
        client.open("link/secret.txt")
    with pytest.raises(OSError):
        upload(client, b"evil", "link/new.txt")
    with pytest.raises(OSError):
        client.open("file-link.txt")
    client.delete("link")
    client.delete("file-link.txt")
    assert not (base / "link").exists() and not (base / "file-link.txt").exists()
    assert sorted(os.listdir(outside)) == ["secret.txt"]
    assert (outside / "secret.txt").read_bytes() == b"secret"


def test_open_errors(tmp_path: Path) -> None:
    """没有权限等错误照常抛出（不当作不存在）；命名管道不是普通文件，打开时不阻塞。"""
    client, base = new_local(tmp_path)
    upload(client, b"x", "locked/a.txt")
    os.mkfifo(base / "pipe")
    result: list[bytes | None] = []
    worker = threading.Thread(target=lambda: result.append(read_local(client, "pipe")))
    worker.start()
    worker.join(5)
    assert not worker.is_alive(), "打开命名管道阻塞"
    assert result == [None]
    if os.geteuid() == 0:
        pytest.skip("root 不受目录权限限制")
    locked = base / "locked"
    locked.chmod(0)
    try:
        with pytest.raises(PermissionError):
            client.open("locked/a.txt")
    finally:
        locked.chmod(0o755)


def test_relative_base_path_uses_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    client = LocalClient(1, "rel/store", "http://h")
    upload(client, b"x", "a.txt")
    assert (tmp_path / "rel" / "store" / "a.txt").read_bytes() == b"x"
