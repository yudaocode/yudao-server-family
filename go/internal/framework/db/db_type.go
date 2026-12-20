package db

// DbType DbTypeEnum：数据库类型。Go 只编入 MySQL、PostgreSQL 两种驱动，只对齐这两项，取值为 Java 的 name。
type DbType string

const (
	DbTypeMySQL      DbType = "MySQL"
	DbTypePostgreSQL DbType = "PostgreSQL"
)
