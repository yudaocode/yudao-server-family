package db

import (
	"context"
	"database/sql/driver"
	"errors"
	"log/slog"

	"gorm.io/gorm"
)

// ErrLockBusy 命名锁正被其它会话持有（WithNamedLock 不等待）。
var ErrLockBusy = errors.New("命名锁正被占用")

// WithNamedLock 持有命名锁 name 时在一个事务（读已提交）里执行 fn：拿不到锁立即返回 ErrLockBusy，不执行 fn。锁跟随
// 数据库会话而不是租约，fn 再慢也不会中途失效；释放在事务结束之后，下一个持锁者一定看得到本次提交的行。fn 内只应
// 使用传入的 tx（连接池只有 1 个连接时，事务占着唯一的连接）。
//
// MySQL 用 GET_LOCK：锁属于整个服务器，锁名为 SHA1(库名:name)（不超过 64 个字符、不同库互不影响）；在独占连接上
// 先取锁、再开事务，提交或回滚后 RELEASE_LOCK，释放失败时丢弃该连接（会话结束，锁随之释放）。PostgreSQL 用事务级
// pg_try_advisory_xact_lock(hashtextextended(name, 0))：锁按库隔离，事务结束自动释放。
func WithNamedLock(ctx context.Context, gdb *gorm.DB, name string, fn func(tx *gorm.DB) error) error {
	if IsPostgres(gdb) {
		return gdb.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
			var locked bool
			if err := tx.Raw("SELECT pg_try_advisory_xact_lock(hashtextextended(?, 0))", name).Scan(&locked).Error; err != nil {
				return err
			}
			if !locked {
				return ErrLockBusy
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
	var locked *int64
	if err := conn.QueryRowContext(ctx, "SELECT GET_LOCK(SHA1(CONCAT(DATABASE(), ':', ?)), 0)", name).Scan(&locked); err != nil {
		return err
	}
	if locked == nil || *locked != 1 {
		return ErrLockBusy
	}
	defer func() {
		var released *int64
		err := conn.QueryRowContext(context.WithoutCancel(ctx), "SELECT RELEASE_LOCK(SHA1(CONCAT(DATABASE(), ':', ?)))", name).Scan(&released)
		if err != nil || released == nil || *released != 1 {
			slog.Warn("[WithNamedLock][释放命名锁失败，丢弃该连接]", "error", err)
			_ = conn.Raw(func(any) error { return driver.ErrBadConn })
		}
	}()
	tx := gdb.WithContext(ctx)
	tx.Statement.ConnPool = conn
	return tx.Transaction(fn, ReadCommitted)
}
