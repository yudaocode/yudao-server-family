package dbtest

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"io"
	"slices"
	"strings"
	"sync"
	"testing"

	"gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
)

// OceanBase 只模拟 OceanBase 加锁行为的假库：GET_LOCK 总是返回 1（真库上首次并发申请同一锁名时会这样）；插入的主键
// （第一个参数）被另一个未结束的事务占用时等它结束。其它查询报错，更新和删除不做事。
type OceanBase struct {
	// InsertErr 不为 nil 时插入直接返回它。
	InsertErr error

	mu         sync.Mutex
	rows       map[int64]chan struct{}
	statements []string
}

// Open 打开连接池，版本号由 GORM 像连真库一样查询得到。
func (o *OceanBase) Open(t testing.TB) *gorm.DB {
	t.Helper()
	o.rows = map[int64]chan struct{}{}
	pool := sql.OpenDB(oceanBaseConnector{o})
	t.Cleanup(func() { _ = pool.Close() })
	gdb, err := gorm.Open(mysql.New(mysql.Config{Conn: pool}),
		&gorm.Config{Logger: logger.Discard, SkipDefaultTransaction: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	return gdb
}

// Statements 事务里执行过的语句。
func (o *OceanBase) Statements() []string {
	o.mu.Lock()
	defer o.mu.Unlock()
	return slices.Clone(o.statements)
}

func (o *OceanBase) record(query string) {
	o.mu.Lock()
	defer o.mu.Unlock()
	o.statements = append(o.statements, query)
}

func (o *OceanBase) row(id int64) chan struct{} {
	o.mu.Lock()
	defer o.mu.Unlock()
	if o.rows[id] == nil {
		o.rows[id] = make(chan struct{}, 1)
	}
	return o.rows[id]
}

type oceanBaseConnector struct{ o *OceanBase }

func (c oceanBaseConnector) Connect(context.Context) (driver.Conn, error) {
	return &oceanBaseConn{o: c.o}, nil
}
func (oceanBaseConnector) Driver() driver.Driver { return nil }

// oceanBaseConn 同时是自己的事务，held 为本事务占用的行。
type oceanBaseConn struct {
	o    *OceanBase
	inTx bool
	held []chan struct{}
}

func (*oceanBaseConn) Prepare(string) (driver.Stmt, error) { return nil, errUnsupported }
func (*oceanBaseConn) Close() error                        { return nil }
func (c *oceanBaseConn) Begin() (driver.Tx, error)         { c.inTx = true; return c, nil }
func (c *oceanBaseConn) BeginTx(context.Context, driver.TxOptions) (driver.Tx, error) {
	return c.Begin()
}
func (c *oceanBaseConn) Commit() error { return c.Rollback() }
func (c *oceanBaseConn) Rollback() error {
	for _, row := range c.held {
		<-row
	}
	c.inTx, c.held = false, nil
	return nil
}

func (c *oceanBaseConn) ExecContext(ctx context.Context, query string, args []driver.NamedValue) (driver.Result, error) {
	c.o.record(query)
	if strings.HasPrefix(query, "INSERT") {
		if c.o.InsertErr != nil {
			return nil, c.o.InsertErr
		}
		row := c.o.row(args[0].Value.(int64))
		select {
		case row <- struct{}{}:
			c.held = append(c.held, row)
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	return driver.RowsAffected(1), nil
}

func (c *oceanBaseConn) QueryContext(_ context.Context, query string, _ []driver.NamedValue) (driver.Rows, error) {
	if c.inTx {
		c.o.record(query)
		return nil, errUnsupported
	}
	switch {
	case query == "SELECT VERSION()":
		return &oneRow{value: "5.7.25-OceanBase_CE-v4.4.2.1"}, nil
	case query == "SELECT DATABASE()":
		return &oneRow{value: "test"}, nil
	case strings.Contains(query, "_LOCK("):
		return &oneRow{value: int64(1)}, nil
	}
	return nil, errUnsupported
}

type oneRow struct {
	value any
	done  bool
}

func (*oneRow) Columns() []string { return []string{"v"} }
func (*oneRow) Close() error      { return nil }
func (r *oneRow) Next(dest []driver.Value) error {
	if r.done {
		return io.EOF
	}
	dest[0], r.done = r.value, true
	return nil
}
