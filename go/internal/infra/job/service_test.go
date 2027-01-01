package job

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/go-sql-driver/mysql"
	"github.com/jackc/pgx/v5/pgconn"
	gormmysql "gorm.io/driver/mysql"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	fwjob "yudao-server-family/go/internal/framework/job"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// 请求已取消时不等锁、不持有锁；取得锁与取消同时就绪时同样按取消处理、释放锁。
func TestLockHonorsCancel(t *testing.T) {
	s := &Service{mu: make(chan struct{}, 1)}
	cancelled, cancel := context.WithCancel(context.Background())
	cancel()
	for range 200 { // 锁空闲、ctx 已取消：select 两路同时就绪，两个分支都会走到
		if err := s.lock(cancelled); !errors.Is(err, context.Canceled) {
			t.Fatalf("已取消的请求应返回 context.Canceled，实际 %v", err)
		}
		if len(s.mu) != 0 {
			t.Fatal("取消后不应持有锁")
		}
	}
	if err := s.lock(context.Background()); err != nil {
		t.Fatal(err)
	}
	waiting, cancelWaiting := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer cancelWaiting()
	if err := s.lock(waiting); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("等锁期间到期应返回 DeadlineExceeded，实际 %v", err)
	}
	s.unlock()
}

// 开始写库之前已取消的请求不写库；之后的取消不影响写库的 ctx。
func TestWriteContext(t *testing.T) {
	cancelled, cancel := context.WithCancel(context.Background())
	cancel()
	if _, _, err := writeContext(cancelled); !errors.Is(err, context.Canceled) {
		t.Fatalf("已取消的请求应返回 context.Canceled，实际 %v", err)
	}
	request, cancelRequest := context.WithCancel(context.Background())
	writeCtx, cancelWrite, err := writeContext(request)
	if err != nil {
		t.Fatal(err)
	}
	defer cancelWrite()
	cancelRequest()
	if writeCtx.Err() != nil {
		t.Fatal("写库开始后请求取消不应影响写库的 ctx")
	}
	if deadline, ok := writeCtx.Deadline(); !ok || time.Until(deadline) > writeTimeout {
		t.Fatalf("写库的 ctx 应限时 %s", writeTimeout)
	}
}

// MySQL、PostgreSQL 服务端的错误表示语句没有写入；连接中断、超时等不能确定。
func TestNotWritten(t *testing.T) {
	duplicate := &mysql.MySQLError{Number: 1062, Message: "Duplicate entry"}
	for _, c := range []struct {
		err  error
		want bool
	}{
		{duplicate, true},
		{fmt.Errorf("insert: %w", duplicate), true},
		{fmt.Errorf("insert: %w", &pgconn.PgError{Code: "23505", Message: "duplicate key"}), true},
		{exception.New(enums.JobHandlerExists), true},
		{context.DeadlineExceeded, false},
		{mysql.ErrInvalidConn, false},
		{errors.New("driver: bad connection"), false},
	} {
		if got := notWritten(c.err); got != c.want {
			t.Errorf("%v：notWritten=%v，期望 %v", c.err, got, c.want)
		}
	}
}

// 创建出错后的重读只认与本次写入的各列一致的行：不按处理器名单独匹配，nil 的列不比较，显式编号时再比较编号。
func TestInsertedRowMatchesWrittenColumns(t *testing.T) {
	gdb, err := gorm.Open(gormmysql.New(gormmysql.Config{DSN: "u:p@tcp(127.0.0.1:1)/d", SkipInitializeWithVersion: true}),
		&gorm.Config{DryRun: true, DisableAutomaticPing: true})
	if err != nil {
		t.Fatal(err)
	}
	created := time.Date(2026, 12, 7, 3, 0, 0, 0, time.UTC)
	operator := "1"
	sqlOf := func(row *model.Job) string {
		return gdb.ToSQL(func(tx *gorm.DB) *gorm.DB {
			var rows []model.Job
			return insertedRow(query(context.Background(), tx), row).Find(&rows)
		})
	}
	row := &model.Job{Name: "n", Status: 1, HandlerName: "h", CronExpression: "0 0 0 * * ?", RetryCount: 2,
		RetryInterval: 3, MonitorTimeout: 4, Audit: model.Audit{CreateTime: created}}
	got := sqlOf(row)
	for _, part := range []string{"handler_name = 'h' AND name = 'n' AND status = 1 AND cron_expression = '0 0 0 * * ?'",
		"retry_count = 2 AND retry_interval = 3 AND monitor_timeout = 4", "create_time BETWEEN", "infra_job.deleted = 0"} {
		if !strings.Contains(got, part) {
			t.Errorf("缺少条件 %q：%s", part, got)
		}
	}
	for _, part := range []string{"handler_param", "creator", " OR ", "id ="} {
		if strings.Contains(got, part) {
			t.Errorf("不应有条件 %q：%s", part, got)
		}
	}
	param := "p"
	row.HandlerParam, row.Creator, row.ID = &param, &operator, 42
	got = sqlOf(row)
	for _, part := range []string{"handler_param = 'p'", "creator = '1'", "id = 42"} {
		if !strings.Contains(got, part) {
			t.Errorf("缺少条件 %q：%s", part, got)
		}
	}
}

func TestCronValidationAndFirstFire(t *testing.T) {
	var serviceErr *exception.ServiceError
	if _, err := validateCronExpression("invalid"); !errors.As(err, &serviceErr) || serviceErr.Code != enums.JobCronExpressionValid.Code {
		t.Fatalf("非法表达式应返回业务错误，实际 %v", err)
	}
	s := &Service{scheduler: fwjob.NewScheduler(nil, nil, time.UTC)}
	expired, err := validateCronExpression("0 0 0 1 1 ? 2000")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.validateWillFire(expired); err == nil || errors.As(err, &serviceErr) {
		t.Fatalf("已过期的合法表达式应返回系统异常，实际 %v", err)
	}
	daily, err := validateCronExpression("0 0 0 * * ?")
	if err != nil {
		t.Fatal(err)
	}
	plan, err := s.validateWillFire(daily)
	if err != nil || plan.cron != daily || plan.first.IsZero() {
		t.Fatalf("应复用已解析的表达式并取得首次触发时间，实际 %v %v", plan, err)
	}
}

// get_next_times 的 count 只受 Java 的 Integer/ArrayList 能力约束，不附加 Go 侧的人为上限。
func TestGetJobNextTimesCountBoundaries(t *testing.T) {
	row := &model.Job{
		ID:             1,
		Status:         enums.JobStatusNormal,
		CronExpression: "0/1 * * * * ?",
	}
	service, _ := scheduleOf(t, row)
	for _, count := range []int32{10_000, 10_001} {
		got, err := service.GetJobNextTimes(t.Context(), row.ID, count)
		if err != nil {
			t.Fatalf("count=%d 不应失败：%v", count, err)
		}
		if len(got) != int(count) {
			t.Fatalf("应按请求返回 %d 个触发时间，实际 %d 个", count, len(got))
		}
	}
	if _, err := service.GetJobNextTimes(t.Context(), row.ID, -1); err == nil {
		t.Fatal("负数 count 应按系统异常失败")
	}
}
