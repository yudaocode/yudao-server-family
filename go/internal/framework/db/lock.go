package db

import (
	"context"
	"crypto/sha1"
	"database/sql"
	"database/sql/driver"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"
	gormmysql "gorm.io/driver/mysql"
	"gorm.io/gorm"
)

// ErrLockBusy 命名锁正被其它会话持有（WithNamedLock 不等待），或 LockOceanBaseRow 等锁超时。
var ErrLockBusy = errors.New("命名锁正被占用")

// isOceanBaseNamedLockBusy 识别 OceanBase 首次并发 GET_LOCK 时返回的瞬时 4016。
// 该错误表示本次取锁没有得到可用结果，调用方应按竞争失败重试；其它数据库错误仍保留原有的系统错误语义。
func isOceanBaseNamedLockBusy(gdb *gorm.DB, err error) bool {
	dialector, ok := gdb.Dialector.(*gormmysql.Dialector)
	if !ok || !strings.Contains(dialector.ServerVersion, "OceanBase") {
		return false
	}
	var mysqlErr *mysql.MySQLError
	return errors.As(err, &mysqlErr) && mysqlErr.Number == 4016
}

// namedLockReleaseTimeout MySQL RELEASE_LOCK 的等待上限。释放不随请求取消，但服务端一直不应答时不能无限期占着连接、
// 拖住调用方提交之后的步骤（如短信在锁外发送）；超时即丢弃连接，会话结束时服务端释放锁。测试里改短。
var namedLockReleaseTimeout = 3 * time.Second

// WithNamedLock 持有命名锁 name 时在一个事务（读已提交）里执行 fn：拿不到锁立即返回 ErrLockBusy，不执行 fn。锁跟随
// 数据库会话而不是租约，fn 再慢也不会中途失效；释放在事务结束之后，下一个持锁者一定看得到本次提交的行。fn 内只应
// 使用传入的 tx（连接池只有 1 个连接时，事务占着唯一的连接）。返回值只反映取锁与事务（fn 与提交）的结果：释放失败
// 不改变已经提交或回滚的结论，只记 WARN 并丢弃连接。
//
// MySQL 用 GET_LOCK：锁属于整个服务器，锁名为 SHA1(库名:name)（不超过 64 个字符、不同库互不影响）；在独占连接上
// 先取锁、再开事务，提交或回滚后 RELEASE_LOCK。GET_LOCK 只有返回 0 才是被占用（ErrLockBusy）；返回 NULL（服务端出错）
// 或其它值按数据库错误返回；查询本身出错时服务端可能已经取得锁，同样按错误返回。这几种情况和释放失败、超过
// namedLockReleaseTimeout 一样丢弃该连接（会话结束，可能取得的锁随之释放），不放回连接池。PostgreSQL 用事务级
// pg_try_advisory_xact_lock(hashtextextended(name, 0))，SQL Server 用事务所有的 sp_getapplock（锁名最多 255 个字符）：锁按库
// 隔离，事务结束自动释放。
//
// OceanBase 上同一锁名首次被并发申请时，GET_LOCK 可能对几个会话都返回 1，fn 开头还要调用 LockOceanBaseRow。
func WithNamedLock(ctx context.Context, gdb *gorm.DB, name string, fn func(tx *gorm.DB) error) error {
	if IsPostgres(gdb) {
		return gdb.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
			// openGauss 5 报告 PostgreSQL 9.2，缺少 hashtextextended，取锁名 MD5 的前 64 位。
			var version int
			if err := tx.Raw("SELECT CAST(current_setting('server_version_num') AS integer)").Scan(&version).Error; err != nil {
				return err
			}
			query := "SELECT pg_try_advisory_xact_lock(hashtextextended(?, 0))"
			if version < 110000 {
				query = "SELECT pg_try_advisory_xact_lock(('x' || substr(md5(CAST(? AS text)), 1, 16))::bit(64)::bigint)"
			}
			var locked bool
			if err := tx.Raw(query, name).Scan(&locked).Error; err != nil {
				return err
			}
			if !locked {
				return ErrLockBusy
			}
			return fn(tx)
		}, ReadCommitted)
	}
	if IsSQLServer(gdb) {
		return gdb.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
			var result int
			if err := tx.Raw("DECLARE @result int; EXEC @result = sp_getapplock @Resource = ?, @LockMode = 'Exclusive', "+
				"@LockOwner = 'Transaction', @LockTimeout = 0; SELECT @result", name).Scan(&result).Error; err != nil {
				return err
			}
			switch {
			case result == -1:
				return ErrLockBusy
			case result < 0:
				return fmt.Errorf("取命名锁失败: sp_getapplock 返回 %d", result)
			}
			return fn(tx)
		}, ReadCommitted)
	}
	sqlDB, err := gdb.DB()
	if err != nil {
		return err
	}
	conn, err := sqlDB.Conn(ctx)
	if err != nil {
		return err
	}
	defer conn.Close()
	key, err := mysqlLockKey(ctx, conn, name)
	if err != nil {
		return err
	}
	var locked sql.NullInt64
	if err := conn.QueryRowContext(ctx, "SELECT GET_LOCK(?, 0)", key).Scan(&locked); err != nil {
		discardConn(conn)
		if isOceanBaseNamedLockBusy(gdb, err) {
			return ErrLockBusy
		}
		return fmt.Errorf("取命名锁失败: %w", err)
	}
	switch {
	case locked.Valid && locked.Int64 == 0:
		return ErrLockBusy
	case !locked.Valid:
		discardConn(conn)
		return errors.New("取命名锁失败: GET_LOCK 返回 NULL")
	case locked.Int64 != 1:
		discardConn(conn)
		return fmt.Errorf("取命名锁失败: GET_LOCK 返回 %d", locked.Int64)
	}
	defer releaseNamedLock(ctx, conn, key)
	tx := gdb.WithContext(ctx)
	tx.Statement.ConnPool = conn
	return tx.Transaction(fn, ReadCommitted)
}

// LockOceanBaseRow 在 WithNamedLock 的事务里再占一把由 name 算出的行锁，弥补 OceanBase 首次并发 GET_LOCK 不互斥；其它
// 数据库直接返回。做法是在 table 里插入一个负数主键并马上删除：行锁保留到事务结束，提交后不留行，同名的另一个事务在插入处
// 等待，等锁超时（1205）返回 ErrLockBusy。不同名字算出同一主键时只会多等。columns 是表里没有默认值的非空列（不含 id）。
func LockOceanBaseRow(tx *gorm.DB, name, table string, columns ...string) error {
	dialector, ok := tx.Dialector.(*gormmysql.Dialector)
	if !ok || !strings.Contains(dialector.ServerVersion, "OceanBase") {
		return nil
	}
	sum := sha1.Sum([]byte(name))
	id := -int64(binary.BigEndian.Uint64(sum[:8])>>12) - 1
	err := tx.Exec("INSERT INTO "+table+" (id, "+strings.Join(columns, ", ")+") VALUES (?"+strings.Repeat(", '0'", len(columns))+")", id).Error
	var mysqlErr *mysql.MySQLError
	if errors.As(err, &mysqlErr) && mysqlErr.Number == 1205 {
		return ErrLockBusy
	}
	if err != nil {
		return err
	}
	return tx.Exec("DELETE FROM "+table+" WHERE id = ?", id).Error
}

// mysqlLockKey MySQL 的锁名：SHA1(库名:name) 的小写十六进制（40 个字符，GET_LOCK 上限 64）。在 Go 侧计算，不依赖服务端的
// SHA1 函数（MySQL 9.6 已移除，R1-DEEPSEEK-04 实测 1305）；与修订前服务端 SHA1(CONCAT(DATABASE(), ':', name)) 的结果相同，
// 滚动升级时新旧实例仍互斥。没有选定库（DATABASE() 为 NULL）时按错误返回，此时尚未取锁，连接照常放回。
func mysqlLockKey(ctx context.Context, conn *sql.Conn, name string) (string, error) {
	var database sql.NullString
	if err := conn.QueryRowContext(ctx, "SELECT DATABASE()").Scan(&database); err != nil {
		return "", fmt.Errorf("取命名锁失败: %w", err)
	}
	if !database.Valid {
		return "", errors.New("取命名锁失败: 连接没有选定数据库")
	}
	sum := sha1.Sum([]byte(database.String + ":" + name))
	return hex.EncodeToString(sum[:]), nil
}

// releaseNamedLock 在 conn 上释放 GET_LOCK 取得的锁：不随调用方取消，最多等 namedLockReleaseTimeout。出错、超时、
// 返回值不是 1（0 为不归本会话持有，NULL 为锁不存在）时结果不确定，丢弃连接让服务端结束会话。
func releaseNamedLock(ctx context.Context, conn *sql.Conn, key string) {
	releaseCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), namedLockReleaseTimeout)
	defer cancel()
	var released sql.NullInt64
	err := conn.QueryRowContext(releaseCtx, "SELECT RELEASE_LOCK(?)", key).Scan(&released)
	if err == nil && released.Valid && released.Int64 == 1 {
		return
	}
	if err == nil {
		err = fmt.Errorf("RELEASE_LOCK 返回 %v", nullInt64Text(released))
	}
	slog.Warn("[WithNamedLock][释放命名锁失败，已丢弃该连接，事务结果不受影响]", "error", err)
	discardConn(conn)
}

// discardConn 让 database/sql 关闭 conn 底层的物理连接而不是放回连接池。
func discardConn(conn *sql.Conn) {
	_ = conn.Raw(func(any) error { return driver.ErrBadConn })
}

func nullInt64Text(v sql.NullInt64) string {
	if !v.Valid {
		return "NULL"
	}
	return fmt.Sprint(v.Int64)
}
