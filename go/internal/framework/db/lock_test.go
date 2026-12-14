package db

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	"gorm.io/gorm"
)

func TestSequenceName(t *testing.T) {
	for table, want := range map[string]string{
		"system_oauth2_refresh_token": "system_oauth2_access_token_seq",
		"system_oauth2_access_token":  "system_oauth2_access_token_seq",
		"system_users":                "system_users_seq",
		"system_sms_code":             "system_sms_code_seq",
	} {
		if got := sequenceName(table); got != want {
			t.Errorf("sequenceName(%q) = %q，应为 %q", table, got, want)
		}
	}
}

// TestWithNamedLock 在真实库上核对命名锁：持锁期间同名再取报 ErrLockBusy、不同名照常，fn 返回（提交或回滚）后
// 锁已释放，单连接池时 fn 用 tx 查询不会等连接。只在设置 YUDAO_TEST_MYSQL_URL 或 YUDAO_TEST_POSTGRES_URL（指向
// 专门为测试启动的库）时运行，不建表、不写数据。
func TestWithNamedLock(t *testing.T) {
	ran := false
	for _, env := range []string{"YUDAO_TEST_MYSQL_URL", "YUDAO_TEST_POSTGRES_URL"} {
		rawURL := os.Getenv(env)
		if rawURL == "" {
			continue
		}
		ran = true
		t.Run(env, func(t *testing.T) {
			ctx := context.Background()
			gdb := openLockTestDB(t, rawURL, 2)
			name := "lock_test:" + time.Now().Format("150405.000000000")
			other := func(lockName string) error {
				return WithNamedLock(ctx, gdb, lockName, func(tx *gorm.DB) error { return ping(tx) })
			}
			err := WithNamedLock(ctx, gdb, name, func(tx *gorm.DB) error {
				if err := ping(tx); err != nil {
					return err
				}
				if err := other(name); !errors.Is(err, ErrLockBusy) {
					t.Errorf("持锁期间同名再取应为 ErrLockBusy，实际 %v", err)
				}
				if err := other(name + ":other"); err != nil {
					t.Errorf("不同名的锁应照常取得：%v", err)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			if err := other(name); err != nil {
				t.Fatalf("提交后锁应已释放：%v", err)
			}
			failure := errors.New("synthetic")
			if err := WithNamedLock(ctx, gdb, name, func(*gorm.DB) error { return failure }); !errors.Is(err, failure) {
				t.Fatalf("fn 的错误应原样返回，实际 %v", err)
			}
			if err := other(name); err != nil {
				t.Fatalf("回滚后锁应已释放：%v", err)
			}

			single := openLockTestDB(t, rawURL, 1)
			done := make(chan error, 1)
			go func() {
				done <- WithNamedLock(ctx, single, name, func(tx *gorm.DB) error { return ping(tx) })
			}()
			select {
			case err := <-done:
				if err != nil {
					t.Fatal(err)
				}
			case <-time.After(10 * time.Second):
				t.Fatal("单连接池时 fn 用 tx 查询不应等待连接")
			}
		})
	}
	if !ran {
		t.Skip("未设置 YUDAO_TEST_MYSQL_URL 或 YUDAO_TEST_POSTGRES_URL")
	}
}

func openLockTestDB(t *testing.T, rawURL string, maxOpen int) *gorm.DB {
	t.Helper()
	gdb, err := Open(rawURL, time.Local, maxOpen)
	if err != nil {
		t.Fatal(err)
	}
	sqlDB, err := gdb.DB()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = sqlDB.Close() })
	return gdb
}

func ping(tx *gorm.DB) error {
	var one int
	return tx.Raw("SELECT 1").Scan(&one).Error
}
