"""各数据库的 SQLAlchemy 方言：只补 SQLAlchemy 自带方言与芋道建表脚本、行锁语义不一致的地方。由 database.py 按名称登记，
用到时才导入。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection
from sqlalchemy.dialects.mssql.base import MSExecutionContext, MSSQLCompiler
from sqlalchemy.dialects.mssql.mssqlpython import MSDialect_mssqlpython
from sqlalchemy.dialects.oracle.oracledb import OracleDialectAsync_oracledb
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg

from app.framework.db.db_type import SQLSERVER
from app.framework.db.threaded import ThreadedDialect


class YudaoPostgresDialect(PGDialect_asyncpg):
    """金仓 PG 模式的 version() 返回产品版本，按 server_version_num 读取 PostgreSQL 兼容版本。"""

    supports_statement_cache = True

    def _get_server_version_info(self, connection: Connection) -> tuple[int, ...]:
        version = int(connection.exec_driver_sql("SHOW server_version_num").scalar_one())
        major, minor = divmod(version, 10000)
        return (major, minor) if major >= 10 else (major, *divmod(minor, 100))


class YudaoOracleDialect(OracleDialectAsync_oracledb):
    """yudao 的 Oracle 脚本用 number(1) 存布尔：23 及以上版本也按数字比较，不用 SQLAlchemy 默认启用的原生 BOOLEAN。"""

    supports_statement_cache = True

    def initialize(self, connection: Connection) -> None:
        super().initialize(connection)  # type: ignore[no-untyped-call]
        self.supports_native_boolean = False


# 更新锁持有到事务结束，与 FOR UPDATE 一样阻塞其它事务的加锁读与修改
_SQL_SERVER_LOCK_HINT = "WITH (UPDLOCK, ROWLOCK)"


class YudaoSqlServerCompiler(MSSQLCompiler):
    """SQL Server 没有 FOR UPDATE，SQLAlchemy 编译时直接忽略；这里改为给 FROM 里的表加更新锁提示，FOR SHARE 同样处理。
    加锁查询都是单表查询，联表查询需要加锁时要另行处理。"""

    def visit_select(self, select_stmt: Any, *args: Any, **kwargs: Any) -> str:
        if select_stmt._for_update_arg is not None and not select_stmt._hints:
            for table in select_stmt.get_final_froms():
                select_stmt = select_stmt.with_hint(table, _SQL_SERVER_LOCK_HINT, SQLSERVER)
        sql: str = super().visit_select(select_stmt, *args, **kwargs)  # type: ignore[no-untyped-call]
        return sql


class YudaoSqlServerExecutionContext(MSExecutionContext):
    """带编号插入自增列时，SQLAlchemy 会自动执行 SET IDENTITY_INSERT ON 把编号写进去。Java 直接插入，由 SQL Server
    报错（544），这里不自动打开，同样按系统异常。"""

    @property
    def _enable_identity_insert(self) -> bool:
        return False

    @_enable_identity_insert.setter
    def _enable_identity_insert(self, value: bool) -> None:
        pass


class YudaoSqlServerDialect(ThreadedDialect, MSDialect_mssqlpython):
    """微软 mssql-python 驱动（自带 ODBC 驱动，只有同步接口）经线程适配使用。"""

    driver_module = "mssql_python"
    supports_statement_cache = True
    statement_compiler = YudaoSqlServerCompiler
    execution_ctx_cls = YudaoSqlServerExecutionContext
