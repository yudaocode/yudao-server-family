package db

import (
	"fmt"
	"net/url"
	"strings"
	"time"

	"github.com/golang-sql/civil"
	gormsqlserver "gorm.io/driver/sqlserver"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
	"gorm.io/gorm/logger"
)

// OpenSQLServer 按 `sqlserver://用户:密码@主机:端口/库名[?参数]` 打开连接池，最多 maxOpen 个连接。datetime2 按 loc 的
// 墙上时间读取与写入，与 MySQL datetime 相同（Java 服务端时区）。参数原样交给 go-mssqldb，如 encrypt。
func OpenSQLServer(rawURL string, loc *time.Location, maxOpen int) (*gorm.DB, error) {
	dsn, password, err := sqlServerDSN(rawURL, loc)
	if err != nil {
		return nil, err
	}
	gdb, err := gorm.Open(newSQLServerDialector(gormsqlserver.Config{DSN: dsn}, loc), &gorm.Config{
		Logger:                                   logger.Discard,
		SkipDefaultTransaction:                   true,
		DisableForeignKeyConstraintWhenMigrating: true,
	})
	if err != nil {
		return nil, fmt.Errorf("连接 SQL Server 失败: %s", redactURLError(err, password))
	}
	sqlDB, err := gdb.DB()
	if err != nil {
		return nil, err
	}
	sqlDB.SetMaxOpenConns(maxOpen)
	sqlDB.SetMaxIdleConns(min(10, maxOpen))
	sqlDB.SetConnMaxLifetime(30 * time.Minute)
	return gdb, nil
}

// sqlServerDSN go-mssqldb 的地址把路径当实例名，库名写在 database 参数里；timezone 是读取 datetime2 使用的时区。
func sqlServerDSN(rawURL string, loc *time.Location) (dsn, password string, err error) {
	parsed, err := url.Parse(rawURL)
	if err != nil || parsed.Scheme != "sqlserver" || parsed.Host == "" {
		return "", "", fmt.Errorf("数据库地址格式应为 sqlserver://用户:密码@主机:端口/库名")
	}
	database := strings.TrimPrefix(parsed.Path, "/")
	if database == "" {
		return "", "", fmt.Errorf("数据库地址缺少库名")
	}
	query := parsed.Query()
	query.Set("database", database)
	query.Set("timezone", loc.String())
	parsed.Path, parsed.RawPath, parsed.RawQuery = "", "", query.Encode()
	if parsed.User != nil {
		password, _ = parsed.User.Password()
	}
	return parsed.String(), password, nil
}

// IsSQLServer 连接是否为 SQL Server。
func IsSQLServer(gdb *gorm.DB) bool {
	return gdb.Dialector.Name() == "sqlserver"
}

// sqlServerDialector 在 GORM 官方方言上补两处：时间参数的类型、行锁的写法。
type sqlServerDialector struct {
	*gormsqlserver.Dialector
	loc *time.Location
}

func newSQLServerDialector(config gormsqlserver.Config, loc *time.Location) *sqlServerDialector {
	return &sqlServerDialector{Dialector: &gormsqlserver.Dialector{Config: &config}, loc: loc}
}

// Initialize 行锁写成表提示：SQL Server 没有 FOR UPDATE、FOR SHARE。两种提示都把锁保持到事务结束。更新锁用 XLOCK：
// UPDLOCK 与共享锁相容，删套餐不会等正在创建的租户提交。
func (d *sqlServerDialector) Initialize(gdb *gorm.DB) error {
	if err := d.Dialector.Initialize(gdb); err != nil {
		return err
	}
	gdb.ClauseBuilders["FROM"] = func(c clause.Clause, builder clause.Builder) {
		builder.WriteString("FROM ")
		c.Expression.Build(builder)
		locking, ok := builder.(*gorm.Statement).Clauses["FOR"].Expression.(clause.Locking)
		if !ok {
			return
		}
		if locking.Strength == clause.LockingStrengthShare {
			builder.WriteString(" WITH (REPEATABLEREAD, ROWLOCK)")
			return
		}
		builder.WriteString(" WITH (XLOCK, ROWLOCK)")
	}
	gdb.ClauseBuilders["FOR"] = func(clause.Clause, clause.Builder) {}
	return nil
}

// BindVarTo 驱动把 time.Time 按 datetimeoffset 发送，与 datetime2 列比较时按 UTC 换算，相差一个时区；
// 改为发送 loc 的墙上时间（datetime2）。
func (d *sqlServerDialector) BindVarTo(writer clause.Writer, stmt *gorm.Statement, v any) {
	switch value := v.(type) {
	case time.Time:
		stmt.Vars[len(stmt.Vars)-1] = civil.DateTimeOf(value.In(d.loc))
	case *time.Time:
		if value != nil {
			stmt.Vars[len(stmt.Vars)-1] = civil.DateTimeOf(value.In(d.loc))
		}
	}
	d.Dialector.BindVarTo(writer, stmt, v)
}
