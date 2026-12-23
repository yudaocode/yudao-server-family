// Package dbtest 单元测试用的假数据库：不连真实库，只回答查询。
package dbtest

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"io"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
)

// WithIDs 返回 MySQL 方言的假库：每条查询都得到编号为 ids 的行，只有 id 一列；不看查询条件与 LIMIT，不支持写入，
// 事务只有开始与结束。
func WithIDs(t testing.TB, ids ...int64) *gorm.DB {
	t.Helper()
	pool := sql.OpenDB(connector(ids))
	t.Cleanup(func() { _ = pool.Close() })
	gdb, err := gorm.Open(mysql.New(mysql.Config{Conn: pool, SkipInitializeWithVersion: true}),
		&gorm.Config{Logger: logger.Discard, SkipDefaultTransaction: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	return gdb
}

type connector []int64

func (c connector) Connect(context.Context) (driver.Conn, error) { return conn(c), nil }
func (c connector) Driver() driver.Driver                        { return nil }

var errUnsupported = errors.New("假库只支持查询")

type conn []int64

func (conn) Prepare(string) (driver.Stmt, error) { return nil, errUnsupported }
func (conn) Close() error                        { return nil }
func (conn) Begin() (driver.Tx, error)           { return tx{}, nil }
func (c conn) QueryContext(context.Context, string, []driver.NamedValue) (driver.Rows, error) {
	return &rows{ids: c}, nil
}

type tx struct{}

func (tx) Commit() error   { return nil }
func (tx) Rollback() error { return nil }

type rows struct{ ids []int64 }

func (*rows) Columns() []string { return []string{"id"} }
func (*rows) Close() error      { return nil }
func (r *rows) Next(dest []driver.Value) error {
	if len(r.ids) == 0 {
		return io.EOF
	}
	dest[0], r.ids = r.ids[0], r.ids[1:]
	return nil
}
