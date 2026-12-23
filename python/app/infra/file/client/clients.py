"""文件存储器 DB 与 LOCAL，对应 Java DBFileClient、LocalFileClient；FTP、SFTP、S3 在同包 ftp、sftp、s3，按配置构造见
factory。

- DbClient（DBFileClient）：内容存 infra_file_content，同一路径可以有多行（不去重），读取取编号最大的一行。读写都在
  调用方传入的会话里，调用方决定事务边界（上传、删除都单独提交，不与文件记录同一事务）。
- LocalClient（LocalFileClient）：文件写在 basePath 下，同一路径直接覆盖。basePath 之下的每一级都经目录文件描述符
  逐级打开（openat 与 O_NOFOLLOW），符号链接一律不跟随，读写不会经符号链接走出 basePath；路径本身已由
  validate_path 限定为不含空段、`.`、`..` 的相对路径。上传先写同目录的临时文件再改名替换。这些是阻塞调用，
  调用方放进线程池执行。
"""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import shutil
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import audit_values, insert_returning_id, mark_deleted, not_deleted
from app.infra.file.path import validate_path
from app.infra.file.url import encode_url_path
from app.infra.models.tables import file_content

_COPY_CHUNK = 1024 * 1024


class PresignNotSupportedError(RuntimeError):
    """FileClient 预签名的默认实现：DB、LOCAL、FTP、SFTP 抛 UnsupportedOperationException("不支持的操作")。"""

    def __init__(self) -> None:
        super().__init__("不支持的操作")


class StorageMismatchError(RuntimeError):
    """存储器与配置的类型不一致：Java 构造客户端失败，或把配置转成该存储器的类型时失败。"""


def format_file_url(domain: str, config_id: int, path: str) -> str:
    """AbstractFileClient#formatFileUrl：`{domain}/admin-api/infra/file/{配置编号}/get/{按段编码的 path}`。"""
    return f"{domain}/admin-api/infra/file/{config_id}/get/{encode_url_path(path)}"


@dataclass(frozen=True, slots=True)
class DbClient:
    config_id: int
    # 配置换成别的存储器类型后为 None：只有拼 URL 用到配置，读取、删除不受影响
    domain: str | None

    async def insert(self, session: AsyncSession, data: bytes, path: str, now: datetime, operator: int | None) -> None:
        """DBFileClient#upload 的前一半：插入一行内容。访问 URL 在提交之后用 file_url 取。"""
        row = {"config_id": self.config_id, "path": path, "content": data, **audit_values(now, operator, insert=True)}
        await insert_returning_id(session, insert(file_content).values(row))

    def file_url(self, path: str) -> str:
        """DBFileClient#upload 的后一半：配置不是 DB 类型时转换失败，此时内容已经写入。"""
        if self.domain is None:
            raise StorageMismatchError(f"文件配置 {self.config_id} 的存储器是 DB，配置是别的类型")
        return format_file_url(self.domain, self.config_id, path)

    async def delete(self, session: AsyncSession, path: str) -> None:
        """FileContentMapper#deleteByConfigIdAndPath：逻辑删除该路径的所有行。按条件删除（`delete(Wrapper)`）没有实体
        可填充，MyBatis-Plus 只改 deleted，不写 updater、update_time（python/AGENTS.md 第 13 节）。"""
        await session.execute(
            mark_deleted(file_content, file_content.c.config_id == self.config_id, file_content.c.path == path)
        )

    async def read(self, session: AsyncSession, path: str) -> bytes | None:
        """DBFileClient#getContent：按编号取最后一行的内容，不存在时为 None。"""
        stmt = (
            select(file_content.c.content)
            .where(not_deleted(file_content), file_content.c.config_id == self.config_id, file_content.c.path == path)
            .order_by(file_content.c.id.desc())
            .limit(1)
        )
        content: bytes | None = (await session.execute(stmt)).scalar_one_or_none()
        return content


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _not_found(error: OSError) -> bool:
    """路径不存在或某一级不是目录：按文件不存在处理。其它错误（权限、I/O、符号链接）照常抛出。"""
    return isinstance(error, FileNotFoundError | NotADirectoryError)


def _raise_if_symlink(name: str, directory: int) -> None:
    try:
        mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
    except OSError:
        return
    if stat.S_ISLNK(mode):
        raise OSError(errno.ELOOP, "路径中有符号链接")


@dataclass(frozen=True, slots=True)
class LocalClient:
    config_id: int
    base_path: str
    domain: str

    def _base(self) -> str:
        """basePath（相对路径按进程工作目录，与 Java toAbsolutePath 相同）。basePath 本身可以是符号链接。"""
        return os.path.abspath(self.base_path)

    @contextlib.contextmanager
    def _parent(self, path: str, *, create: bool) -> Iterator[tuple[int, str] | None]:
        """打开 path 所在的目录，给出（目录描述符, 最后一段）；不存在且 create 为 False 时给出 None。"""
        validate_path(path)
        segments = path.split("/")
        base = self._base()
        if create:
            try:
                os.makedirs(base, 0o755, exist_ok=True)
            except OSError as error:
                raise OSError(error.errno, "创建本地存储目录失败") from error
        try:
            current = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
        except OSError as error:
            if not create and _not_found(error):
                yield None
                return
            raise
        try:
            for segment in segments[:-1]:
                try:
                    child = os.open(segment, _DIR_FLAGS, dir_fd=current)
                except FileNotFoundError:
                    if not create:
                        yield None
                        return
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(segment, 0o755, dir_fd=current)
                    child = os.open(segment, _DIR_FLAGS, dir_fd=current)
                except NotADirectoryError:
                    # macOS 对指向目录的符号链接给出 ENOTDIR（Linux 是 ELOOP）：统一按符号链接错误抛出，
                    # 只有普通文件按不存在
                    _raise_if_symlink(segment, current)
                    if not create:
                        yield None
                        return
                    raise
                os.close(current)
                current = child
            yield current, segments[-1]
        finally:
            os.close(current)

    def upload(self, source: BinaryIO, path: str) -> str:
        """LocalFileClient#upload：自动建父目录，覆盖同名文件。内容先写到同目录的临时文件 `.upload.{随机}.tmp`（长度
        固定，目标名能建的临时名一定能建），写完再改名替换：写入失败时不留半截文件、原有内容不变（Java 直接截断原文件
        再写）。"""
        with self._parent(path, create=True) as parent:
            assert parent is not None
            directory, name = parent
            temp, handle = _create_temp(directory)
            try:
                with handle:
                    shutil.copyfileobj(source, handle, _COPY_CHUNK)
                os.rename(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(temp, dir_fd=directory)
                raise
        return format_file_url(self.domain, self.config_id, path)

    def delete(self, path: str) -> None:
        """hutool FileUtil.del：文件或目录（递归）都删除，不存在时不报错。"""
        with self._parent(path, create=False) as parent:
            if parent is None:
                return
            directory, name = parent
            try:
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except OSError as error:
                if _not_found(error):
                    return
                raise
            if stat.S_ISDIR(info.st_mode):
                shutil.rmtree(name, dir_fd=directory)
            else:
                os.unlink(name, dir_fd=directory)

    def open(self, path: str) -> BinaryIO | None:
        """LocalFileClient#getStream：不存在、某一级不是目录、不是普通文件（目录、命名管道等）时为 None。是否普通文件
        按打开后的句柄判断，判断与读取是同一个文件；其它错误（没有权限、最后一段是符号链接等）照常抛出，Java 的
        File#isFile 把这些都当作不存在。"""
        with self._parent(path, create=False) as parent:
            if parent is None:
                return None
            directory, name = parent
            try:
                # O_NONBLOCK：命名管道等特殊文件打开时不阻塞，随后按不是普通文件返回 None
                fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            except OSError as error:
                if _not_found(error):
                    return None
                raise
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                return None
            os.set_blocking(fd, True)
            return os.fdopen(fd, "rb")
        except BaseException:
            with contextlib.suppress(OSError):
                os.close(fd)
            raise


def _create_temp(directory: int) -> tuple[str, BinaryIO]:
    name = ".upload." + secrets.token_hex(8) + ".tmp"
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=directory)
    return name, os.fdopen(fd, "wb")
