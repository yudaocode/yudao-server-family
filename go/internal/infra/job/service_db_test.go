package job

import (
	"context"
	"errors"
	"fmt"
	"os"
	"testing"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	fwjob "yudao-server-family/go/internal/framework/job"
)

// TestWritePlannedRecomputesAfterWrite 在真实库上核对创建、修改的写库事务（writePlanned）：写库返回后按此刻重算
// 第一次触发，一次性表达式的唯一触发在写库期间已过时回滚（planErr、表里没有这一行），未过时提交并返回重算的时刻，
// 写库自身出错时 err 为该错误、planErr 为 nil。只在设置 YUDAO_TEST_MYSQL_URL 或 YUDAO_TEST_POSTGRES_URL（专门为
// 测试启动的库）时运行，自建并删除一张临时表。
func TestWritePlannedRecomputesAfterWrite(t *testing.T) {
	ran := false
	for _, env := range []string{"YUDAO_TEST_MYSQL_URL", "YUDAO_TEST_POSTGRES_URL"} {
		rawURL := os.Getenv(env)
		if rawURL == "" {
			continue
		}
		ran = true
		t.Run(env, func(t *testing.T) {
			gdb, err := db.Open(rawURL, time.Local, 1)
			if err != nil {
				t.Fatal(err)
			}
			sqlDB, err := gdb.DB()
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = sqlDB.Close() })
			table := fmt.Sprintf("go_job_write_planned_%d", time.Now().UnixNano())
			if err := gdb.Exec("CREATE TABLE " + table + " (id INT PRIMARY KEY)").Error; err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = gdb.Exec("DROP TABLE " + table).Error })
			s := &Service{db: gdb, scheduler: fwjob.NewScheduler(nil, nil, time.Local), mu: make(chan struct{}, 1)}
			ctx := context.Background()
			rows := func() int64 {
				var n int64
				if err := gdb.Table(table).Count(&n).Error; err != nil {
					t.Fatal(err)
				}
				return n
			}

			// 唯一触发在写库期间已过：回滚、不再触发
			at := time.Now().Truncate(time.Second).Add(2 * time.Second)
			cron, err := validateCronExpression(oneShot(at))
			if err != nil {
				t.Fatal(err)
			}
			plan, err := s.validateWillFire(cron)
			if err != nil {
				t.Fatal(err)
			}
			_, planErr, err := s.writePlanned(ctx, plan, func(tx *gorm.DB) error {
				if err := tx.Exec("INSERT INTO " + table + " (id) VALUES (1)").Error; err != nil {
					return err
				}
				time.Sleep(time.Until(at) + 1100*time.Millisecond) // 触发时刻所在的这一秒仍可触发
				return nil
			})
			if planErr == nil || err != nil {
				t.Fatalf("写库期间唯一触发已过应回滚：planErr=%v err=%v", planErr, err)
			}
			if n := rows(); n != 0 {
				t.Fatalf("回滚后不应留行，实际 %d", n)
			}

			// 未过：提交，返回按写库后重算的时刻
			at = time.Now().Truncate(time.Second).Add(3 * time.Second)
			cron, err = validateCronExpression(oneShot(at))
			if err != nil {
				t.Fatal(err)
			}
			plan, err = s.validateWillFire(cron)
			if err != nil {
				t.Fatal(err)
			}
			got, planErr, err := s.writePlanned(ctx, plan, func(tx *gorm.DB) error {
				return tx.Exec("INSERT INTO " + table + " (id) VALUES (2)").Error
			})
			if planErr != nil || err != nil || !got.first.Equal(at) || got.cron != plan.cron {
				t.Fatalf("未过时应提交：plan=%+v planErr=%v err=%v", got, planErr, err)
			}
			if n := rows(); n != 1 {
				t.Fatalf("提交后应有 1 行，实际 %d", n)
			}

			// 写库自身出错（主键冲突）：err 为该错误，不重算
			_, planErr, err = s.writePlanned(ctx, plan, func(tx *gorm.DB) error {
				return tx.Exec("INSERT INTO " + table + " (id) VALUES (2)").Error
			})
			if planErr != nil || err == nil || !notWritten(err) {
				t.Fatalf("主键冲突应返回数据库错误：planErr=%v err=%v", planErr, err)
			}
			sentinel := errors.New("write")
			if _, planErr, err = s.writePlanned(ctx, plan, func(*gorm.DB) error { return sentinel }); planErr != nil ||
				!errors.Is(err, sentinel) {
				t.Fatalf("写库出错应原样返回：planErr=%v err=%v", planErr, err)
			}
		})
	}
	if !ran {
		t.Skip("未设置 YUDAO_TEST_MYSQL_URL / YUDAO_TEST_POSTGRES_URL")
	}
}

// oneShot 只在 at（服务时区，精确到秒）触发一次的 Cron 表达式。
func oneShot(at time.Time) string {
	at = at.In(time.Local)
	return fmt.Sprintf("%d %d %d %d %d ? %d", at.Second(), at.Minute(), at.Hour(), at.Day(), int(at.Month()), at.Year())
}
