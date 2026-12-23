package job

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type logRecord struct {
	jobID        int64
	handlerName  string
	handlerParam *string
	executeIndex int
	ended        bool
	success      bool
	result       *string
}

type fakeLogs struct {
	mu        sync.Mutex
	records   []*logRecord
	createErr error
}

// fakeLogs 与真实写库一样：ctx 已取消时写入失败。
func (f *fakeLogs) CreateJobLog(ctx context.Context, jobID int64, _ time.Time, handlerName string, handlerParam *string,
	executeIndex int) (int64, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	if f.createErr != nil {
		return 0, f.createErr
	}
	f.records = append(f.records, &logRecord{jobID: jobID, handlerName: handlerName, handlerParam: handlerParam,
		executeIndex: executeIndex})
	return int64(len(f.records)), nil
}

func (f *fakeLogs) UpdateJobLogResult(ctx context.Context, logID int64, _ time.Time, _ int, success bool, result *string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return err
	}
	record := f.records[logID-1]
	record.ended, record.success, record.result = true, success, result
	return nil
}

func (f *fakeLogs) snapshot() []logRecord {
	f.mu.Lock()
	defer f.mu.Unlock()
	out := make([]logRecord, len(f.records))
	for i, record := range f.records {
		out[i] = *record
	}
	return out
}

type funcHandler struct {
	name string
	fn   func(ctx context.Context, param *string) (*string, error)
}

func (h funcHandler) Name() string { return h.name }

func (h funcHandler) Execute(ctx context.Context, param *string) (*string, error) {
	return h.fn(ctx, param)
}

func ptr[T any](v T) *T { return &v }

func waitFor(t *testing.T, timeout time.Duration, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(timeout)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatal("等待条件超时")
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func stopNow(t *testing.T, s *Scheduler) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if !s.Stop(ctx) {
		t.Fatal("调度器未能在时限内停止")
	}
}

func TestRetryWritesOneLogPerAttempt(t *testing.T) {
	var calls atomic.Int32
	logs := &fakeLogs{}
	s := NewScheduler([]Handler{funcHandler{name: "flaky", fn: func(context.Context, *string) (*string, error) {
		if calls.Add(1) < 3 {
			return nil, errors.New("boom")
		}
		return ptr("ok"), nil
	}}}, logs, time.UTC)
	defer stopNow(t, s)
	s.fire(Definition{ID: 7, HandlerName: "flaky", HandlerParam: ptr("p"), RetryCount: 5, RetryInterval: 10})
	waitFor(t, 5*time.Second, func() bool {
		records := logs.snapshot()
		return len(records) == 3 && records[2].ended
	})
	records := logs.snapshot()
	for i, record := range records {
		if record.executeIndex != i+1 || record.jobID != 7 || *record.handlerParam != "p" || !record.ended {
			t.Fatalf("第 %d 条日志不对：%+v", i, record)
		}
	}
	if records[0].success || *records[0].result != "boom" || !records[2].success || *records[2].result != "ok" {
		t.Fatalf("结果不对：%+v", records)
	}
}

func TestRetryStopsAtRetryCount(t *testing.T) {
	logs := &fakeLogs{}
	s := NewScheduler(nil, logs, time.UTC)
	defer stopNow(t, s)
	s.fire(Definition{ID: 1, HandlerName: "missing", RetryCount: 2, RetryInterval: 0})
	waitFor(t, 5*time.Second, func() bool {
		records := logs.snapshot()
		return len(records) == 3 && records[2].ended
	})
	time.Sleep(50 * time.Millisecond)
	records := logs.snapshot()
	if len(records) != 3 {
		t.Fatalf("重试 2 次应写 3 条日志，实际 %d", len(records))
	}
	want := "NoSuchBeanDefinitionException: No bean named 'missing' available"
	if records[0].success || *records[0].result != want {
		t.Fatalf("未登记处理器的结果不对：%q", *records[0].result)
	}
}

func TestNilResultIsNotWritten(t *testing.T) {
	logs := &fakeLogs{}
	s := NewScheduler([]Handler{funcHandler{name: "nil", fn: func(context.Context, *string) (*string, error) {
		return nil, nil
	}}}, logs, time.UTC)
	defer stopNow(t, s)
	s.Trigger(Definition{ID: 1, HandlerName: "nil"})
	waitFor(t, 5*time.Second, func() bool { r := logs.snapshot(); return len(r) == 1 && r[0].ended })
	if r := logs.snapshot()[0]; !r.success || r.result != nil {
		t.Fatalf("返回 nil 时应成功且不写结果：%+v", r)
	}
}

func TestPanicIsRecordedAsFailure(t *testing.T) {
	logs := &fakeLogs{}
	s := NewScheduler([]Handler{funcHandler{name: "panic", fn: func(context.Context, *string) (*string, error) {
		panic("bad")
	}}}, logs, time.UTC)
	defer stopNow(t, s)
	s.Trigger(Definition{ID: 1, HandlerName: "panic", RetryCount: 3})
	waitFor(t, 5*time.Second, func() bool { r := logs.snapshot(); return len(r) == 1 && r[0].ended })
	time.Sleep(50 * time.Millisecond)
	records := logs.snapshot()
	if len(records) != 1 || records[0].success || *records[0].result != "处理器执行异常：bad" {
		t.Fatalf("手动触发不重试，panic 记为失败：%+v", records)
	}
}

func TestLogCreateFailureSkipsHandler(t *testing.T) {
	var calls atomic.Int32
	logs := &fakeLogs{createErr: errors.New("db down")}
	s := NewScheduler([]Handler{funcHandler{name: "h", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, logs, time.UTC)
	s.fire(Definition{ID: 1, HandlerName: "h", RetryCount: 1})
	stopNow(t, s)
	if calls.Load() != 0 {
		t.Fatal("创建日志失败时不应执行处理器")
	}
}

const farCron = "0 0 0 1 1 ? 2099"

// fire 让 definition 到点一次，处理器空闲时返回前已开始执行；之后的触发在远期。
func (s *Scheduler) fire(definition Definition) {
	definition.CronExpression = farCron
	s.Schedule(definition)
	s.fireLocal(s.entryOf(definition.ID), time.Now())
}

// 落后不超过 60 秒的逐个补，超过的合并成最近一次。
func TestLatestDue(t *testing.T) {
	every, err := ParseCron("0/10 * * * * ?")
	if err != nil {
		t.Fatal(err)
	}
	once, err := ParseCron("0 0 0 1 1 ? 2026")
	if err != nil {
		t.Fatal(err)
	}
	second, err := ParseCron("* * * * * ?")
	if err != nil {
		t.Fatal(err)
	}
	third, err := ParseCron("* * 3 * * ?")
	if err != nil {
		t.Fatal(err)
	}
	now := time.Date(2026, 1, 1, 12, 0, 5, 0, time.UTC)
	for _, c := range []struct {
		cron          *Cron
		planned, want time.Time
	}{
		{every, now.Add(-55 * time.Second), now.Add(-55 * time.Second)},
		{every, now.Add(-65 * time.Second), now.Add(-5 * time.Second)},
		{once, now.Add(-12 * time.Hour), now.Add(-12 * time.Hour)},
		{every, now.AddDate(-3, 0, 0), now.Add(-5 * time.Second)},
		{second, now.AddDate(-20, 0, 0), now}, // 逐秒推算要六亿多次
		{third, now.AddDate(0, 0, -40), time.Date(2026, 1, 1, 3, 59, 59, 0, time.UTC)},
	} {
		if got := latestDue(c.cron, c.planned, now, time.UTC); !got.Equal(c.want) {
			t.Errorf("%s 落后到 %s，得到 %s，应为 %s", c.cron, c.planned, got, c.want)
		}
	}
}

func TestScheduleFiresAndUnschedule(t *testing.T) {
	var calls atomic.Int32
	logs := &fakeLogs{}
	s := NewScheduler([]Handler{funcHandler{name: "tick", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, logs, time.UTC)
	defer stopNow(t, s)
	if !s.Schedule(Definition{ID: 3, HandlerName: "tick", CronExpression: "* * * * * ?"}) {
		t.Fatal("应在调度中")
	}
	if ids := s.ScheduledIDs(); len(ids) != 1 || ids[0] != 3 {
		t.Fatalf("ScheduledIDs=%v", ids)
	}
	waitFor(t, 10*time.Second, func() bool { return calls.Load() >= 1 })
	s.Unschedule(3)
	if len(s.ScheduledIDs()) != 0 {
		t.Fatal("停止调度后不应在调度中")
	}
	if s.Schedule(Definition{ID: 4, HandlerName: "tick", CronExpression: "bad"}) {
		t.Fatal("表达式不正确时不应调度")
	}
	// 没有下一次触发：不登记、不计为调度成功，并停止该任务原有的调度
	if !s.Schedule(Definition{ID: 5, HandlerName: "tick", CronExpression: "* * * * * ?"}) {
		t.Fatal("应在调度中")
	}
	if s.Schedule(Definition{ID: 5, HandlerName: "tick", CronExpression: "0 0 0 1 1 ? 2000"}) {
		t.Fatal("没有下一次触发的表达式不应计为调度成功")
	}
	if ids := s.ScheduledIDs(); len(ids) != 0 {
		t.Fatalf("没有下一次触发时应停止原有调度：%v", ids)
	}
}

// KnownIDs 含只有排队中手动触发、不在调度中的任务（「同步」据此移出库里已没有的任务）。
func TestKnownIDsIncludesQueuedOnly(t *testing.T) {
	release := make(chan struct{})
	started := make(chan struct{}, 4)
	s := NewScheduler([]Handler{funcHandler{name: "slow", fn: func(context.Context, *string) (*string, error) {
		started <- struct{}{}
		<-release
		return nil, nil
	}}}, &fakeLogs{}, time.UTC)
	defer stopNow(t, s)
	defer close(release)
	s.Schedule(Definition{ID: 1, HandlerName: "slow", CronExpression: "0 0 0 1 1 ? 2099"})
	s.Trigger(Definition{ID: 2, HandlerName: "slow"}) // 占住处理器
	<-started
	s.Trigger(Definition{ID: 3, HandlerName: "slow"}) // 只有排队、未调度
	waitFor(t, 5*time.Second, func() bool { return s.pendingCount(3) == 1 })
	if ids := s.KnownIDs(); len(ids) != 2 || ids[0] != 1 || ids[1] != 3 {
		t.Fatalf("KnownIDs=%v，期望 [1 3]", ids)
	}
	s.Remove(3)
	if ids := s.KnownIDs(); len(ids) != 1 || ids[0] != 1 {
		t.Fatalf("移出后 KnownIDs=%v", ids)
	}
}

func (s *Scheduler) entryOf(id int64) *entry {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.entries[id]
}

func (s *Scheduler) pendingCount(id int64) int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.pending[id])
}

// 到点时计时所属的 entry 已被替换、暂停或删除：不执行；旧 entry 结束时不移出替换它的新 entry。
func TestFireRequiresCurrentEntry(t *testing.T) {
	var calls atomic.Int32
	s := NewScheduler([]Handler{funcHandler{name: "h", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, &fakeLogs{}, time.UTC)
	defer stopNow(t, s)
	fires := func(e *entry) bool {
		_, current := s.fireLocal(e, time.Now())
		return current
	}
	s.Schedule(Definition{ID: 1, HandlerName: "h", CronExpression: farCron})
	old := s.entryOf(1)
	s.Schedule(Definition{ID: 1, HandlerName: "h", CronExpression: farCron, HandlerParam: ptr("new")})
	replacement := s.entryOf(1)
	if old == nil || replacement == nil || old == replacement {
		t.Fatal("替换后应是新的 entry")
	}
	if fires(old) {
		t.Fatal("已被替换的 entry 到点不应执行")
	}
	s.retire(old)
	if s.entryOf(1) != replacement {
		t.Fatal("旧 entry 结束不应移出替换它的新 entry")
	}
	if !fires(replacement) {
		t.Fatal("当前 entry 到点应执行")
	}
	waitFor(t, 5*time.Second, func() bool { return calls.Load() == 1 })
	s.Unschedule(1)
	if fires(replacement) {
		t.Fatal("暂停后到点不应执行")
	}
	s.Schedule(Definition{ID: 2, HandlerName: "h", CronExpression: farCron})
	removed := s.entryOf(2)
	s.Remove(2)
	if fires(removed) {
		t.Fatal("删除后到点不应执行")
	}
	s.retire(replacement)
	time.Sleep(50 * time.Millisecond)
	if calls.Load() != 1 || len(s.ScheduledIDs()) != 0 {
		t.Fatalf("calls=%d scheduled=%v", calls.Load(), s.ScheduledIDs())
	}
}

// 自然耗尽：最后一次触发后没有下一次，执行后移出调度。
func TestExhaustedScheduleIsRemoved(t *testing.T) {
	var calls atomic.Int32
	s := NewScheduler([]Handler{funcHandler{name: "h", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, &fakeLogs{}, time.UTC)
	defer stopNow(t, s)
	at := time.Now().UTC().Add(2 * time.Second)
	expression := at.Format("5 4 15 2 1 ? 2006") // 指定到秒的唯一一次触发
	if !s.Schedule(Definition{ID: 9, HandlerName: "h", CronExpression: expression}) {
		t.Fatal("应在调度中")
	}
	waitFor(t, 10*time.Second, func() bool { return calls.Load() == 1 && len(s.ScheduledIDs()) == 0 })
	time.Sleep(100 * time.Millisecond)
	if calls.Load() != 1 {
		t.Fatalf("只应触发一次，实际 %d", calls.Load())
	}
}

// 删除取消排队中、尚未开始的手动触发；暂停不取消；正在执行的不受影响。
func TestRemoveCancelsQueuedTriggers(t *testing.T) {
	release := make(chan struct{})
	started := make(chan struct{}, 8)
	logs := &fakeLogs{}
	s := NewScheduler([]Handler{funcHandler{name: "slow", fn: func(context.Context, *string) (*string, error) {
		started <- struct{}{}
		<-release
		return nil, nil
	}}}, logs, time.UTC)
	defer stopNow(t, s)
	s.Trigger(Definition{ID: 1, HandlerName: "slow"}) // 占住处理器
	<-started
	s.Trigger(Definition{ID: 2, HandlerName: "slow"}) // 排队，随后删除
	s.Trigger(Definition{ID: 2, HandlerName: "slow"})
	s.Trigger(Definition{ID: 3, HandlerName: "slow"}) // 排队，随后暂停
	waitFor(t, 5*time.Second, func() bool { return s.pendingCount(2) == 2 && s.pendingCount(3) == 1 })
	s.Remove(2)
	s.Remove(1) // 正在执行：不受影响
	s.Unschedule(3)
	if s.pendingCount(2) != 0 {
		t.Fatal("删除后不应再有排队记录")
	}
	close(release)
	waitFor(t, 5*time.Second, func() bool { r := logs.snapshot(); return len(r) == 2 && r[0].ended && r[1].ended })
	time.Sleep(100 * time.Millisecond)
	records := logs.snapshot()
	if len(records) != 2 || records[0].jobID != 1 || records[1].jobID != 3 || !records[0].success {
		t.Fatalf("应只执行任务 1 与 3：%+v", records)
	}
	if s.pendingCount(3) != 0 {
		t.Fatal("开始执行后应移出排队记录")
	}
}

func TestRootCauseMessage(t *testing.T) {
	err := fmt.Errorf("外层：%w", fmt.Errorf("中间：%w", errors.New("根因")))
	if got := rootCauseMessage(err); got != "根因" {
		t.Fatalf("got %q", got)
	}
	if got := rootCauseMessage(errors.New("单层")); got != "单层" {
		t.Fatalf("got %q", got)
	}
	logs := &fakeLogs{}
	s := NewScheduler([]Handler{funcHandler{name: "wrap", fn: func(context.Context, *string) (*string, error) {
		return nil, err
	}}}, logs, time.UTC)
	defer stopNow(t, s)
	s.Trigger(Definition{ID: 1, HandlerName: "wrap"})
	waitFor(t, 5*time.Second, func() bool { r := logs.snapshot(); return len(r) == 1 && r[0].ended })
	if r := logs.snapshot()[0]; r.success || *r.result != "根因" {
		t.Fatalf("执行日志应记根因：%+v", r)
	}
}

func TestStopCancelsUnresponsiveHandler(t *testing.T) {
	block := make(chan struct{})
	defer close(block)
	started := make(chan struct{})
	s := NewScheduler([]Handler{funcHandler{name: "stuck", fn: func(context.Context, *string) (*string, error) {
		close(started)
		<-block
		return nil, nil
	}}}, &fakeLogs{}, time.UTC)
	s.Trigger(Definition{ID: 1, HandlerName: "stuck"})
	<-started
	ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer cancel()
	if s.Stop(ctx) {
		t.Fatal("处理器不结束时 Stop 应到期返回 false")
	}
	if s.Schedule(Definition{ID: 2, HandlerName: "stuck", CronExpression: "* * * * * ?"}) {
		t.Fatal("停止后不应再调度")
	}
}

// 停止到期取消处理器的 ctx：响应取消的处理器结束后，执行日志照常写入失败结果，不留在 RUNNING。
func TestStopRecordsResultAfterCancel(t *testing.T) {
	logs := &fakeLogs{}
	started := make(chan struct{})
	s := NewScheduler([]Handler{funcHandler{name: "cooperative", fn: func(ctx context.Context, _ *string) (*string, error) {
		close(started)
		<-ctx.Done()
		return nil, ctx.Err()
	}}}, logs, time.UTC)
	s.Trigger(Definition{ID: 1, HandlerName: "cooperative"})
	<-started
	ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer cancel()
	begin := time.Now()
	if s.Stop(ctx) {
		t.Fatal("到期取消时 Stop 应返回 false")
	}
	if elapsed := time.Since(begin); elapsed > time.Second {
		t.Fatalf("处理器响应取消后应立即返回，用时 %s", elapsed)
	}
	records := logs.snapshot()
	if len(records) != 1 || !records[0].ended || records[0].success || *records[0].result != "context canceled" {
		t.Fatalf("取消后应写入失败结果：%+v", records)
	}
}

// 不响应取消的处理器：Stop 至多再等 stopGrace。
func TestStopGraceIsBounded(t *testing.T) {
	block := make(chan struct{})
	defer close(block)
	started := make(chan struct{})
	s := NewScheduler([]Handler{funcHandler{name: "stuck", fn: func(context.Context, *string) (*string, error) {
		close(started)
		<-block
		return nil, nil
	}}}, &fakeLogs{}, time.UTC)
	s.Trigger(Definition{ID: 1, HandlerName: "stuck"})
	<-started
	ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer cancel()
	begin := time.Now()
	s.Stop(ctx)
	if elapsed := time.Since(begin); elapsed < stopGrace || elapsed > stopGrace+2*time.Second {
		t.Fatalf("Stop 用时 %s，期望约 100ms + %s", elapsed, stopGrace)
	}
}

// 停机总期限：Stop 返回时取消执行日志的 ctx，之后才结束的处理器不再写库（结果留在 RUNNING，调用方随后关库）。
func TestStopCancelsLateLogWrite(t *testing.T) {
	logs := &fakeLogs{}
	release := make(chan struct{})
	started := make(chan struct{})
	s := NewScheduler([]Handler{funcHandler{name: "stuck", fn: func(context.Context, *string) (*string, error) {
		close(started)
		<-release
		return nil, nil
	}}}, logs, time.UTC)
	s.Trigger(Definition{ID: 1, HandlerName: "stuck"})
	<-started
	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	if s.Stop(ctx) {
		t.Fatal("处理器不结束时 Stop 应到期返回 false")
	}
	close(release)
	s.running.Wait()
	if r := logs.snapshot(); len(r) != 1 || r[0].ended {
		t.Fatalf("Stop 返回之后不应再写执行日志：%+v", r)
	}
}

// 停止开始后不再开始新的尝试：到点或出队之后、写日志之前停止的同样不执行，也不写日志。
func TestStopSkipsAttemptNotStarted(t *testing.T) {
	logs := &fakeLogs{}
	var calls atomic.Int32
	s := NewScheduler([]Handler{funcHandler{name: "h", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, logs, time.UTC)
	stopNow(t, s)
	s.execute(s.ctx, Definition{ID: 1, HandlerName: "h"}, 0, 0, nil)
	if calls.Load() != 0 || len(logs.snapshot()) != 0 {
		t.Fatalf("停止后不应开始执行：calls=%d logs=%+v", calls.Load(), logs.snapshot())
	}
}

// gatedLogs 创建执行日志时先通知 entered，再等 gate 打开。
type gatedLogs struct {
	*fakeLogs
	entered chan struct{}
	gate    chan struct{}
}

func (g *gatedLogs) CreateJobLog(ctx context.Context, jobID int64, begin time.Time, handlerName string, handlerParam *string,
	executeIndex int) (int64, error) {
	close(g.entered)
	<-g.gate
	return g.fakeLogs.CreateJobLog(ctx, jobID, begin, handlerName, handlerParam, executeIndex)
}

// 写日志期间停止到期（处理器的 ctx 已取消）：不再开始处理器，在宽限期内照常记失败结果。
func TestStopDeadlineDuringLogCreateSkipsHandler(t *testing.T) {
	logs := &gatedLogs{fakeLogs: &fakeLogs{}, entered: make(chan struct{}), gate: make(chan struct{})}
	var calls atomic.Int32
	s := NewScheduler([]Handler{funcHandler{name: "h", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, logs, time.UTC)
	s.Trigger(Definition{ID: 1, HandlerName: "h"})
	<-logs.entered
	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	result := make(chan bool, 1)
	go func() { result <- s.Stop(ctx) }()
	<-s.ctx.Done()
	close(logs.gate)
	if <-result {
		t.Fatal("到期取消时 Stop 应返回 false")
	}
	records := logs.snapshot()
	if calls.Load() != 0 || len(records) != 1 || !records[0].ended || records[0].success ||
		*records[0].result != "context canceled" {
		t.Fatalf("到期后不应开始处理器、应记失败结果：calls=%d logs=%+v", calls.Load(), records)
	}
}

func TestStopCancelsRetryWait(t *testing.T) {
	logs := &fakeLogs{}
	s := NewScheduler(nil, logs, time.UTC)
	s.fire(Definition{ID: 1, HandlerName: "missing", RetryCount: 3, RetryInterval: 60_000})
	waitFor(t, 5*time.Second, func() bool { r := logs.snapshot(); return len(r) == 1 && r[0].ended })
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if !s.Stop(ctx) { // 重试等待中：停止时立即结束等待、不再重试
		t.Fatal("重试等待应随停止结束")
	}
	time.Sleep(50 * time.Millisecond)
	if n := len(logs.snapshot()); n != 1 {
		t.Fatalf("停止后不应继续重试，日志 %d 条", n)
	}
}

// ScheduleFirst：一次性任务的唯一触发时刻在写库期间已过，按传入的第一次触发立即执行一次后移出调度
// （Quartz 到点未触发的触发器随后补触发）；Schedule 从当前时刻起算则不会再触发、不登记。
func TestScheduleFirstFiresPassedLastTime(t *testing.T) {
	var calls atomic.Int32
	s := NewScheduler([]Handler{funcHandler{name: "h", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, &fakeLogs{}, time.UTC)
	defer stopNow(t, s)
	at := time.Now().UTC().Add(time.Second).Truncate(time.Second)
	definition := Definition{ID: 7, HandlerName: "h", CronExpression: at.Format("5 4 15 2 1 ? 2006")}
	cron, err := ParseCron(definition.CronExpression)
	if err != nil {
		t.Fatal(err)
	}
	first, ok, err := cron.NextAfter(time.Now(), time.UTC) // 写库之前算出
	if err != nil || !ok || !first.Equal(at) {
		t.Fatalf("first=%v ok=%v err=%v", first, ok, err)
	}
	time.Sleep(time.Until(at) + 200*time.Millisecond) // 写库期间这一时刻已过
	if s.Schedule(definition) {
		t.Fatal("从当前时刻起算已没有触发，Schedule 不应登记")
	}
	if !s.ScheduleFirst(definition, first) {
		t.Fatal("按写库前算好的第一次触发应在调度中")
	}
	waitFor(t, 5*time.Second, func() bool { return calls.Load() == 1 && len(s.ScheduledIDs()) == 0 })
	time.Sleep(100 * time.Millisecond)
	if calls.Load() != 1 {
		t.Fatalf("只应触发一次，实际 %d", calls.Load())
	}
	// 表达式不能解析时同 Schedule：不登记
	if s.ScheduleFirst(Definition{ID: 8, HandlerName: "h", CronExpression: "bad"}, first) {
		t.Fatal("表达式不正确时不应调度")
	}
}

// ScheduleFirst 的第一次触发未过时按它触发，之后从触发时刻继续按 Cron 计算。
func TestScheduleFirstThenFollowsCron(t *testing.T) {
	var calls atomic.Int32
	s := NewScheduler([]Handler{funcHandler{name: "h", fn: func(context.Context, *string) (*string, error) {
		calls.Add(1)
		return nil, nil
	}}}, &fakeLogs{}, time.UTC)
	defer stopNow(t, s)
	if !s.ScheduleFirst(Definition{ID: 1, HandlerName: "h", CronExpression: "* * * * * ?"}, time.Now().Add(-time.Second)) {
		t.Fatal("应在调度中")
	}
	waitFor(t, 5*time.Second, func() bool { return calls.Load() >= 2 })
}

// Standby：不等待正在执行的处理器即返回；此后不再触发、不再登记调度、「执行一次」不排队，正在执行的处理器继续，
// 随后的 Stop 等它结束。
func TestStandbyStopsFiringWithoutWaiting(t *testing.T) {
	release := make(chan struct{})
	started := make(chan struct{}, 8)
	var calls atomic.Int32
	logs := &fakeLogs{}
	s := NewScheduler([]Handler{
		funcHandler{name: "slow", fn: func(context.Context, *string) (*string, error) {
			started <- struct{}{}
			<-release
			return ptr("done"), nil
		}},
		funcHandler{name: "tick", fn: func(context.Context, *string) (*string, error) {
			calls.Add(1)
			return nil, nil
		}},
	}, logs, time.UTC)
	s.Trigger(Definition{ID: 1, HandlerName: "slow"})
	<-started
	if !s.Schedule(Definition{ID: 2, HandlerName: "tick", CronExpression: "* * * * * ?"}) {
		t.Fatal("应在调度中")
	}
	waitFor(t, 5*time.Second, func() bool { return calls.Load() >= 1 })
	done := make(chan struct{})
	go func() {
		s.Standby()
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("Standby 不应等待正在执行的处理器")
	}
	s.Standby() // 可重复调用
	afterStandby := calls.Load()
	if ids := s.ScheduledIDs(); len(ids) != 0 {
		t.Fatalf("Standby 后不应有调度：%v", ids)
	}
	if s.Schedule(Definition{ID: 3, HandlerName: "tick", CronExpression: "* * * * * ?"}) ||
		s.ScheduleFirst(Definition{ID: 3, HandlerName: "tick", CronExpression: "* * * * * ?"}, time.Now()) {
		t.Fatal("Standby 后不应再登记调度")
	}
	s.Trigger(Definition{ID: 2, HandlerName: "tick"})
	time.Sleep(1500 * time.Millisecond)
	if calls.Load() != afterStandby {
		t.Fatalf("Standby 后不应再执行：%d → %d", afterStandby, calls.Load())
	}
	stopped := make(chan bool, 1)
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		stopped <- s.Stop(ctx)
	}()
	select {
	case <-stopped:
		t.Fatal("Stop 应等正在执行的处理器")
	case <-time.After(200 * time.Millisecond):
	}
	close(release)
	if !<-stopped {
		t.Fatal("处理器结束后 Stop 应返回 true")
	}
	var slowResult *string
	for _, record := range logs.snapshot() {
		if record.jobID == 1 {
			slowResult = record.result
		}
	}
	if slowResult == nil || *slowResult != "done" {
		t.Fatalf("Standby 之前开始的处理器应照常写结果：%v", slowResult)
	}
}
