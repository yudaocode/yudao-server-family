package job

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	fwjob "yudao-server-family/go/internal/framework/job"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

type namedHandler string

func (h namedHandler) Name() string { return string(h) }

func (h namedHandler) Execute(context.Context, *string) (*string, error) { return nil, nil }

// eachTestDB 在 YUDAO_TEST_MYSQL_URL、YUDAO_TEST_POSTGRES_URL（已导入根 SQL 的独立库）上各跑一遍。
func eachTestDB(t *testing.T, run func(t *testing.T, open func(maxConns int) *gorm.DB)) {
	ran := false
	for _, env := range []string{"YUDAO_TEST_MYSQL_URL", "YUDAO_TEST_POSTGRES_URL"} {
		rawURL := os.Getenv(env)
		if rawURL == "" {
			continue
		}
		ran = true
		t.Run(env, func(t *testing.T) {
			run(t, func(maxConns int) *gorm.DB {
				gdb, err := db.Open(rawURL, time.Local, maxConns)
				if err != nil {
					t.Fatal(err)
				}
				if !gdb.Migrator().HasTable(model.TableJob) {
					t.Skip("测试库没有导入根 SQL")
				}
				sqlDB, err := gdb.DB()
				if err != nil {
					t.Fatal(err)
				}
				t.Cleanup(func() { _ = sqlDB.Close() })
				return gdb
			})
		})
	}
	if !ran {
		t.Skip("未设置 YUDAO_TEST_MYSQL_URL / YUDAO_TEST_POSTGRES_URL")
	}
}

// clusterService 一个实例：独立的连接池、调度器与进程内锁。连接池只有 1 个连接，核对锁内查重不另取连接。
func clusterService(gdb *gorm.DB, handlers ...string) *Service {
	var list []fwjob.Handler
	for _, name := range handlers {
		list = append(list, namedHandler(name))
	}
	s := NewService(gdb, fwjob.NewScheduler(list, nil, time.Local))
	s.scheduler.EnableCluster(nil, s.Current, s.Refresh)
	return s
}

// 认领之后任务已被其它实例改过：计划触发按库里的定义执行，手动触发按点击时的定义执行。
func TestDueDefinition(t *testing.T) {
	planned := time.Date(2026, 1, 1, 8, 0, 0, 0, time.UTC)
	before, after := "old", "new"
	old := fwjob.Definition{ID: 1, HandlerName: "h", HandlerParam: &before, CronExpression: "0 0 8 * * ?", RetryCount: 1}
	changed := func(edit func(*model.Job)) *model.Job {
		row := &model.Job{ID: 1, Status: enums.JobStatusNormal, HandlerName: "h", HandlerParam: &after,
			CronExpression: "0 0 8 * * ?", RetryCount: 3, RetryInterval: 5}
		edit(row)
		return row
	}
	cron := func(expression string) *model.Job {
		return changed(func(row *model.Job) { row.CronExpression = expression })
	}
	param := changed(func(*model.Job) {})
	stopped := changed(func(row *model.Job) { row.Status = enums.JobStatusStop })
	renamed := changed(func(row *model.Job) { row.HandlerName = "other" })
	everyMinute := cron("0 * * * * ?")
	current := func(row *model.Job) *fwjob.Definition { d := definitionOf(row); return &d }
	for name, tc := range map[string]struct {
		row     *model.Job
		planned time.Time
		want    *fwjob.Definition
	}{
		"参数与重试已改":     {param, planned, current(param)},
		"新表达式同样在此刻触发": {everyMinute, planned, current(everyMinute)},
		"新表达式此刻不触发":   {cron("0 30 8 * * ?"), planned, nil},
		"新表达式不再触发":    {cron("0 0 8 1 1 ? 2000"), planned, nil},
		"新表达式不合法":     {cron("x"), planned, nil},
		"已暂停":         {stopped, planned, nil},
		"换了处理器":       {renamed, planned, nil},
		"手动触发用点击时的参数": {param, time.Time{}, &old},
		"手动触发允许暂停":    {stopped, time.Time{}, &old},
		"手动触发后换了处理器":  {renamed, time.Time{}, nil},
	} {
		t.Run(name, func(t *testing.T) {
			if got := dueDefinition(tc.row, old, tc.planned, time.UTC); !reflect.DeepEqual(got, tc.want) {
				t.Fatalf("应为 %+v，实际 %+v", tc.want, got)
			}
		})
	}
}

func saveReq(name string) *JobSaveReqVO {
	cron, zero := "0 0 0 1 1 ? 2090", int32(0)
	return &JobSaveReqVO{Name: &name, HandlerName: &name, CronExpression: &cron, RetryCount: &zero, RetryInterval: &zero}
}

// 多个实例同时把任务保存成同一个处理器名：新建与改名合计只有一个成功，其余为 1_001_001_001。
func TestClusterSavesUniqueHandler(t *testing.T) {
	eachTestDB(t, func(t *testing.T, open func(int) *gorm.DB) {
		ctx := context.Background()
		prefix := fmt.Sprintf("goCluster%d", time.Now().UnixNano())
		handler, other := prefix+"A", prefix+"B"
		admin := open(1)
		t.Cleanup(func() {
			_ = admin.Exec("DELETE FROM "+model.TableJob+" WHERE handler_name IN ?", []string{handler, other}).Error
		})
		var services []*Service
		for range 4 {
			services = append(services, clusterService(open(1), handler, other))
		}
		renamed, err := services[0].CreateJob(ctx, nil, saveReq(other))
		if err != nil {
			t.Fatal(err)
		}
		results := make([]error, len(services))
		start := make(chan struct{})
		var workers sync.WaitGroup
		for i, s := range services {
			workers.Go(func() {
				<-start
				if i == 0 {
					req := saveReq(handler)
					req.ID = &renamed
					results[i] = s.UpdateJob(ctx, nil, req)
					return
				}
				_, results[i] = s.CreateJob(ctx, nil, saveReq(handler))
			})
		}
		close(start)
		workers.Wait()
		success := 0
		for _, err := range results {
			var serviceErr *exception.ServiceError
			switch {
			case err == nil:
				success++
			case !errors.As(err, &serviceErr) || serviceErr.Code != enums.JobHandlerExists.Code:
				t.Errorf("应为处理器已存在，实际 %v", err)
			}
		}
		var rows int64
		if err := query(ctx, admin).Where("handler_name = ?", handler).Count(&rows).Error; err != nil {
			t.Fatal(err)
		}
		if success != 1 || rows != 1 {
			t.Fatalf("应只有一个成功：成功 %d，行数 %d", success, rows)
		}
	})
}

// 没有下一次触发的开启任务，定期同步只记一次日志；改成有效表达式后恢复调度。
func TestRefreshLogsExpiredJobOnce(t *testing.T) {
	eachTestDB(t, func(t *testing.T, open func(int) *gorm.DB) {
		ctx := context.Background()
		handler := fmt.Sprintf("goExpired%d", time.Now().UnixNano())
		gdb := open(1)
		t.Cleanup(func() { _ = gdb.Exec("DELETE FROM "+model.TableJob+" WHERE handler_name = ?", handler).Error })
		s := clusterService(gdb, handler)
		id, err := s.CreateJob(ctx, nil, saveReq(handler))
		if err != nil {
			t.Fatal(err)
		}
		setCron := func(cron string) {
			t.Helper()
			if err := query(ctx, gdb).Where("id = ?", id).Update("cron_expression", cron).Error; err != nil {
				t.Fatal(err)
			}
		}
		var logs bytes.Buffer
		previous := slog.Default()
		slog.SetDefault(slog.New(slog.NewTextHandler(&logs, nil)))
		defer slog.SetDefault(previous)
		setCron("0 0 0 1 1 ? 2000")
		for range 3 {
			if err := s.Refresh(ctx); err != nil {
				t.Fatal(err)
			}
		}
		if n := strings.Count(logs.String(), "没有下一次触发时间"); n != 1 || len(s.scheduler.ScheduledIDs()) != 0 {
			t.Fatalf("应只记一次并停止调度：%d %v", n, s.scheduler.ScheduledIDs())
		}
		setCron("0 0 0 1 1 ? 2091")
		if err := s.Refresh(ctx); err != nil {
			t.Fatal(err)
		}
		if ids := s.scheduler.ScheduledIDs(); len(ids) != 1 || ids[0] != id {
			t.Fatalf("改成有效表达式后应恢复调度：%v", ids)
		}
	})
}
