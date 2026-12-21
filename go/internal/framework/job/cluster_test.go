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
		if got, err := l.claim(ctx, at); err != nil || got != want {
			t.Fatalf("%s: %s %v", at, got, err)
		}
	}
	at := func(offset int64) string { return strconv.FormatInt(now.Unix()+offset, 10) }
	check(a, at(20), "outside")
	check(a, at(-10), "outside")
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

func TestClaimWithSkew(t *testing.T) {
	failure := errors.New("connection failed")
	for _, tc := range []struct {
		at, status string
		err        error
		want       int
	}{
		{"42", "outside", nil, 2}, {"manual", "outside", nil, 1}, {"42", "busy", nil, 1}, {"42", "duplicate", nil, 1}, {"42", "ok", nil, 1}, {"42", "", failure, 1},
	} {
		calls := 0
		got, err := claimWithSkew(t.Context(), tc.at, func(_ context.Context, at string) (string, error) {
			calls++
			if at != tc.at {
				t.Fatal("重试改变计划时刻")
			}
			return tc.status, tc.err
		})
		if calls != tc.want || got != tc.status || err != tc.err {
			t.Fatalf("%+v: %d %s %v", tc, calls, got, err)
		}
	}
}
