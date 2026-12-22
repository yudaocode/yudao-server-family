package db

import (
	"context"
	"fmt"
	"net/url"
	"reflect"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
	"github.com/jackc/pgx/v5/stdlib"
	gormpostgres "gorm.io/driver/postgres"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
)

// Open 按连接串的协议打开连接池：`mysql://` 为 MySQL，`postgres://`、`postgresql://` 为 PostgreSQL，`sqlserver://` 为
// SQL Server。
func Open(rawURL string, loc *time.Location, maxOpen int) (*gorm.DB, error) {
	scheme, _, _ := strings.Cut(rawURL, "://")
	switch scheme {
	case "postgres", "postgresql":
		return OpenPostgres(rawURL, loc, maxOpen)
	case "sqlserver":
		return OpenSQLServer(rawURL, loc, maxOpen)
	default:
		return OpenMySQL(rawURL, loc, maxOpen)
	}
}

// OpenPostgres 按 `postgres://用户:密码@主机:端口/库名` 打开连接池，最多 maxOpen 个连接。timestamp（不带时区）按 loc
// 的墙上时间读取与写入，与 MySQL datetime 相同（Java 服务端时区）。
func OpenPostgres(rawURL string, loc *time.Location, maxOpen int) (*gorm.DB, error) {
	config, err := postgresConfig(rawURL)
	if err != nil {
		return nil, err
	}
	sqlDB := stdlib.OpenDB(*config, stdlib.OptionAfterConnect(func(_ context.Context, conn *pgx.Conn) error {
		RegisterTimestamp(conn.TypeMap(), loc)
		return nil
	}))
	sqlDB.SetMaxOpenConns(maxOpen)
	sqlDB.SetMaxIdleConns(min(10, maxOpen))
	sqlDB.SetConnMaxLifetime(30 * time.Minute)
	gdb, err := gorm.Open(gormpostgres.New(gormpostgres.Config{Conn: sqlDB}), &gorm.Config{
		Logger:                                   logger.Discard,
		SkipDefaultTransaction:                   true,
		DisableForeignKeyConstraintWhenMigrating: true,
	})
	if err != nil {
		_ = sqlDB.Close()
		return nil, fmt.Errorf("连接 PostgreSQL 失败: %s", redactURLError(err, config.Password))
	}
	return gdb, nil
}

func postgresConfig(rawURL string) (*pgx.ConnConfig, error) {
	parsed, err := url.Parse(rawURL)
	if err != nil || (parsed.Scheme != "postgres" && parsed.Scheme != "postgresql") || parsed.Host == "" {
		return nil, fmt.Errorf("数据库地址格式应为 postgres://用户:密码@主机:端口/库名")
	}
	if strings.TrimPrefix(parsed.Path, "/") == "" {
		return nil, fmt.Errorf("数据库地址缺少库名")
	}
	config, err := pgx.ParseConfig(rawURL)
	if err != nil {
		return nil, fmt.Errorf("数据库地址格式应为 postgres://用户:密码@主机:端口/库名")
	}
	return config, nil
}

func redactURLError(err error, password string) string {
	text := err.Error()
	if password != "" {
		text = strings.ReplaceAll(text, password, "***")
	}
	return text
}

// IsPostgres 连接是否为 PostgreSQL。
func IsPostgres(gdb *gorm.DB) bool {
	return gdb.Dialector.Name() == "postgres"
}

// FindInSet yudao MyBatisUtils#findInSet：值（一个 `?` 参数）是否为逗号分隔列 column 的一项，模板取自
// DbTypeEnum（MySQL `FIND_IN_SET(?, 列) <> 0`，PostgreSQL `POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || 列 || ',') > 0`，
// SQL Server `CHARINDEX(',' + CAST(? AS varchar(255)) + ',', ',' + 列 + ',') > 0`）。
func FindInSet(gdb *gorm.DB, column string) string {
	if IsPostgres(gdb) {
		return "POSITION(',' || CAST(? AS VARCHAR) || ',' IN ',' || " + column + " || ',') > 0"
	}
	if IsSQLServer(gdb) {
		return "CHARINDEX(',' + CAST(? AS varchar(255)) + ',', ',' + " + column + " + ',') > 0"
	}
	return "FIND_IN_SET(?, " + column + ") <> 0"
}

// sequenceOverrides `@KeySequence` 不是「<表名>_seq」的实体（9be291b 只有 OAuth2RefreshTokenDO：与访问令牌共用
// system_oauth2_access_token_seq，system_oauth2_refresh_token_seq 不被 Java 使用）。
var sequenceOverrides = map[string]string{
	"system_oauth2_refresh_token": "system_oauth2_access_token_seq",
}

// sequenceName 表 table 主键取值的序列。
func sequenceName(table string) string {
	if name, ok := sequenceOverrides[table]; ok {
		return name
	}
	return table + "_seq"
}

// assignSequenceID PostgreSQL 上 Java 实体为 `IdType.INPUT` + `@KeySequence`（除 sequenceOverrides 外都是
// 「<表名>_seq」）：MyBatis SelectKeyGenerator 在插入前无条件取 `nextval` 覆盖主键（请求里带的编号也被覆盖）。row 的
// ID 字段写入取到的值。
func assignSequenceID(tx *gorm.DB, table string, row reflect.Value) error {
	field := row.FieldByName("ID")
	if !field.IsValid() || field.Kind() != reflect.Int64 || !field.CanSet() {
		return fmt.Errorf("表 %s 的实体没有 int64 主键字段 ID", table)
	}
	var id int64
	if err := tx.Session(&gorm.Session{NewDB: true}).Raw("SELECT nextval(?)", sequenceName(table)).Scan(&id).Error; err != nil {
		return err
	}
	field.SetInt(id)
	return nil
}

// RegisterTimestamp 让 timestamp（不带时区）按 loc 的墙上时间读写：pgx 默认的 TimestampCodec 写入时保留
// time.Time 自身时区的墙上时间，这里先换到 loc 再写；读取按 loc 解释墙上时间。
func RegisterTimestamp(m *pgtype.Map, loc *time.Location) {
	m.RegisterType(&pgtype.Type{Name: "timestamp", OID: pgtype.TimestampOID,
		Codec: &locTimestampCodec{TimestampCodec: pgtype.TimestampCodec{ScanLocation: loc}, loc: loc}})
}

type locTimestampCodec struct {
	pgtype.TimestampCodec
	loc *time.Location
}

func (c *locTimestampCodec) PlanEncode(m *pgtype.Map, oid uint32, format int16, value any) pgtype.EncodePlan {
	switch value.(type) {
	case time.Time, *time.Time:
		inner := c.TimestampCodec.PlanEncode(m, oid, format, pgtype.Timestamp{})
		if inner == nil {
			return nil
		}
		return &locTimestampPlan{inner: inner, loc: c.loc}
	}
	return c.TimestampCodec.PlanEncode(m, oid, format, value)
}

type locTimestampPlan struct {
	inner pgtype.EncodePlan
	loc   *time.Location
}

func (p *locTimestampPlan) Encode(value any, buf []byte) ([]byte, error) {
	var t time.Time
	switch v := value.(type) {
	case time.Time:
		t = v
	case *time.Time:
		if v == nil {
			return nil, nil
		}
		t = *v
	}
	// pgx 的二进制编码按整微秒截断纳秒；PgJDBC（TimestampUtils 写 LocalDateTime 文本）先四舍五入到微秒（.9999995 进位到
	// 下一秒），PostgreSQL 再存微秒。先按微秒舍入（time.Round 的半数向上）再交给 pgx，与 Java 写入的值一致。
	return p.inner.Encode(pgtype.Timestamp{Time: t.Round(time.Microsecond).In(p.loc), Valid: true}, buf)
}
