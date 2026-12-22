package db

// DbType DbTypeEnum：数据库类型。Go 只编入 MySQL、PostgreSQL、SQL Server 三种驱动，只对齐这三项，取值为 Java 的 productName。
type DbType string

const (
	DbTypeMySQL      DbType = "MySQL"
	DbTypePostgreSQL DbType = "PostgreSQL"
	DbTypeSQLServer  DbType = "Microsoft SQL Server"
)
