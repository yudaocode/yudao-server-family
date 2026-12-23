package job

import (
	"context"
	"slices"
	"testing"
	"testing/synctest"
	"time"

	gormmysql "gorm.io/driver/mysql"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"

	fwjob "yudao-server-family/go/internal/framework/job"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// recorder 记下每次开始执行距开始的时长。同一处理器串行执行，不加锁。
type recorder struct {
	begin  time.Time
	starts []time.Duration
}

func (*recorder) Name() string { return "h" }

func (r *recorder) Execute(context.Context, *string) (*string, error) {
	r.starts = append(r.starts, time.Since(r.begin))
	return nil, nil
}

type silentLogs struct{}

func (silentLogs) CreateJobLog(context.Context, int64, time.Time, string, *string, int) (int64, error) {
	return 1, nil
}

func (silentLogs) UpdateJobLogResult(context.Context, int64, time.Time, int, bool, *string) error {
	return nil
}

// scheduleOf 只有 row 一行的服务：查询得到 row，更新只认状态与更新时间，不连数据库。
func scheduleOf(t *testing.T, row *model.Job) (*Service, *recorder) {
	t.Helper()
	gdb, err := gorm.Open(gormmysql.New(gormmysql.Config{DSN: "u:p@tcp(127.0.0.1:1)/d", SkipInitializeWithVersion: true}),
		&gorm.Config{DisableAutomaticPing: true, SkipDefaultTransaction: true, Logger: logger.Discard})
	if err != nil {
		t.Fatal(err)
	}
	pool, err := gdb.DB()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = pool.Close() })
	if err := gdb.Callback().Query().Replace("gorm:query", func(tx *gorm.DB) {
		*tx.Statement.Dest.(*[]model.Job) = []model.Job{*row}
	}); err != nil {
		t.Fatal(err)
	}
	if err := gdb.Callback().Update().Replace("gorm:update", func(tx *gorm.DB) {
		values := tx.Statement.Dest.(map[string]any)
		row.Status, row.UpdateTime = int(values["status"].(int32)), values["update_time"].(time.Time)
	}); err != nil {
		t.Fatal(err)
	}
	r := &recorder{begin: time.Now()}
	scheduler := fwjob.NewScheduler([]fwjob.Handler{r}, silentLogs{}, time.UTC)
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		if !scheduler.Stop(ctx) {
			t.Error("调度器未能在时限内停止")
		}
	})
	return NewService(gdb, scheduler), r
}

// onceAt 只在 at 这一秒触发的表达式。
func onceAt(at time.Time) string { return at.UTC().Format("5 4 15 2 1 ? 2006") }

// 创建、修改、同步的第一次触发含当前这一秒，已过时立即执行；上一秒的不再触发（Quartz 2.5.2 实跑）。
func TestFirstFireIncludesCurrentSecond(t *testing.T) {
	save := func(s *Service, row *model.Job) error {
		cron, err := validateCronExpression(row.CronExpression)
		if err != nil {
			return err
		}
		plan, err := s.validateWillFire(cron)
		if err != nil {
			return err
		}
		s.applyPlanned(row.ID, row, plan)
		return nil
	}
	for name, schedule := range map[string]func(*Service, *model.Job) error{
		"创建与修改": save,
		"同步":    func(s *Service, _ *model.Job) error { return s.SyncJob(context.Background()) },
	} {
		t.Run(name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				time.Sleep(300 * time.Millisecond)
				row := &model.Job{ID: 1, HandlerName: "h", Status: enums.JobStatusNormal, CronExpression: onceAt(time.Now())}
				s, r := scheduleOf(t, row)
				if err := schedule(s, row); err != nil {
					t.Fatal(err)
				}
				time.Sleep(3 * time.Second)
				synctest.Wait()
				if !slices.Equal(r.starts, []time.Duration{0}) {
					t.Errorf("开始执行的时刻 %v，应立即执行一次", r.starts)
				}
				row.CronExpression = onceAt(time.Now().Add(-time.Second))
				if err := save(s, row); err == nil {
					t.Error("上一秒的触发不应再执行")
				}
			})
		})
	}
}

// 暂停期间错过的触发在恢复时补上：不超过 60 秒的逐个补，超过的合并成一次，没有错过时照常（Quartz 2.5.2 实跑）。
func TestResumeFiresMissed(t *testing.T) {
	const second = time.Second
	for _, c := range []struct {
		name, cron           string
		pause, resume, until time.Duration
		want                 []time.Duration
	}{
		{"逐个补上", "0/2 * * * * ?", 4300 * time.Millisecond, 10300 * time.Millisecond, 12500 * time.Millisecond,
			[]time.Duration{0, 2 * second, 4 * second, 10300 * time.Millisecond, 10300 * time.Millisecond,
				10300 * time.Millisecond, 12 * second}},
		{"超过阈值合并", "0/10 * * * * ?", 5 * second, 105 * second, 112 * second,
			[]time.Duration{0, 105 * second, 110 * second}},
		{"没有错过", "0 0 * * * ?", 5 * second, 105 * second, 3601 * second, []time.Duration{0, 3600 * second}},
		{"一次性任务", "3 0 0 1 1 ? 2000", second, 5 * second, 10 * second, []time.Duration{5 * second}},
	} {
		t.Run(c.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				row := &model.Job{ID: 1, HandlerName: "h", Status: enums.JobStatusNormal, CronExpression: c.cron}
				s, r := scheduleOf(t, row)
				until := func(at time.Duration) { time.Sleep(at - time.Since(r.begin)); synctest.Wait() }
				if err := s.SyncJob(t.Context()); err != nil {
					t.Fatal(err)
				}
				until(c.pause)
				if err := s.UpdateJobStatus(t.Context(), nil, 1, enums.JobStatusStop); err != nil {
					t.Fatal(err)
				}
				until(c.resume)
				if err := s.UpdateJobStatus(t.Context(), nil, 1, enums.JobStatusNormal); err != nil {
					t.Fatal(err)
				}
				until(c.until)
				if !slices.Equal(r.starts, c.want) {
					t.Errorf("开始执行的时刻 %v，应为 %v", r.starts, c.want)
				}
			})
		})
	}
}
