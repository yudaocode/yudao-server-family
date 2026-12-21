"""代码生成，对应 Java CodegenServiceImpl、DatabaseTableServiceImpl（规则同 Go 参照
`internal/infra/codegen/service.go`）。

infra_codegen_table、infra_codegen_column 标注 @TenantIgnore，所有租户共用。数据库表结构经数据源配置（infra.datasource）
读取：编号 0 是本服务的主库（用本服务的连接池），其它数据源每次请求新建连接。
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import NOT_IMPLEMENTED, ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.db import Database
from app.framework.web.params import LongList
from app.infra.codegen import repository
from app.infra.codegen.builder import build_columns, build_table, is_master_template
from app.infra.codegen.engine import GenFile, UnsupportedTemplateError, execute
from app.infra.codegen.meta import (
    DbField,
    DbTable,
    DbTableInfo,
    MetaReader,
    db_type_of_url,
    equals_ignore_case,
    lower_first,
    remove_prefix,
    upper_first,
)
from app.infra.codegen.schemas import CodegenColumnSaveReqVO, CodegenTableSaveReqVO
from app.infra.datasource.jdbc import open_connection
from app.infra.datasource.service import ID_MASTER, DataSourceConfig, DataSourceConfigService
from app.infra.enums import (
    CODEGEN_COLUMN_NOT_EXISTS,
    CODEGEN_IMPORT_COLUMNS_NULL,
    CODEGEN_IMPORT_TABLE_NULL,
    CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE,
    CODEGEN_MASTER_TABLE_FIELD_DUPLICATE,
    CODEGEN_MASTER_TABLE_NAME_DUPLICATE,
    CODEGEN_MASTER_TABLE_NOT_EXISTS,
    CODEGEN_SUB_COLUMN_NOT_EXISTS,
    CODEGEN_SYNC_NONE_CHANGE,
    CODEGEN_TABLE_EXISTS,
    CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL,
    CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL,
    CODEGEN_TABLE_NOT_EXISTS,
    SCENE_ADMIN,
    TEMPLATE_MASTER_INNER,
    TEMPLATE_MASTER_NORMAL,
    TEMPLATE_SUB,
)

# yudao.codegen.front-type：新导入表的前端类型（20 Vue3 Element Plus）
FRONT_TYPE_DEFAULT = 20
# 同步、删除、修改的写事务：READ COMMITTED，先锁父表定义行（repository.lock_table），等到锁后看到最新提交的版本
_READ_COMMITTED = {"isolation_level": "READ COMMITTED"}
# 同步时表定义在读取表结构期间改了表名或数据源，按新定义重读的次数上限
_SYNC_ATTEMPTS = 3


class DataSourceNotFoundError(RuntimeError):
    """数据源配置不存在（Java Assert.notNull 的 IllegalArgumentException，系统异常）。"""


class DeleteListEmptyError(RuntimeError):
    """批量删除的编号集合为空：deleteByIds 不执行，随后按 table_id IN () 删除字段的 SQL 语法错误（系统异常）。"""


class SyncDefinitionChangedError(RuntimeError):
    """同步时表定义的表名或数据源在读取表结构期间反复变更（系统异常）。"""


@dataclass(frozen=True, slots=True)
class _TableRead:
    """一张待导入表的读取结果：Java 在事务里逐张读取、校验、插入，读取失败（系统异常）发生在该表的位置。"""

    info: DbTableInfo | None
    error: Exception | None = None


def _java_nullable(value: int | None) -> object:
    """错误文案里 Long 参数为 null 时 Java 输出 null。"""
    return "null" if value is None else value


def _connection_key(config: DataSourceConfig | None) -> tuple[str, str, str | None] | None:
    """同步复核用的连接内容：主库与不存在的配置为 None。"""
    return None if config is None else (config.url, config.username, config.password)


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
    async def _reader(
        self, data_source_config_id: int, config: DataSourceConfig | None = None
    ) -> AsyncIterator[MetaReader]:
        """打开数据源读取表结构。主库用本服务的连接池（只读，不开写事务）；其它数据源按配置新建连接，不存在、不是
        MySQL 或 PostgreSQL、连不上都按系统异常。config 是调用方已读出的该编号配置（同步复核要知道这次用的连接
        内容）。"""
        if data_source_config_id == ID_MASTER:
            async with self._db.session() as session:
                conn = await session.connection()

                async def fetch(sql: str, params: Sequence[Any]) -> list[tuple[Any, ...]]:
                    result = await conn.exec_driver_sql(sql, tuple(params))
                    return [tuple(row) for row in result]

                yield MetaReader(self._db.kind, fetch)
            return
        if config is None:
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
        self, operator: int | None, table: CodegenTableSaveReqVO, columns: Sequence[CodegenColumnSaveReqVO | None]
    ) -> None:
        """CodegenServiceImpl#updateCodegen：表不存在报错；子表模板时校验主表与关联字段；再按 updateById（null 字段不
        更新）更新表与各字段。字段不校验是否属于该表，编号为 null 的字段不更新；columns 的 null 成员跳过
        （BeanUtils.toBean 把 null 转成 null，convertList 再滤掉），子表模板的关联字段校验先遇到 null 成员时按 NPE
        （系统异常）。先锁表定义行（与同步、删除同一加锁顺序）。"""
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options=_READ_COMMITTED)
            if await repository.lock_table(session, table.id) is None:
                raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
            assert table.id is not None
            if table.template_type == TEMPLATE_SUB:
                if await repository.select_table(session, table.master_table_id) is None:
                    raise ServiceException.of(CODEGEN_MASTER_TABLE_NOT_EXISTS, _java_nullable(table.master_table_id))
                matched = False
                for column in columns:
                    if column is None or column.id is None:
                        # CollUtil.findOne 里 column.getId().equals(...)：null 成员或 null 编号时 NPE
                        raise RuntimeError("子表关联字段校验时字段或字段编号为 null")
                    if column.id == table.sub_join_column_id:
                        matched = True
                        break
                if not matched:
                    raise ServiceException.of(CODEGEN_SUB_COLUMN_NOT_EXISTS, _java_nullable(table.sub_join_column_id))
            now = self._db.now()
            await repository.update_table(session, table.id, table.values(), now, operator)
            for column in columns:
                if column is not None and column.id is not None:
                    await repository.update_column(session, column.id, column.values(), now, operator)

    async def sync_codegen_from_db(self, operator: int | None, table_id: int) -> None:
        """CodegenServiceImpl#syncCodegenFromDB：按库里的字段重建发生变化的字段。比较排序时库字段从 0 起、已导入字段
        从 1 起，所以已有字段每次都判为修改（全部删除后按库重建），与 Java 相同。

        表结构在写事务之外读取（外部数据源与主库连接池都不在持锁期间占用），写事务里先锁住并重新核对父表定义：读取期间
        表定义被删除时报不存在、不写字段（不会给已删除的表留下活动字段）；表名或数据源被修改时按新定义重读。按旧表名或
        旧数据源读取失败（连不上、表不存在、注释为空等）时同样先锁住复核：表定义已删除报不存在，已改名或换数据源按新定义
        重读，未变才报这次读取的错误。同一表定义的并发同步、删除在锁上串行，字段按最新提交的版本比较。

        外部数据源按编号复核之外还核对连接内容：读取期间同一编号的配置被原地修改（地址、用户名、密码）或删除时，同样
        按最新配置重读。持锁后的这次核对之后才提交的配置修改不影响本次同步（锁不覆盖数据源配置行）。"""
        for _ in range(_SYNC_ATTEMPTS):
            async with self._db.session() as session:
                table = await repository.select_table(session, table_id)
            if table is None:
                raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
            config_id = table["data_source_config_id"]
            config: DataSourceConfig | None = None
            info: DbTableInfo | None = None
            failure: Exception | None = None
            try:
                if config_id != ID_MASTER:
                    config = await self._data_sources.get_data_source_config(config_id)
                    if config is None:
                        raise DataSourceNotFoundError(f"数据源配置({config_id})不存在")
                async with self._reader(config_id, config) as reader:
                    read = await reader.get_table(table["table_name"])
                info = validate_table_info(read)
            except Exception as error:
                failure = error
            source = (table["table_name"], config_id, _connection_key(config))
            async with self._db.session() as session, session.begin():
                await session.connection(execution_options=_READ_COMMITTED)
                locked = await repository.lock_table(session, table_id)
                if locked is None:
                    raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
                locked_id = locked["data_source_config_id"]
                current = (
                    None
                    if locked_id == ID_MASTER
                    else await self._data_sources.get_data_source_config_in(session, locked_id)
                )
                if (locked["table_name"], locked_id, _connection_key(current)) != source:
                    continue  # 读取期间改了表名、数据源或该数据源的连接内容：本事务未写入，按新定义重读
                if failure is not None:
                    raise failure
                assert info is not None
                await self._sync_columns(session, operator, table_id, info)
                return
        raise SyncDefinitionChangedError(f"表定义({table_id})在同步期间反复变更表名或数据源")

    async def _sync_columns(
        self, session: AsyncSession, operator: int | None, table_id: int, info: DbTableInfo
    ) -> None:
        """在已锁住父表定义的事务里按表结构重建字段。"""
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
        added: list[DbField] = [field for field in info.fields if field.name not in by_name or field.name in modified]
        if not added and not delete_ids:
            raise ServiceException.of(CODEGEN_SYNC_NONE_CHANGE)
        now = self._db.now()
        for column_values in build_columns(table_id, added):
            await repository.insert_column(session, column_values, now, operator)
        if delete_ids:
            await repository.delete_columns(session, delete_ids, now, operator)

    async def delete_codegen(self, operator: int | None, table_id: int) -> None:
        """CodegenServiceImpl#deleteCodegen：表定义 deleteById（写 updater、update_time），字段按 table_id 条件删除
        （只改 deleted）。先锁表定义行，与同步同一加锁顺序：进行中的同步提交后再删，删除时一并删掉它新建的字段。"""
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options=_READ_COMMITTED)
            if await repository.lock_table(session, table_id) is None:
                raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
            await repository.delete_tables(session, [table_id], self._db.now(), operator)
            await repository.delete_columns_by_table_ids(session, [table_id])

    async def delete_codegen_list(self, operator: int | None, ids: LongList) -> None:
        """CodegenServiceImpl#deleteCodegenList：不校验是否存在；null 成员匹配不到行；空集合（`tableIds=`）按系统
        异常。先按编号升序锁住其中未删除的表定义行（与同步、单个删除同一加锁顺序）。"""
        if ids.empty:
            raise DeleteListEmptyError("代码生成批量删除的编号集合为空，删除字段时生成的 IN () 语法错误")
        if not ids.values:
            return  # 只有 null 成员：两条 SQL 都匹配不到行
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options=_READ_COMMITTED)
            await repository.lock_tables(session, ids.values)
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

    async def generation_codes(self, table_id: int) -> list[GenFile]:
        """CodegenServiceImpl#generationCodes：校验表与字段存在、主表的子表与关联字段，取数据源的数据库类型，再生成
        代码（engine.py；主表模板时把各子表及其字段一并传入）。数据源不存在时 Java 取 getUrl 空指针，按系统异常；不支持
        的前端与模板类型（树表、其它前端）在这些校验之后返回「功能未实现」。"""
        sub_columns_list: list[list[RowMapping]] = []
        async with self._db.session() as session:
            table = await repository.select_table(session, table_id)
            if table is None:
                raise ServiceException.of(CODEGEN_TABLE_NOT_EXISTS)
            columns = await repository.select_columns(session, table_id)
            if not columns:
                raise ServiceException.of(CODEGEN_COLUMN_NOT_EXISTS)
            sub_tables: list[RowMapping] = []
            if is_master_template(table["template_type"]):
                sub_tables = await repository.select_sub_tables(session, table_id, TEMPLATE_SUB)
                if not sub_tables:
                    raise ServiceException.of(CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE)
                for sub in sub_tables:
                    sub_columns = await repository.select_columns(session, sub["id"])
                    if not any(column["id"] == sub["sub_join_column_id"] for column in sub_columns):
                        raise ServiceException.of(CODEGEN_SUB_COLUMN_NOT_EXISTS, sub["id"])
                    sub_columns_list.append(sub_columns)
        config = await self._data_sources.get_data_source_config(table["data_source_config_id"])
        if config is None:
            raise DataSourceNotFoundError(f"数据源({table['data_source_config_id']}) 不存在，无法取数据库类型")
        if sub_tables:
            validate_master_symbols(table, columns, sub_tables)
        try:
            return execute(
                db_type_of_url(config.url),
                dict(table),
                [dict(column) for column in columns],
                [dict(sub) for sub in sub_tables],
                [[dict(column) for column in sub_columns] for sub_columns in sub_columns_list],
            )
        except UnsupportedTemplateError:
            raise ServiceException.of(NOT_IMPLEMENTED) from None


def validate_master_symbols(table: RowMapping, columns: Sequence[RowMapping], sub_tables: Sequence[RowMapping]) -> None:
    """CodegenEngine#initBindingMap 对主子表的命名检查：子表规范化类名与主表、其它子表重复（013）；MASTER_NORMAL、
    MASTER_INNER 时子表属性名与主表字段重复（014）。"""
    simple = table["class_name"]
    if not equals_ignore_case(table["class_name"], table["module_name"]):
        simple = remove_prefix(table["class_name"], upper_first(table["module_name"]))
    symbols = {simple}
    merge = table["template_type"] in (TEMPLATE_MASTER_NORMAL, TEMPLATE_MASTER_INNER)
    fields = {column["java_field"] for column in columns} if merge else set()
    for sub in sub_tables:
        name = remove_prefix(sub["class_name"], upper_first(sub["module_name"]))
        if name in symbols:
            raise ServiceException.of(CODEGEN_MASTER_TABLE_NAME_DUPLICATE, name)
        symbols.add(name)
        field = lower_first(name) + ("s" if sub["sub_join_many"] else "")
        if merge:
            if field in fields:
                raise ServiceException.of(CODEGEN_MASTER_TABLE_FIELD_DUPLICATE, field)
            fields.add(field)
