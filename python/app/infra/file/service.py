"""文件，对应 Java FileServiceImpl。DB 存储器的内容与文件记录在同一事务里写入、删除（Java 没有事务）；LOCAL、FTP、SFTP、
S3 的内容与记录跨资源，没有原子性（python/AGENTS.md 第 13 节）。"""

from __future__ import annotations

import asyncio
import hashlib
import io
from collections.abc import Sequence
from datetime import datetime
from typing import BinaryIO

from sqlalchemy import RowMapping

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database
from app.infra.enums import FILE_IS_EMPTY, FILE_NOT_EXISTS, FILE_PATH_INVALID, FILE_TYPE_NOT_ALLOWED
from app.infra.file import filetype, repository
from app.infra.file.client import DbClient, FileClientType, PresignNotSupportedError, S3Client
from app.infra.file.config_service import FileConfigService
from app.infra.file.path import ext_name, get_name, is_directory_valid, validate_file_name, validate_path
from app.infra.file.schemas import FileCreateReqVO, FilePresignedUrlRespVO
from app.infra.file.url import remove_url_query

# FileServiceImpl.ALLOWED_FILE_TYPES：允许上传的文件类型（按内容与文件名识别的结果精确匹配）
ALLOWED_FILE_TYPES = frozenset(
    {
        # 图片
        "image/jpeg",
        "image/png",
        "image/gif",
        "image/webp",
        "image/bmp",
        "image/vnd.microsoft.icon",
        "image/tiff",
        "image/avif",
        "image/heic",
        "image/heif",
        "image/svg+xml",
        # 文档
        "application/pdf",
        "text/plain",
        "text/csv",
        "text/markdown",
        "text/html",
        "application/xhtml+xml",
        "application/xml",
        "application/json",
        "application/epub+zip",
        "message/rfc822",
        "application/vnd.ms-outlook",
        "application/msword",
        "application/vnd.ms-excel",
        "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        # 压缩包
        "application/zip",
        "application/x-rar-compressed",
        "application/x-7z-compressed",
        "application/gzip",
        # 音视频
        "audio/mpeg",
        "audio/vnd.wave",
        "audio/vorbis",
        "audio/ogg",
        "audio/opus",
        "audio/mp4",
        "audio/webm",
        "audio/x-aac",
        "audio/x-flac",
        "audio/amr",
        "audio/x-ms-wma",
        "video/mp4",
        "video/quicktime",
        "video/x-msvideo",
        "video/webm",
        "video/x-ms-wmv",
        "video/x-flv",
        "application/x-matroska",
        "video/x-matroska",
    }
)

# FileServiceImpl.ALLOWED_BINARY_EXTENSIONS：识别为 application/octet-stream 时仍允许的扩展名
ALLOWED_BINARY_EXTENSIONS = frozenset({"bin"})


class NoConfigIdError(RuntimeError):
    """文件记录没有配置编号：Java 以 null 取缓存的客户端时 NPE，按系统异常。"""


def _is_allowed_binary_file(file_type: str | None, name: str) -> bool:
    if file_type != filetype.OCTET_STREAM:
        return False
    extension = ext_name(name)
    return extension != "" and extension.lower() in ALLOWED_BINARY_EXTENSIONS


def _is_allowed_file_type(file_type: str, name: str) -> bool:
    return file_type in ALLOWED_FILE_TYPES or _is_allowed_binary_file(file_type, name)


def validate_file_type(name: str) -> str:
    """FileServiceImpl#validateFileType：只按文件名识别类型，必须允许上传。"""
    file_type = filetype.detect_by_name(name)
    if not _is_allowed_file_type(file_type, name):
        raise ServiceException.of(FILE_TYPE_NOT_ALLOWED)
    return file_type


def validate_content_type(file_type: str, name: str) -> None:
    """FileServiceImpl#validateContentType：识别出的类型必须允许上传；文件名带扩展名时按扩展名识别的类型也必须允许
    上传，且图片与 .bin 的扩展名类型必须与内容类型一致。"""
    name_type = validate_file_type(name) if ext_name(name) != "" else None
    if not _is_allowed_file_type(file_type, name) or (
        (filetype.is_image(name_type) or _is_allowed_binary_file(name_type, name)) and file_type != name_type
    ):
        raise ServiceException.of(FILE_TYPE_NOT_ALLOWED)


def append_extension(name: str, file_type: str) -> str:
    """文件名没有扩展名时，按类型补上 Tika 登记的第一个扩展名（取不到时不补）。"""
    if ext_name(name) != "":
        return name
    return name + (filetype.extension(file_type) or "")


def generate_upload_path(name: str, directory: str | None, now: datetime) -> str:
    """FileServiceImpl#generateUploadPath：`[目录/]yyyyMMdd/文件名`（日期按服务时区；基线不加时间戳后缀），同一天同名
    上传得到同一路径。"""
    validate_file_name(name)
    validate_path(name)
    if not is_directory_valid(directory):
        raise ServiceException.of(FILE_PATH_INVALID)
    name = now.strftime("%Y%m%d") + "/" + name
    if directory:
        name = directory + "/" + name
    return name


def _read_head(handle: BinaryIO) -> bytes:
    """读取头部用于识别类型（FileTypeUtils.DETECT_LIMIT），读完后回到开头。"""
    head = handle.read(filetype.DETECT_LIMIT)
    handle.seek(0)
    return head


def _sha256_hex(handle: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)
    handle.seek(0)
    return digest.hexdigest()


class FileService:
    def __init__(self, database: Database, configs: FileConfigService) -> None:
        self._db = database
        self._configs = configs

    async def create_file(
        self, operator: int | None, content: BinaryIO, size: int, name: str, directory: str | None
    ) -> str:
        """FileServiceImpl#createFile(InputStream, ...)：不信任客户端的类型，按内容头部与文件名识别，校验后写入主配置的
        存储器并登记 infra_file，返回访问 URL。原文件名为空时按内容的 SHA-256 命名。content 是可回读的文件（multipart
        的临时文件），调用方负责关闭。"""
        validate_file_name(name)
        if size <= 0:
            raise ServiceException.of(FILE_IS_EMPTY)
        if name == "":
            name = await asyncio.to_thread(_sha256_hex, content)
        head = await asyncio.to_thread(_read_head, content)
        if not head:
            raise ServiceException.of(FILE_IS_EMPTY)
        file_type = await asyncio.to_thread(filetype.detect, head, name)
        validate_content_type(file_type, name)
        name = append_extension(name, file_type)
        path = generate_upload_path(name, directory, self._db.now())
        client = await self._configs.get_master_file_client()
        values = {"config_id": client.config_id, "name": name, "path": path, "type": file_type, "size": size}
        return await self._save_file(operator, client, content, values)

    async def _save_file(
        self, operator: int | None, client: FileClientType, content: BinaryIO, values: dict[str, object]
    ) -> str:
        """写入内容并登记文件记录。

        - DB 存储器：先在事务外读完内容，再在同一事务里插入内容与记录，任一失败都不留下内容行（Java 分两次提交，登记
          失败时内容行留在库里）；
        - LOCAL、FTP、SFTP、S3：先把内容写进存储器，再登记记录。两者跨资源，没有原子性：登记失败时新内容留在存储器里
          （同路径覆盖时旧内容已被替换），与 Java 相同。S3 按识别出的类型写 Content-Type（S3FileClient#upload）。
        """
        path = str(values["path"])
        if isinstance(client, DbClient):
            data = await asyncio.to_thread(content.read)
            async with self._db.session() as session, session.begin():
                now = self._db.now()
                url = await client.insert(session, data, path, now, operator)
                await repository.insert_file(session, {**values, "url": url}, now, operator)
            return url
        if isinstance(client, S3Client):
            url = await client.upload(content, path, str(values["type"]))
        else:
            url = await asyncio.to_thread(client.upload, content, path)
        async with self._db.session() as session, session.begin():
            await repository.insert_file(session, {**values, "url": url}, self._db.now(), operator)
        return url

    async def presign_put_url(self, name: str, directory: str | None) -> FilePresignedUrlRespVO:
        """FileServiceImpl#presignPutUrl：校验路径与文件名类型后取主配置的预签名地址：上传地址是 PUT 预签名，访问地址是
        presignGetUrl(path)（公开访问为拼接的地址，私有为 GET 预签名）。DB、LOCAL、FTP、SFTP 不支持预签名，按系统
        异常返回。"""
        path = generate_upload_path(name, directory, self._db.now())
        validate_file_type(name)
        client = await self._configs.get_master_file_client()
        if not isinstance(client, S3Client):
            raise PresignNotSupportedError
        return FilePresignedUrlRespVO(
            config_id=client.config_id, upload_url=client.presign_put(path), url=client.presign_get(path), path=path
        )

    async def create_file_record(self, operator: int | None, req: FileCreateReqVO) -> int:
        """FileServiceImpl#createFile(FileCreateReqVO)：前端直传后登记文件。路径与原文件名的类型必须一致且允许上传，
        类型以服务端识别的为准；URL 去掉查询串与片段。不校验配置编号与大小。"""
        assert req.path is not None and req.name is not None and req.url is not None
        validate_path(req.path)
        validate_file_name(req.name)
        file_type = validate_file_type(req.name)
        if file_type != validate_file_type(get_name(req.path)):
            raise ServiceException.of(FILE_TYPE_NOT_ALLOWED)
        url = remove_url_query(req.url)
        values = {
            "config_id": req.config_id,
            "name": req.name,
            "path": req.path,
            "url": url,
            "type": file_type,
            "size": req.size,
        }
        async with self._db.session() as session, session.begin():
            return await repository.insert_file(session, values, self._db.now(), operator)

    async def get_file(self, file_id: int) -> RowMapping:
        """FileServiceImpl#getFile：不存在时报「文件不存在」。"""
        async with self._db.session() as session:
            row = await repository.select_file(session, file_id)
        if row is None:
            raise ServiceException.of(FILE_NOT_EXISTS)
        return row

    async def get_file_page(
        self,
        page: PageParam,
        path: str | None,
        type_: str | None,
        create_time: tuple[datetime | None, datetime | None],
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_file_page(session, page, path, type_, create_time)

    async def delete_file(self, operator: int | None, file_id: int) -> None:
        """FileServiceImpl#deleteFile：删除存储器里的文件与记录；路径不合法时拒绝，避免误删。"""
        row = await self.get_file(file_id)
        clients = await self._content_clients([row])
        await self._delete_files(operator, [row], clients, [file_id])

    async def delete_file_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """FileServiceImpl#deleteFileList：删除存储器里的文件，再批量逻辑删除；不存在的编号忽略。先校验全部文件的路径与
        存储配置再删除，任一不通过时什么都不删（Java 逐个删到出错为止，已删的存储内容不恢复、记录全部保留）。"""
        async with self._db.session() as session:
            rows = await repository.select_files(session, ids)
        clients = await self._content_clients(rows)
        await self._delete_files(operator, rows, clients, ids)

    async def _content_clients(self, rows: Sequence[RowMapping]) -> dict[int, FileClientType]:
        """按顺序校验每个文件的路径与配置编号，取各自配置的存储器（同一配置只取一次）；错误与 Java 逐个删除时第一个
        出错的文件相同。"""
        clients: dict[int, FileClientType] = {}
        for row in rows:
            validate_path(row["path"])
            config_id = row["config_id"]
            if config_id is None:
                raise NoConfigIdError("文件记录没有配置编号")
            if config_id not in clients:
                clients[config_id] = await self._configs.get_file_client(config_id)
        return clients

    async def _delete_files(
        self,
        operator: int | None,
        rows: Sequence[RowMapping],
        clients: dict[int, FileClientType],
        ids: Sequence[int],
    ) -> None:
        """在一个事务里逻辑删除编号为 ids 的记录并删除 rows 的存储内容：DB 存储器的内容行同在事务里，一起提交或回滚；
        其它存储器（LOCAL、FTP、SFTP、S3）的内容在库里的部分都成功后、提交前逐个删除，删除失败时库里的改动回滚，已删的
        内容不恢复，提交失败时内容已删而记录保留（跨资源，没有原子性）。"""
        async with self._db.session() as session, session.begin():
            now = self._db.now()
            await repository.delete_files(session, ids, now, operator)
            external: list[tuple[FileClientType, str]] = []
            for row in rows:
                client = clients[row["config_id"]]
                if isinstance(client, DbClient):
                    await client.delete(session, row["path"])
                else:
                    external.append((client, row["path"]))
            for remote, path in external:
                if isinstance(remote, S3Client):
                    await remote.delete(path)
                elif not isinstance(remote, DbClient):
                    await asyncio.to_thread(remote.delete, path)

    async def open_file(self, config_id: int, path: str) -> BinaryIO | None:
        """FileServiceImpl#getFileStream：校验路径后打开该配置下的文件，不存在时为 None。"""
        validate_path(path)
        client = await self._configs.get_file_client(config_id)
        if isinstance(client, DbClient):
            async with self._db.session() as session:
                data = await client.read(session, path)
            return io.BytesIO(data) if data is not None else None
        if isinstance(client, S3Client):
            return await client.open(path)
        return await asyncio.to_thread(client.open, path)

    async def get_file_by_config_and_path(self, config_id: int, path: str) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_latest_file(session, config_id, path)
