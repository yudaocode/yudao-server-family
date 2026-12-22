package job

import (
	"context"
	"crypto/rand"
	"errors"
	"os"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/redis/go-redis/v9"
)

func TestClusterMatches(t *testing.T) {
	s := NewScheduler(nil, &fakeLogs{}, time.UTC)
	defer stopNow(t, s)
	d := Definition{ID: 1, HandlerName: "h", HandlerParam: ptr("a"), CronExpression: "0 0 0 * * ?"}
	if !s.Schedule(d) {
		t.Fatal("调度失败")
	}
	d.HandlerParam = ptr("a")
	if !s.Matches(d) {
		t.Fatal("参数值相等时应保留计时器")
	}
	d.RetryInterval++
	if s.Matches(d) {
		t.Fatal("重试配置已变化")
	}
}

func clusterRedis(t *testing.T) (*redis.Client, Definition) {
	raw := os.Getenv("YUDAO_TEST_REDIS_URL")
	if raw == "" {
		t.Skip("未指定测试 Redis")
	}
	opts, err := redis.ParseURL(raw)
	if err != nil {
		t.Fatal("测试 Redis 地址不合法")
	}
	client := redis.NewClient(opts)
	d := Definition{ID: 1, HandlerName: rand.Text()}
	l := newLease(client, d)
	t.Cleanup(func() { client.Del(context.Background(), l.lock, l.last); client.Close() })
	return client, d
}

func TestClusterClaims(t *testing.T) {
	client, d := clusterRedis(t)
	ctx := t.Context()
	a, b := newLease(client, d), newLease(client, d)
	now, err := client.Time(ctx).Result()
	if err != nil {
		t.Fatal(err)
	}
	check := func(l lease, at, want string) {
		t.Helper()
		if got, _, err := l.claim(ctx, at); err != nil || got != want {
			t.Fatalf("%s: %s %v", at, got, err)
		}
	}
	at := func(offset int64) string { return strconv.FormatInt(now.Unix()+offset, 10) }
	check(a, at(20), "early")
	check(a, at(-10), "expired")
	check(a, at(-2), "ok")
	check(b, at(-2), "duplicate")
	check(b, at(-1), "busy")
	if b.owner(ctx, "release") || b.renew(ctx) || !a.renew(ctx) || !a.owner(ctx, "release") {
		t.Fatal("持有者检查失败")
	}
	check(b, at(-1), "duplicate")
	check(b, "manual", "ok")
	if got := client.Get(ctx, a.last).Val(); got != at(-1) {
		t.Fatal(got)
	}
}

func TestClusterExecution(t *testing.T) {
	client, d := clusterRedis(t)
	var calls atomic.Int32
	logs := &fakeLogs{}
	d.RetryCount = 2
	l := newLease(client, d)
	handler := funcHandler{name: d.HandlerName, fn: func(ctx context.Context, _ *string) (*string, error) {
		if calls.Add(1) == 1 {
			// 处理器失败返回前锁已交给其他实例，不能重试或删除新锁。
			if err := client.Set(ctx, l.lock, "other", time.Minute).Err(); err != nil {
				t.Error(err)
			}
		}
		return nil, errors.New("failed")
	}}
	var workers sync.WaitGroup
	var schedulers []*Scheduler
	now, err := client.Time(t.Context()).Result()
	if err != nil {
		t.Fatal(err)
	}
	for range 2 {
		s := NewScheduler([]Handler{handler}, logs, time.UTC)
		s.EnableCluster(client, func(context.Context, Definition, bool) (bool, error) { return true, nil }, nil)
		schedulers = append(schedulers, s)
		defer stopNow(t, s)
		workers.Go(func() { s.runCluster(d, now) })
	}
	workers.Wait()
	if calls.Load() != 1 || len(logs.snapshot()) != 1 || client.Get(t.Context(), l.lock).Val() != "other" {
		t.Fatal("重复执行或误删锁")
	}
	schedulers[0].Trigger(d)
	time.Sleep(250 * time.Millisecond)
	if calls.Load() != 1 {
		t.Fatal("手动触发没有等锁")
	}
	client.Del(t.Context(), l.lock)
	waitFor(t, 3*time.Second, func() bool { return calls.Load() == 2 && client.Exists(t.Context(), l.lock).Val() == 0 })
	if len(logs.snapshot()) != 2 {
		t.Fatal("手动触发不应重试")
	}
}

// 本机时钟比 Redis 快两秒：等到 Redis 到点才执行，且只执行一次。快过宽限的不执行，也不写计划时刻。
func TestClusterWaitsForRedisClock(t *testing.T) {
	client, d := clusterRedis(t)
	l := newLease(client, d)
	now, err := client.Time(t.Context()).Result()
	if err != nil {
		t.Fatal(err)
	}
	var early atomic.Bool
	var calls atomic.Int32
	planned := now.Truncate(time.Second).Add(2 * time.Second)
	handler := funcHandler{name: d.HandlerName, fn: func(ctx context.Context, _ *string) (*string, error) {
		calls.Add(1)
		if at, err := client.Time(ctx).Result(); err != nil || at.Before(planned) {
			early.Store(true)
		}
		return nil, nil
	}}
	s := NewScheduler([]Handler{handler}, &fakeLogs{}, time.UTC)
	defer stopNow(t, s)
	s.EnableCluster(client, func(context.Context, Definition, bool) (bool, error) { return true, nil }, nil)
	s.runCluster(d, now.Add(time.Minute))
	if calls.Load() != 0 || client.Exists(t.Context(), l.last, l.lock).Val() != 0 {
		t.Fatal("超过宽限的计划时刻不应认领")
	}
	var workers sync.WaitGroup
	for range 2 {
		workers.Go(func() { s.runCluster(d, planned) })
	}
	workers.Wait()
	if calls.Load() != 1 || early.Load() {
		t.Fatalf("应在 Redis 到点后执行一次：%d %v", calls.Load(), early.Load())
	}
}

func TestClaimDue(t *testing.T) {
	type reply struct {
		status string
		wait   time.Duration
		err    error
	}
	failure := errors.New("connection failed")
	closed := make(chan struct{})
	close(closed)
	for name, tc := range map[string]struct {
		stopped <-chan struct{}
		replies []reply
		status  string
		err     error
	}{
		"到点后认领":   {nil, []reply{{"early", 10 * time.Millisecond, nil}, {"ok", 0, nil}}, "ok", nil},
		"等待后已被认领": {nil, []reply{{"early", time.Millisecond, nil}, {"duplicate", 0, nil}}, "duplicate", nil},
		"早于宽限":    {nil, []reply{{"early", time.Minute, nil}}, "early", nil},
		"过期不等待":   {nil, []reply{{"expired", 0, nil}}, "expired", nil},
		"忙时不等待":   {nil, []reply{{"busy", 0, nil}}, "busy", nil},
		"请求失败":    {nil, []reply{{"", 0, failure}}, "", failure},
		"停止时不再等":  {closed, []reply{{"early", 4 * time.Second, nil}}, "", nil},
	} {
		t.Run(name, func(t *testing.T) {
			calls := 0
			got, err := claimDue(t.Context(), tc.stopped, func(context.Context) (string, time.Duration, error) {
				if calls == len(tc.replies) {
					t.Fatal("多余的认领")
				}
				r := tc.replies[calls]
				calls++
				return r.status, r.wait, r.err
			})
			if calls != len(tc.replies) || got != tc.status || err != tc.err {
				t.Fatalf("%d %s %v", calls, got, err)
			}
		})
	}
}
