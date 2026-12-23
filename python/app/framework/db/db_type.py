"""数据库类型，对应 Java DbTypeEnum（对齐 MySQL、PostgreSQL、Oracle、SQL Server）；取值同 SQLAlchemy 方言名。"""

from __future__ import annotations

MYSQL = "mysql"
POSTGRESQL = "postgresql"
ORACLE = "oracle"
SQLSERVER = "mssql"
