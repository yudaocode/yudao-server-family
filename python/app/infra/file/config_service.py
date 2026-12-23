"""文件配置，对应 Java FileConfigServiceImpl。

Java 用 Guava 本地缓存（10 秒刷新）保存各配置的客户端，修改、删除、切换主配置后清除对应的键；这里每次按库里的配置
构造客户端，改配置、换主配置后立即生效（python/AGENTS.md 第 13 节）。本进程用过的客户端直到重启都保留（Java
FileClientFactoryImpl 不移除客户端）：配置删除后仍然可用，改 storage 后存储器类型不变。
"""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import Sequence
from datetime import datetime
from importlib import resources
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database, TooManyResultsError
from app.infra.enums import FILE_CONFIG_DELETE_FAIL_MASTER, FILE_CONFIG_NOT_EXISTS, FILE_STORAGE_DB
from app.infra.file import repository
from app.infra.file.client import (
    DbClient,
    FileClientType,
    FtpClient,
    S3Client,
    SftpClient,
    StorageMismatchError,
    StoredConfigError,
    new_file_client,
    parse_client_config,
    parse_stored_config,
)
from app.infra.file.schemas import FileConfigSaveReqVO
from app.infra.models.tables import file_config


def _test_image() -> bytes:
    """FileConfigServiceImpl#testFileConfig 上传的测试图片，取自 Java
    yudao-module-infra/src/main/resources/file/erweima.jpg（9be291b8，MIT，见同目录 LICENSE-erweima.txt）。"""
    return resources.files("app.infra.file").joinpath("assets", "erweima.jpg").read_bytes()


class SelectByIdsEmptyError(RuntimeError):
    """selectByIds 传入空集合时 MyBatis 生成 `IN ()` 报 SQL 语法错误（系统异常）。"""


class FileClientMissingError(RuntimeError):
    """FileConfigServiceImpl#getFileClient 取不到配置（Guava 缓存加载得到 null，抛 InvalidCacheLoadException）。"""


class MasterConfigError(RuntimeError):
    """FileConfigMapper#selectByMaster 是 selectOne：没有主配置或有多个主配置。"""


async def read_committed(session: AsyncSession) -> None:
    """当前事务用 READ COMMITTED（须是事务里的第一条语句之前调用），与 Go 参照的加锁事务一致。"""
    await session.connection(execution_options={"isolation_level": "READ COMMITTED"})


class FileConfigService:
    def __init__(self, database: Database) -> None:
        self._db = database
        # 本进程用过的客户端（FileClientFactoryImpl#clients）：存储器类型（首次使用时的 storage）与按最近一次读到的配置
        # 构造的客户端，配置换成该存储器用不了的类型时为 None
        self._clients: dict[int, tuple[int, FileClientType | None]] = {}

    async def create_file_config(self, operator: int | None, req: FileConfigSaveReqVO) -> int:
        """config 按 storage 的配置类解析并校验，新建的不是主配置。请求里带 id 时照写（FileConfigConvert 同名映射；
        主键冲突按系统异常），不带或为 0 时自增。"""
        assert req.name is not None and req.storage is not None and req.config is not None
        config = parse_client_config(req.storage, req.config)
        values: dict[str, Any] = {
            "name": req.name,
            "storage": req.storage,
            "remark": req.remark,
            "master": False,
            "config": config.to_json(),
        }
        if req.id is not None:
            values["id"] = req.id
        async with self._db.session() as session, session.begin():
            return await repository.insert_config(session, values, self._db.now(), operator)

    async def update_file_config(self, operator: int | None, req: FileConfigSaveReqVO) -> None:
        """config 按库里原有的 storage 解析，但请求里的 storage 照样写入（与 Java 一致）；master 不改，remark 为 null
        时不写。"""
        assert req.name is not None and req.storage is not None and req.config is not None
        async with self._db.session() as session, session.begin():
            found = await self._validate_exists(session, req.id)
            config = parse_client_config(found["storage"], req.config)
            values: dict[str, Any] = {"name": req.name, "storage": req.storage, "config": config.to_json()}
            if req.remark is not None:
                values["remark"] = req.remark
            await repository.update_configs(session, values, self._db.now(), operator, file_config.c.id == found["id"])

    async def update_file_config_master(self, operator: int | None, config_id: int) -> None:
        """FileConfigServiceImpl#updateFileConfigMaster（事务）：先把所有未删除的配置置为非主配置，再把该配置置为
        主配置。目标在锁内判断存在（lock_configs），不存在时整体回滚。"""
        async with self._db.session() as session:
            await self._validate_exists(session, config_id)
        async with self._db.session() as session, session.begin():
            await read_committed(session)
            locked = await repository.lock_configs(session)
            if config_id not in locked:
                raise ServiceException.of(FILE_CONFIG_NOT_EXISTS)
            now = self._db.now()
            await repository.update_configs(session, {"master": False}, now, operator)
            await repository.update_configs(session, {"master": True}, now, operator, file_config.c.id == config_id)

    async def delete_file_config(self, operator: int | None, config_id: int) -> None:
        """FileConfigServiceImpl#deleteFileConfig：主配置不允许删除。是否存在、是否主配置在锁内判断。"""
        async with self._db.session() as session:
            await self._validate_exists(session, config_id)
        async with self._db.session() as session, session.begin():
            await read_committed(session)
            locked = await repository.lock_configs(session)
            found = locked.get(config_id)
            if found is None:
                raise ServiceException.of(FILE_CONFIG_NOT_EXISTS)
            if found["master"]:
                raise ServiceException.of(FILE_CONFIG_DELETE_FAIL_MASTER)
            await repository.delete_configs(session, [config_id], self._db.now(), operator)

    async def delete_file_config_list(self, operator: int | None, ids: Sequence[int], empty: bool) -> None:
        """FileConfigServiceImpl#deleteFileConfigList：先 selectByIds（空集合报系统异常；读出的行逐行解析 config，
        失败按系统异常），任一为主配置时整体拒绝；不存在的编号忽略。在锁内检查。"""
        if empty:
            raise SelectByIdsEmptyError("FileConfigServiceImpl#deleteFileConfigList selectByIds 空集合")
        async with self._db.session() as session, session.begin():
            await read_committed(session)
            locked = await repository.lock_configs(session)
            rows = sorted((locked[item] for item in set(ids) if item in locked), key=lambda row: row["id"])
            for row in rows:
                parse_stored_config(row["config"])
            if any(row["master"] for row in rows):
                raise ServiceException.of(FILE_CONFIG_DELETE_FAIL_MASTER)
            await repository.delete_configs(session, ids, self._db.now(), operator)

    async def get_file_config(self, config_id: int) -> RowMapping | None:
        """FileConfigMapper#selectById，不存在返回 None；读出的行解析 config，失败按系统异常。"""
        async with self._db.session() as session:
            row = await repository.select_config(session, config_id)
        if row is not None:
            parse_stored_config(row["config"])
        return row

    async def get_file_config_page(
        self,
        page: PageParam,
        name: str | None,
        storage: int | None,
        create_time: tuple[datetime | None, datetime | None],
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_config_page(session, page, name, storage, create_time)

    async def test_file_config(self, operator: int | None, config_id: int) -> str:
        """FileConfigServiceImpl#testFileConfig：用该配置上传一张测试图片到 `public/{UUID}.jpg`，返回 URL；不写
        infra_file、不校验类型（DB 存储器会写一行 infra_file_content）。"""
        async with self._db.session() as session:
            await self._validate_exists(session, config_id)
        client = await self.get_file_client(config_id)
        path = "public/" + uuid.uuid4().hex + ".jpg"
        image = await asyncio.to_thread(_test_image)
        if isinstance(client, DbClient):
            async with self._db.session() as session, session.begin():
                await client.insert(session, image, path, self._db.now(), operator)
            return client.file_url(path)
        if isinstance(client, S3Client):
            return await client.upload(io.BytesIO(image), path, "image/jpeg")
        return await asyncio.to_thread(client.upload, io.BytesIO(image), path)

    async def get_file_client(self, config_id: int) -> FileClientType:
        """FileConfigServiceImpl#getFileClient：配置不存在时用本进程最近一次构造的客户端；没有用过时 Java 的缓存加载
        得到 null，按系统异常。"""
        row = await self.get_file_config(config_id)
        if row is not None:
            return await self._create_or_update_client(row)
        _, client = self._clients.get(config_id, (None, None))
        if client is None:
            raise FileClientMissingError(f"文件配置 {config_id} 不存在，无法取得客户端")
        return client

    async def get_master_file_client(self) -> FileClientType:
        """FileConfigServiceImpl#getMasterFileClient：没有主配置或有多个主配置时按系统异常。"""
        async with self._db.session() as session:
            rows = await repository.select_master_configs(session)
        for row in rows:
            parse_stored_config(row["config"])
        if not rows:
            raise MasterConfigError("没有主文件配置")
        if len(rows) > 1:
            raise TooManyResultsError("有多个主文件配置")
        return await self._create_or_update_client(rows[0])

    async def _create_or_update_client(self, row: RowMapping) -> FileClientType:
        """FileClientFactoryImpl#createOrUpdateFileClient：没用过的按库里的 storage 新建，与配置的类型不一致时失败；
        用过的只换配置，存储器类型不变（修改接口可以改 storage，配置仍按原来的类型解析）。再次修改后配置也成了别的类型
        时，DB 存储器只有拼 URL 用到配置，读取、删除照常；其它存储器都要读配置，不能再用。FTP、SFTP 第一次使用时先
        连接，连不上按系统异常、不算用过，之后改成别的存储器照新配置构造。"""
        config_id = row["id"]
        config = parse_stored_config(row["config"])
        if config is None:
            # FileClientFactoryImpl 用 null 配置构造、更新客户端都失败（系统异常）
            raise StoredConfigError(f"文件配置 {config_id} 的 config 为空，无法构造客户端")
        used = self._clients.get(config_id)
        storage = row["storage"] if used is None else used[0]
        client: FileClientType | None = None
        if config.storage == storage:
            client = new_file_client(config_id, config)
            if used is None and isinstance(client, FtpClient | SftpClient):
                await asyncio.to_thread(client.check)
        elif used is not None and storage == FILE_STORAGE_DB:
            client = DbClient(config_id, None)
        if client is not None or used is not None:
            self._clients[config_id] = storage, client
        if client is None:
            raise StorageMismatchError(f"文件配置 {config_id} 的存储器与配置类型不一致")
        return client

    async def _validate_exists(self, session: AsyncSession, config_id: int | None) -> RowMapping:
        if config_id is None:
            raise ServiceException.of(FILE_CONFIG_NOT_EXISTS)
        found = await repository.select_config(session, config_id)
        if found is None:
            raise ServiceException.of(FILE_CONFIG_NOT_EXISTS)
        parse_stored_config(found["config"])
        return found
