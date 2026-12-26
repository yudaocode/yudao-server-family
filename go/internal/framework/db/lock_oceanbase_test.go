package db

import (
	"context"
	"errors"
	"fmt"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/go-sql-driver/mysql"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db/dbtest"
)

// maxConcurrent 8 个会话同时首次申请同一锁名，返回同时在 fn 里的最多会话数。被占用的按 ErrLockBusy 返回，不算失败。
func maxConcurrent(t *testing.T, gdb *gorm.DB, name string, lockRow func(tx *gorm.DB) error) int32 {
	t.Helper()
	var inside, most atomic.Int32
	var wg sync.WaitGroup
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	start := make(chan struct{})
	for range 8 {
		wg.Go(func() {
			<-start
			err := WithNamedLock(ctx, gdb, name, func(tx *gorm.DB) error {
				if err := lockRow(tx); err != nil {
					return err
				}
				now := inside.Add(1)
				for old := most.Load(); now > old && !most.CompareAndSwap(old, now); old = most.Load() {
				}
				time.Sleep(20 * time.Millisecond)
				inside.Add(-1)
				return nil
			})
			if err != nil && !errors.Is(err, ErrLockBusy) {
				t.Error(err)
			}
		})
	}
	close(start)
	wg.Wait()
	return most.Load()
}

// 首次并发 GET_LOCK 都返回 1 时，由行锁保证同一时刻只有一个会话在执行。
func TestLockOceanBaseRow(t *testing.T) {
	fake := &dbtest.OceanBase{}
	gdb := fake.Open(t)
	if got := maxConcurrent(t, gdb, "first", func(*gorm.DB) error { return nil }); got < 2 {
		t.Fatalf("假库没有复现 GET_LOCK 不互斥，同时执行的只有 %d 个", got)
	}
	if got := maxConcurrent(t, gdb, "first", func(tx *gorm.DB) error { return LockOceanBaseRow(tx, "first", "t", "a", "b") }); got != 1 {
		t.Fatalf("同时执行的有 %d 个，应为 1", got)
	}
	statements := fake.Statements()
	if len(statements) != 16 {
		t.Fatalf("8 个会话应各插入、删除一次，实际 %q", statements)
	}
	for _, statement := range statements {
		if statement != "INSERT INTO t (id, a, b) VALUES (?, '0', '0')" && statement != "DELETE FROM t WHERE id = ?" {
			t.Fatalf("语句不符：%s", statement)
		}
	}

	failure := &mysql.MySQLError{Number: 1062}
	for _, tc := range []struct{ insert, want error }{{&mysql.MySQLError{Number: 1205}, ErrLockBusy}, {failure, failure}} {
		gdb := (&dbtest.OceanBase{InsertErr: tc.insert}).Open(t)
		if err := LockOceanBaseRow(gdb, "first", "t", "a"); !errors.Is(err, tc.want) {
			t.Fatalf("插入报 %v 时返回 %v，应为 %v", tc.insert, err, tc.want)
		}
	}
	// 其它数据库不执行语句（这个假库一写就报错）
	if err := LockOceanBaseRow(dbtest.WithIDs(t), "first", "t", "a"); err != nil {
		t.Fatal(err)
	}
}

func TestOceanBaseNamedLockQueryErrorIsBusy(t *testing.T) {
	gdb := (&dbtest.OceanBase{}).Open(t)
	if !isOceanBaseNamedLockBusy(gdb, &mysql.MySQLError{Number: 4016}) {
		t.Fatal("OceanBase GET_LOCK 的 4016 应按忙锁处理")
	}
	if isOceanBaseNamedLockBusy(gdb, &mysql.MySQLError{Number: 1064}) {
		t.Fatal("其它 OceanBase 错误不能按忙锁处理")
	}
	if isOceanBaseNamedLockBusy(dbtest.WithIDs(t), &mysql.MySQLError{Number: 4016}) {
		t.Fatal("非 OceanBase 不能按忙锁处理")
	}
}

// TestLockOceanBaseRowLive 在 YUDAO_TEST_MYSQL_URL 指向 OceanBase 测试库时运行：每轮换新锁名，加行锁后不能同时执行；
// 只用 GET_LOCK 时的次数写入日志，偶然不出现也不算失败。
func TestLockOceanBaseRowLive(t *testing.T) {
	rawURL := os.Getenv("YUDAO_TEST_MYSQL_URL")
	if rawURL == "" {
		t.Skip("未设置 YUDAO_TEST_MYSQL_URL")
	}
	gdb := openLockTestDB(t, rawURL, 8)
	var version string
	if err := gdb.Raw("SELECT VERSION()").Scan(&version).Error; err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(version, "OceanBase") {
		t.Skip("不是 OceanBase")
	}
	table := fmt.Sprintf("lock_row_test_%d", time.Now().UnixNano())
	if err := gdb.Exec("CREATE TABLE " + table + " (id bigint NOT NULL AUTO_INCREMENT PRIMARY KEY, name varchar(32) NOT NULL)").Error; err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { gdb.Exec("DROP TABLE " + table) })
	const rounds = 30
	overlapped := 0
	for i := range rounds {
		if maxConcurrent(t, gdb, fmt.Sprintf("%s:plain:%d", table, i), func(*gorm.DB) error { return nil }) > 1 {
			overlapped++
		}
		name := fmt.Sprintf("%s:row:%d", table, i)
		if got := maxConcurrent(t, gdb, name, func(tx *gorm.DB) error { return LockOceanBaseRow(tx, name, table, "name") }); got != 1 {
			t.Fatalf("第 %d 轮加行锁后同时执行的有 %d 个，应为 1", i+1, got)
		}
	}
	var left int64
	if err := gdb.Table(table).Count(&left).Error; err != nil || left != 0 {
		t.Fatalf("留下 %d 行，错误 %v", left, err)
	}
	t.Logf("%s：只用 GET_LOCK 时 %d 轮里有 %d 轮同时执行", version, rounds, overlapped)
}
