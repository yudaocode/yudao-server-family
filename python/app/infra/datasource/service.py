"""数据源配置，对应 Java DataSourceConfigServiceImpl（规则同 Go 参照 `internal/infra/db`）。

infra_data_source_config 没有 tenant_id。密码按 EncryptTypeHandler 加密存储（framework.db.encryptor），读取时解密，响应
不含密码。编号 0 是本服务连接的主库，不落库。保存的配置只用于展示与代码生成选择，本服务不会切换到这些数据源。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.db import Database, auto_id
from app.framework.db.encryptor import Encryptor
from app.infra.datasource import repository
from app.infra.datasource.jdbc import is_connection_ok
from app.infra.datasource.schemas import DataSourceConfigSaveReqVO
from app.infra.enums import DATA_SOURCE_CONFIG_NOT_EXISTS, DATA_SOURCE_CONFIG_NOT_OK

# 主库的编号（DataSourceConfigDO.ID_MASTER）与名称（spring.datasource.dynamic.primary 的默认值）
ID_MASTER = 0
MASTER_NAME = "master"
# 主库展示时保留的连接参数（不含证书、密钥路径等），其余参数与密码不展示
_MASTER_PARAMS = ("ssl-mode", "sslmode", "charset", "collation", "timezone", "application_name")


@dataclass(frozen=True, slots=True)
class DataSourceConfig:
    """解密后的数据源配置。主库没有密码与创建时间。"""

    id: int
    name: str
    url: str
    username: str
    password: str | None = None
    create_time: datetime | None = None

    def __repr__(self) -> str:
        # 不含密码
        return f"DataSourceConfig(id={self.id}, name={self.name!r})"


def master_config(raw: str) -> DataSourceConfig | None:
    """本服务的 `mysql://用户:密码@主机:端口/库名?参数` 转成 `jdbc:mysql://主机:端口/库名[?白名单参数]` 与用户名
    （`postgres://`、`postgresql://` 同样转成 `jdbc:postgresql://…`）。Java 展示主库的原始 JDBC 地址与用户名。"""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    userinfo, _, host = parts.netloc.rpartition("@")
    schemes = {"mysql": "jdbc:mysql://", "postgres": "jdbc:postgresql://", "postgresql": "jdbc:postgresql://"}
    if not host or parts.scheme not in schemes:
        return None
    jdbc = schemes[parts.scheme] + host + parts.path
    query = parse_qs(parts.query, keep_blank_values=True)
    kept = [f"{key}={quote_plus(value, safe='')}" for key in _MASTER_PARAMS for value in query.get(key, [])]
    if kept:
        jdbc += "?" + "&".join(kept)
    username = unquote(userinfo.partition(":")[0])
    return DataSourceConfig(ID_MASTER, MASTER_NAME, jdbc, username)


class DataSourceConfigService:
    def __init__(self, database: Database, encryptor: Encryptor, master_url: str) -> None:
        self._db = database
        self._encryptor = encryptor
        self._master = master_config(master_url)

    def _decrypt(self, row: RowMapping) -> DataSourceConfig:
        """EncryptTypeHandler#getNullableResult：读到的密码解密，NULL 仍为 null；密文不合法时抛 DecryptError（系统
        异常）。"""
        password = row["password"]
        return DataSourceConfig(
            row["id"],
            row["name"],
            row["url"],
            row["username"],
            None if password is None else self._encryptor.decrypt_str(password),
            row["create_time"],
        )

    async def create_data_source_config(self, operator: int | None, req: DataSourceConfigSaveReqVO) -> int:
        """先校验能连上再插入。请求里带 id 时照写（BeanUtils 同名映射），为 null 或 0 时自增。没有事务（同 Java）。"""
        assert req.name is not None and req.url is not None and req.username is not None and req.password is not None
        await _validate_connection_ok(req)
        values = {
            "name": req.name,
            "url": req.url,
            "username": req.username,
            "password": self._encryptor.encrypt_base64(req.password),
            **auto_id(req.id),
        }
        async with self._db.session() as session, session.begin():
            return await repository.insert_config(session, values, self._db.now(), operator)

    async def update_data_source_config(self, operator: int | None, req: DataSourceConfigSaveReqVO) -> None:
        """先校验存在（id 为 null 时同样不存在），再校验能连上，四个字段都非 null，全部写入。"""
        assert req.name is not None and req.url is not None and req.username is not None and req.password is not None
        async with self._db.session() as session:
            config_id = await self._validate_exists(session, req.id)
        await _validate_connection_ok(req)
        values = {
            "name": req.name,
            "url": req.url,
            "username": req.username,
            "password": self._encryptor.encrypt_base64(req.password),
        }
        async with self._db.session() as session, session.begin():
            await repository.update_by_id(session, config_id, values, self._db.now(), operator)

    async def delete_data_source_config(self, operator: int | None, config_id: int) -> None:
        """deleteById 同时写 updater、update_time。"""
        async with self._db.session() as session, session.begin():
            await self._validate_exists(session, config_id)
            await repository.delete_by_ids(session, [config_id], self._db.now(), operator)

    async def delete_data_source_config_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """直接 deleteByIds：不存在的编号与 null 成员匹配不到行，空集合不执行。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_by_ids(session, ids, self._db.now(), operator)

    async def get_data_source_config(self, config_id: int) -> DataSourceConfig | None:
        """编号 0 为主库，其余从库里读（不存在为 None）。"""
        if config_id == ID_MASTER:
            return self._master
        async with self._db.session() as session:
            return await self.get_data_source_config_in(session, config_id)

    async def get_data_source_config_in(self, session: AsyncSession, config_id: int) -> DataSourceConfig | None:
        """同 get_data_source_config，在调用方已持有的会话里读取（持锁事务里不再向连接池取第二条连接）。"""
        if config_id == ID_MASTER:
            return self._master
        row = await repository.select_by_id(session, config_id)
        return None if row is None else self._decrypt(row)

    async def get_data_source_config_list(self) -> list[DataSourceConfig]:
        """主库在前，其余按编号顺序。"""
        async with self._db.session() as session:
            rows = await repository.select_list(session)
        configs = [self._decrypt(row) for row in rows]
        return configs if self._master is None else [self._master, *configs]

    @staticmethod
    async def _validate_exists(session: AsyncSession, config_id: int | None) -> int:
        if config_id is None or await repository.select_by_id(session, config_id) is None:
            raise ServiceException.of(DATA_SOURCE_CONFIG_NOT_EXISTS)
        return config_id


async def _validate_connection_ok(req: DataSourceConfigSaveReqVO) -> None:
    assert req.url is not None and req.username is not None and req.password is not None
    if not await is_connection_ok(req.url, req.username, req.password):
        raise ServiceException.of(DATA_SOURCE_CONFIG_NOT_OK)
