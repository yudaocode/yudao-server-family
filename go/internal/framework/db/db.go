// Package db 是与业务表无关的数据库辅助：连接、逻辑删除与主键写入的统一入口、bit(1) 列类型和启动时的只读结构检查。
//
// GORM 只当查询构造用：不启用 AutoMigrate，不用 gorm.DeletedAt，不注册改写查询的全局回调或插件。
package db

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"fmt"
	"net/url"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"
	gormmysql "gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
)

// ReadCommitted 事务选项：MySQL 默认 REPEATABLE_READ 沿用首次一致性读的快照，等锁之后的普通查询仍看不到期间已提交的行。
// Java 在用户状态更新、单删、批删上声明 Isolation.READ_COMMITTED；Go 另在套餐、租户套餐变更与角色菜单分配上使用，
// 让等到锁之后的查询读到对方已提交的授权。
var ReadCommitted = &sql.TxOptions{Isolation: sql.LevelReadCommitted}

// DefaultMaxOpenConns 连接池默认上限。
const DefaultMaxOpenConns = 20

// OpenMySQL 按 `mysql://用户:密码@主机:端口/库名` 打开连接池，最多 maxOpen 个连接。datetime 按 loc 解析与写入
// （与 Java 服务端时区一致）。
func OpenMySQL(rawURL string, loc *time.Location, maxOpen int) (*gorm.DB, error) {
	config, err := mysqlConfig(rawURL, loc)
	if err != nil {
		return nil, err
	}
	gdb, err := gorm.Open(gormmysql.New(gormmysql.Config{DSNConfig: config}), &gorm.Config{
		Logger:                                   logger.Discard,
		SkipDefaultTransaction:                   true,
		DisableAutomaticPing:                     false,
		DisableForeignKeyConstraintWhenMigrating: true,
	})
	if err != nil {
		return nil, fmt.Errorf("连接 MySQL 失败: %w", err)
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

func mysqlConfig(rawURL string, loc *time.Location) (*mysql.Config, error) {
	parsed, err := url.Parse(rawURL)
	if err != nil || parsed.Scheme != "mysql" || parsed.Host == "" {
		return nil, fmt.Errorf("数据库地址格式应为 mysql://用户:密码@主机:端口/库名")
	}
	config := mysql.NewConfig()
	config.Net = "tcp"
	config.Addr = parsed.Host
	config.DBName = strings.TrimPrefix(parsed.Path, "/")
	if parsed.User != nil {
		config.User = parsed.User.Username()
		config.Passwd, _ = parsed.User.Password()
	}
	config.ParseTime = true
	config.Loc = loc
	config.Collation = "utf8mb4_unicode_ci"
	config.Params = map[string]string{"charset": "utf8mb4"}
	if config.DBName == "" {
		return nil, fmt.Errorf("数据库地址缺少库名")
	}
	return config, nil
}

// NotDeleted 追加逻辑删除条件 `表.deleted = 0`（MySQL bit(1)，PostgreSQL int2 都适用）。
func NotDeleted(query *gorm.DB, table string) *gorm.DB {
	return query.Where(table + ".deleted = 0")
}

// MarkDeleted 逻辑删除：只改 deleted 列（与 MyBatis-Plus 逻辑删除的 UPDATE 一致），并且只改未删除的行。
// 返回受影响的行数。
func MarkDeleted(query *gorm.DB, table string) (int64, error) {
	result := NotDeleted(query, table).Update("deleted", 1)
	return result.RowsAffected, result.Error
}

// MarkDeletedBy 逻辑删除并按 DefaultDBFieldHandler#updateFill 补 update_time 与 updater：实体继承 BaseDO 时，
// MyBatis-Plus 3.5.18.1 的 deleteById、deleteByIds 生成 `SET updater=?, update_time=?, deleted=1 ... AND deleted=0`
// （output/go/mybatis-delete-fill.Q22kUJ 实测）。填充列无条件出现在 SET 里：匿名请求（operator 为 nil）写 SQL NULL
// （Java 9be291b8 双库实跑：过期刷新令牌的 deleteById）。只改未删除的行，返回受影响的行数。
// 按条件删除（delete(Wrapper)，如 deleteByRefreshToken、deleteListByRoleId）不填充，用 MarkDeleted。
func MarkDeletedBy(query *gorm.DB, table string, operator *int64) (int64, error) {
	values := map[string]any{"deleted": 1, "update_time": time.Now(), "updater": nil}
	if operator != nil {
		values["updater"] = strconv.FormatInt(*operator, 10)
	}
	result := NotDeleted(query, table).Updates(values)
	return result.RowsAffected, result.Error
}

// Insert 插入一行并回填主键。MySQL 用 AUTO_INCREMENT，SQL Server 用 IDENTITY；PostgreSQL 先取 `<表名>_seq` 的下一个值写入 ID（见 assignSequenceID）。
func Insert(tx *gorm.DB, table string, row any) error {
	if IsPostgres(tx) {
		value := reflect.ValueOf(row)
		if value.Kind() != reflect.Pointer || value.Elem().Kind() != reflect.Struct {
			return fmt.Errorf("Insert 的 row 必须是结构体指针，实际是 %T", row)
		}
		if err := assignSequenceID(tx, table, value.Elem()); err != nil {
			return err
		}
	}
	return tx.Table(table).Create(row).Error
}

// Bit 对应 MySQL bit(1)（PostgreSQL 为 bool）列的读写。
type Bit bool

// Scan 兼容驱动返回的 []byte{0|1}、整数和布尔。
func (b *Bit) Scan(value any) error {
	switch v := value.(type) {
	case nil:
		*b = false
	case []byte:
		*b = len(v) > 0 && (v[0] == 1 || v[0] == '1')
	case int64:
		*b = v != 0
	case bool:
		*b = Bit(v)
	default:
		return fmt.Errorf("无法把 %T 读成 bit(1)", value)
	}
	return nil
}

// Value 写入布尔值：PostgreSQL bool 列只接受布尔参数；MySQL 驱动把布尔按整数 1/0 发送，bit(1) 列照常接受。
func (b Bit) Value() (driver.Value, error) {
	return bool(b), nil
}

// CheckColumns 启动时只读检查所需的表和列，缺失时返回错误（应用不建表、不改表）。
func CheckColumns(ctx context.Context, gdb *gorm.DB, required map[string][]string) error {
	type column struct {
		TableName  string `gorm:"column:table_name"`
		ColumnName string `gorm:"column:column_name"`
	}
	var rows []column
	schema := "DATABASE()"
	if IsPostgres(gdb) {
		schema = "current_schema()"
	} else if IsSQLServer(gdb) {
		schema = "SCHEMA_NAME()"
	}
	err := gdb.WithContext(ctx).Raw(
		"SELECT table_name AS table_name, column_name AS column_name FROM information_schema.columns WHERE table_schema = " + schema,
	).Scan(&rows).Error
	if err != nil {
		return fmt.Errorf("读取表结构失败: %w", err)
	}
	present := make(map[string]bool, len(rows))
	for _, row := range rows {
		present[strings.ToLower(row.TableName)+"."+strings.ToLower(row.ColumnName)] = true
	}
	var missing []string
	for table, columns := range required {
		for _, name := range columns {
			if !present[table+"."+name] {
				missing = append(missing, table+"."+name)
			}
		}
	}
	if len(missing) > 0 {
		sort.Strings(missing)
		return fmt.Errorf("数据库缺少所需的表或列: %s", strings.Join(missing, ", "))
	}
	return nil
}
