"""代码生成，对应 Java CodegenServiceImpl、DatabaseTableServiceImpl（规则同 Go 参照
`internal/infra/codegen/service.go`）。

infra_codegen_table、infra_codegen_column 标注 @TenantIgnore，所有租户共用。数据库表结构经数据源配置（infra.db）读取：
编号 0 是本服务的主库（用本服务的连接池），其它数据源每次请求新建连接。
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.db import Database
from app.framework.exception import ServiceException
from app.framework.page import PageParam, PageResult
from app.framework.web.params import LongList
from app.infra.codegen import repository
from app.infra.codegen.builder import SCENE_ADMIN, TEMPLATE_SUB, build_columns, build_table
from app.infra.codegen.meta import DbField, DbTable, DbTableInfo, MetaReader
from app.infra.codegen.schemas import CodegenColumnSaveReqVO, CodegenTableSaveReqVO
from app.infra.db.jdbc import open_connection
from app.infra.db.service import ID_MASTER, DataSourceConfigService
from app.infra.error_code import (
    CODEGEN_IMPORT_COLUMNS_NULL,
    CODEGEN_IMPORT_TABLE_NULL,
    CODEGEN_MASTER_TABLE_NOT_EXISTS,
    CODEGEN_SUB_COLUMN_NOT_EXISTS,
    CODEGEN_SYNC_NONE_CHANGE,
    CODEGEN_TABLE_EXISTS,
    CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL,
    CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL,
    CODEGEN_TABLE_NOT_EXISTS,
)

# yudao.codegen.front-type：新导入表的前端类型（20 Vue3 Element Plus）
FRONT_TYPE_DEFAULT = 20


class DataSourceNotFoundError(RuntimeError):
    """数据源配置不存在（Java Assert.notNull 的 IllegalArgumentException，系统异常）。"""


class DeleteListEmptyError(RuntimeError):
    """批量删除的编号集合为空：deleteByIds 不执行，随后按 table_id IN () 删除字段的 SQL 语法错误（系统异常）。"""


@dataclass(frozen=True, slots=True)
class _TableRead:
    """一张待导入表的读取结果：Java 在事务里逐张读取、校验、插入，读取失败（系统异常）发生在该表的位置。"""

    info: DbTableInfo | None
    error: Exception | None = None


def _java_nullable(value: int | None) -> object:
    """错误文案里 Long 参数为 null 时 Java 输出 null。"""
    return "null" if value is None else value


def validate_table_info(info: DbTableInfo | None) -> DbTableInfo:
    """CodegenServiceImpl#validateTableInfo：表不存在、表注释为空、没有字段、第一个注释为空的字段。"""
    if info is None:
        raise ServiceException.of(CODEGEN_IMPORT_TABLE_NULL)
    if info.comment == "":
        raise ServiceException.of(CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL)
    if not info.fields:
        raise ServiceException.of(CODEGEN_IMPORT_COLUMNS_NULL)
    for field in info.fields:
        if field.comment == "":
            raise ServiceException.of(CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL, field.name)
    return info


class CodegenService:
    def __init__(self, database: Database, data_sources: DataSourceConfigService) -> None:
        self._db = database
        self._data_sources = data_sources

    @contextlib.asynccontextmanager
    async def _reader(self, data_source_config_id: int) -> AsyncIterator[MetaReader]:
        """打开数据源读取表结构。主库用本服务的连接池（只读，不开写事务）；其它数据源按配置新建连接，不存在、不是
        MySQL 或 PostgreSQL、连不上都按系统异常。"""
        if data_source_config_id == ID_MASTER:
            async with self._db.session() as session:
                conn = await session.connection()

                async def fetch(sql: str, params: Sequence[Any]) -> list[tuple[Any, ...]]:
                    result = await conn.exec_driver_sql(sql, tuple(params))
                    return [tuple(row) for row in result]

                yield MetaReader(self._db.kind, fetch)
            return
        config = await self._data_sources.get_data_source_config(data_source_config_id)
        if config is None:
            raise DataSourceNotFoundError(f"数据源配置({data_source_config_id})不存在")
        async with open_connection(config.url, config.username, config.password) as jdbc:
            yield MetaReader(jdbc.kind, jdbc.fetch)

    async def get_database_table_list(
        self, data_source_config_id: int, name: str | None, comment: str | None
    ) -> list[DbTable]:
        """CodegenServiceImpl#getDatabaseTableList：表名、注释按 String#contains（区分大小写）过滤，再去掉该数据源已
        导入（未删除）的表，表名精确相等才算。"""
        async with self._reader(data_source_config_id) as reader:
            tables = await reader.list_tables()
        imported = {row["table_name"] for row in await self.get_codegen_table_list(data_source_config_id)}
        return [
            table
            for table in tables
            if (not name or name in table.name)
            and (not comment or comment in table.comment)
            and table.name not in imported
        ]

    async def create_codegen_list(
        self, operator: int | None, author: str | None, data_source_config_id: int, table_names: Sequence[str]
    ) -> list[int]:
        """CodegenServiceImpl#createCodegenList：整个请求一个事务，逐张导入，任一张失败全部回滚。表结构先在事务外读完
        （主库与本服务共用连接池，单连接时事务内再取连接会互相等待），按原顺序处理时再报读取错误。"""
        reads: list[_TableRead] = []
        if table_names:
            async with self._reader(data_source_config_id) as reader:
                for table_name in table_names:
                    try:
                        reads.append(_TableRead(await reader.get_table(table_name)))
                    except Exception as error:
                        reads.append(_TableRead(None, error))
                        break  # 之后的表不会被处理到
        ids: list[int] = []
        async with self._db.session() as session, session.begin():
            for read in reads:
                if read.error is not None:
                    raise read.error
                ids.append(await self._create_codegen(session, operator, author, data_source_config_id, read.info))
        return ids

    async def _create_codegen(
        self,
        session: AsyncSession,
        operator: int | None,
        author: str | None,
        data_source_config_id: int,
        read: DbTableInfo | None,
    ) -> int:
        """CodegenServiceImpl#createCodegen0：校验、查重后插入表与字段；表没有主键时把第一列设为主键（该列的增删改查
        默认值仍按非主键计算）。"""
        info = validate_table_info(read)
        if await repository.select_table_by_name(session, info.name, data_source_config_id) is not None:
            raise ServiceException.of(CODEGEN_TABLE_EXISTS)
        now = self._db.now()
        table = {
            **build_table(info),
            "data_source_config_id": data_source_config_id,
            "scene": SCENE_ADMIN,
            "front_type": FRONT_TYPE_DEFAULT,
            "author": author,
        }
        table_id = await repository.insert_table(session, table, now, operator)
        columns = build_columns(table_id, info.fields)
        if not info.have_primary_key:
            columns[0]["primary_key"] = True
        for column in columns:
            await repository.insert_column(session, column, now, operator)
        return table_id

    async def update_codegen(
        self, operator: int | None, table: CodegenTableSaveReqVO, columns: Sequence[CodegenColumnSaveReqVO]
    ) -> None:
        """CodegenServiceImpl#updateCodegen：表不存在报错；子表模板时校验主表与关联字段；再按 updateById（null 字段不
        更新）更新表与各字段。字段不校验是否属于该表，编号为 null 的字段不更新。"""
        async with self._db.session() as session, session.begin():
            if await repository.select_table(session, table.id) is None:
                raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
            assert table.id is not None
            if table.template_type == TEMPLATE_SUB:
                if await repository.select_table(session, table.master_table_id) is None:
                    raise ServiceException.of(CODEGEN_MASTER_TABLE_NOT_EXISTS, _java_nullable(table.master_table_id))
                matched = False
                for column in columns:
                    if column.id is None:
                        # column.getId().equals(...) 遇到 null 编号时 NPE
                        raise RuntimeError("子表关联字段校验时字段编号为 null")
                    if column.id == table.sub_join_column_id:
                        matched = True
                        break
                if not matched:
                    raise ServiceException.of(CODEGEN_SUB_COLUMN_NOT_EXISTS, _java_nullable(table.sub_join_column_id))
            now = self._db.now()
            await repository.update_table(session, table.id, table.values(), now, operator)
            for column in columns:
                if column.id is not None:
                    await repository.update_column(session, column.id, column.values(), now, operator)

    async def sync_codegen_from_db(self, operator: int | None, table_id: int) -> None:
        """CodegenServiceImpl#syncCodegenFromDB：按库里的字段重建发生变化的字段。比较排序时库字段从 0 起、已导入字段
        从 1 起，所以已有字段每次都判为修改（全部删除后按库重建），与 Java 相同。"""
        async with self._db.session() as session:
            table = await repository.select_table(session, table_id)
        if table is None:
            raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
        async with self._reader(table["data_source_config_id"]) as reader:
            read = await reader.get_table(table["table_name"])
        info = validate_table_info(read)
        async with self._db.session() as session, session.begin():
            existing = await repository.select_columns(session, table_id)
            by_name: dict[str, RowMapping] = {}
            for column in existing:
                by_name.setdefault(column["column_name"], column)  # convertMap 重复键保留第一个
            modified: set[str] = set()
            for index, field in enumerate(info.fields):
                found = by_name.get(field.name)
                if found is None:
                    continue
                same = (
                    field.jdbc_type == found["data_type"]
                    and field.nullable == bool(found["nullable"])
                    and field.key_flag == bool(found["primary_key"])
                    and field.comment == found["column_comment"]
                )
                if not same or found["ordinal_position"] != index:
                    modified.add(field.name)
            db_names = {field.name for field in info.fields}
            delete_ids = [
                column["id"]
                for column in existing
                if column["column_name"] not in db_names or column["column_name"] in modified
            ]
            added: list[DbField] = [
                field for field in info.fields if field.name not in by_name or field.name in modified
            ]
            if not added and not delete_ids:
                raise ServiceException.of(CODEGEN_SYNC_NONE_CHANGE)
            now = self._db.now()
            for column_values in build_columns(table_id, added):
                await repository.insert_column(session, column_values, now, operator)
            if delete_ids:
                await repository.delete_columns(session, delete_ids, now, operator)

    async def delete_codegen(self, operator: int | None, table_id: int) -> None:
        """CodegenServiceImpl#deleteCodegen：表定义 deleteById（写 updater、update_time），字段按 table_id 条件删除
        （只改 deleted）。"""
        async with self._db.session() as session, session.begin():
            if await repository.select_table(session, table_id) is None:
                raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
            await repository.delete_tables(session, [table_id], self._db.now(), operator)
            await repository.delete_columns_by_table_ids(session, [table_id])

    async def delete_codegen_list(self, operator: int | None, ids: LongList) -> None:
        """CodegenServiceImpl#deleteCodegenList：不校验是否存在；null 成员匹配不到行；空集合（`tableIds=`）按系统
        异常。"""
        if ids.empty:
            raise DeleteListEmptyError("代码生成批量删除的编号集合为空，删除字段时生成的 IN () 语法错误")
        if not ids.values:
            return  # 只有 null 成员：两条 SQL 都匹配不到行
        async with self._db.session() as session, session.begin():
            await repository.delete_tables(session, ids.values, self._db.now(), operator)
            await repository.delete_columns_by_table_ids(session, ids.values)

    async def get_codegen_table_list(self, data_source_config_id: int) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_tables_by_data_source(session, data_source_config_id)

    async def get_codegen_table_page(
        self,
        page: PageParam,
        table_name: str | None,
        table_comment: str | None,
        class_name: str | None,
        create_time: tuple[datetime | None, datetime | None],
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_table_page(session, page, table_name, table_comment, class_name, create_time)

    async def get_codegen_detail(self, table_id: int) -> tuple[RowMapping | None, list[RowMapping]]:
        """表不存在时表为 None、字段照常查询（BeanUtils.toBean(null) 为 null，不报错）。"""
        async with self._db.session() as session:
            table = await repository.select_table(session, table_id)
            return table, await repository.select_columns(session, table_id)
