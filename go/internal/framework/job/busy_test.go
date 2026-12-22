package job

import (
	"context"
	"slices"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"
)

// 处理器忙时到点的触发等它结束后逐个补上，不并发、不丢失（Quartz 只在触发时推进 next_fire_time）；落后超过 60 秒的
// 合并成一次，之后照常。虚拟时钟从整秒开始，断言每次开始执行的时刻。
func TestBusyHandlerDelaysCronFires(t *testing.T) {
	for _, c := range []struct {
		name, cron   string
		first, until time.Duration // 第一次执行的时长与观察的时长，其余执行立即结束
		want         []time.Duration
	}{
		{"逐个补上", "* * * * * ?", 3500 * time.Millisecond, 4500 * time.Millisecond,
			[]time.Duration{0, 3500 * time.Millisecond, 3500 * time.Millisecond, 3500 * time.Millisecond, 4 * time.Second}},
		{"积压过久合并", "0/10 * * * * ?", 75 * time.Second, 85 * time.Second,
			[]time.Duration{0, 75 * time.Second, 80 * time.Second}},
	} {
		t.Run(c.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				begin := time.Now()
				var starts []time.Duration // 同一处理器串行执行，不加锁
				var running atomic.Int32
				s := NewScheduler([]Handler{funcHandler{name: "slow", fn: func(context.Context, *string) (*string, error) {
					if running.Add(1) != 1 {
						t.Error("同一处理器并发执行")
					}
					defer running.Add(-1)
					starts = append(starts, time.Since(begin))
					if len(starts) == 1 {
						time.Sleep(c.first)
					}
					return nil, nil
				}}}, &fakeLogs{}, time.UTC)
				defer stopNow(t, s)
				if !s.ScheduleFirst(Definition{ID: 1, HandlerName: "slow", CronExpression: c.cron}, begin) {
					t.Fatal("应在调度中")
				}
				time.Sleep(c.until)
				synctest.Wait()
				if !slices.Equal(starts, c.want) {
					t.Errorf("开始执行的时刻 %v，应为 %v", starts, c.want)
				}
			})
		})
	}
}

// 等待处理器期间暂停、删除或替换：等待中的触发作废。没有取消时一次性任务的唯一触发不丢，执行后移出调度。
func TestBusyHandlerCancelledFires(t *testing.T) {
	const far = "0 0 0 1 1 ? 2099"
	for _, c := range []struct {
		name   string
		change func(*Scheduler)
		calls  int32
		ids    []int64
	}{
		{"不变", func(*Scheduler) {}, 2, []int64{}},
		{"暂停", func(s *Scheduler) { s.Unschedule(2) }, 1, []int64{}},
		{"删除", func(s *Scheduler) { s.Remove(2) }, 1, []int64{}},
		{"替换", func(s *Scheduler) { s.Schedule(Definition{ID: 2, HandlerName: "slow", CronExpression: far}) }, 1, []int64{2}},
	} {
		t.Run(c.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				var calls atomic.Int32
				s := NewScheduler([]Handler{funcHandler{name: "slow", fn: func(context.Context, *string) (*string, error) {
					calls.Add(1)
					time.Sleep(3 * time.Second)
					return nil, nil
				}}}, &fakeLogs{}, time.UTC)
				defer stopNow(t, s)
				s.Trigger(Definition{ID: 1, HandlerName: "slow"}) // 占住处理器 3 秒
				synctest.Wait()
				if !s.ScheduleFirst(Definition{ID: 2, HandlerName: "slow", CronExpression: "0 0 0 1 1 ? 2000"}, time.Now()) {
					t.Fatal("应在调度中")
				}
				time.Sleep(time.Second) // 已到点，在等处理器
				c.change(s)
				time.Sleep(10 * time.Second)
				synctest.Wait()
				if ids := s.ScheduledIDs(); calls.Load() != c.calls || !slices.Equal(ids, c.ids) {
					t.Errorf("执行 %d 次，应为 %d；调度中 %v，应为 %v", calls.Load(), c.calls, ids, c.ids)
				}
			})
		})
	}
}
