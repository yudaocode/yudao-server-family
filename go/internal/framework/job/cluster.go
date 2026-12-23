package job

import (
	"context"
	"crypto/rand"
	_ "embed"
	"fmt"
	"log/slog"
	"reflect"
	"strconv"
	"time"

	"github.com/redis/go-redis/v9"
)

//go:embed claim.lua
var claimLua string

//go:embed owner.lua
var ownerLua string

const (
	leaseDuration = 30 * time.Second
	lateSeconds   = 5
	// claimRetry 执行锁被占用时再次认领的间隔。
	claimRetry = 200 * time.Millisecond
)

type cluster struct {
	client  *redis.Client
	current CurrentFunc
	refresh func(context.Context) error
	wake    chan struct{}
}

// CurrentFunc 按库复核计划时刻 planned 的触发（手动触发为零值），返回应执行的定义，nil 为不执行。
type CurrentFunc func(ctx context.Context, d Definition, planned time.Time) (*Definition, error)

// EnableCluster 在装配时启用 Redis 认领。current 在取得租约后普通读库复核，refresh 同步其它实例提交的变更。
func (s *Scheduler) EnableCluster(client *redis.Client, current CurrentFunc, refresh func(context.Context) error) {
	s.cluster = &cluster{client: client, current: current, refresh: refresh, wake: make(chan struct{}, 1)}
}

// Clustered 是否启用了集群模式。
func (s *Scheduler) Clustered() bool { return s.cluster != nil }

// StartRefresh 初次加载成功后开始轮询。未变更的定义沿用原有计时器，防止反复替换吞掉到点的触发。
func (s *Scheduler) StartRefresh() {
	if s.cluster == nil {
		return
	}
	s.timers.Add(1)
	go func() {
		defer s.timers.Done()
		ticker := time.NewTicker(time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-s.stopped:
				return
			case <-ticker.C:
			case <-s.cluster.wake:
			}
			ctx, cancel := context.WithTimeout(s.ctx, 3*time.Second)
			err := s.cluster.refresh(ctx)
			cancel()
			if err != nil {
				slog.Warn("同步集群任务失败", "error", err)
			}
		}
	}()
}

// Matches 判断当前计时器的执行参数是否保持不变。
func (s *Scheduler) Matches(d Definition) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	e := s.entries[d.ID]
	return e != nil && reflect.DeepEqual(e.definition, d)
}

type lease struct {
	client            *redis.Client
	last, lock, token string
}

func newLease(client *redis.Client, d Definition) lease {
	prefix := "job:{" + d.HandlerName + "}:"
	return lease{client, fmt.Sprintf("%s%d:last", prefix, d.ID), prefix + "lock", rand.Text()}
}

// claim 返回认领状态，early 时另带距计划时刻的时间。late 是迟到宽限的秒数，负数不判断迟到。
func (l lease) claim(ctx context.Context, at string, late int) (string, time.Duration, error) {
	reply, err := l.client.Eval(ctx, claimLua, []string{l.last, l.lock}, at, l.token, leaseDuration.Milliseconds(), late).Slice()
	if err != nil {
		return "", 0, err
	}
	return reply[0].(string), time.Duration(reply[1].(int64)) * time.Millisecond, nil
}

func (l lease) renew(ctx context.Context) bool {
	return l.owner(ctx, strconv.FormatInt(leaseDuration.Milliseconds(), 10))
}

func (l lease) owner(ctx context.Context, action string) bool {
	n, err := l.client.Eval(ctx, ownerLua, []string{l.lock}, l.token, action).Int()
	return err == nil && n == 1
}

// claimDue Redis 时钟晚于本机时，按 Redis 给出的差值等到点再认领，此时还没有取锁。等待合计不超过迟到宽限，
// 差得更多时返回 early，由调用方跳过。开始停止时返回空状态。
func claimDue(ctx context.Context, stopped <-chan struct{}, claim func(context.Context) (string, time.Duration, error)) (string, error) {
	deadline := time.Now().Add(lateSeconds * time.Second)
	for {
		status, wait, err := claim(ctx)
		if err != nil || status != "early" || time.Now().Add(wait).After(deadline) {
			return status, err
		}
		select {
		case <-ctx.Done():
			return "", ctx.Err()
		case <-stopped:
			return "", nil
		case <-time.After(wait):
		}
	}
}

// fireCluster 到点后认领计划时刻并执行，返回实际认领的时刻、是否等过执行锁、是否继续计时（见 fireLocal）。
//
// 执行锁被占用时隔 claimRetry 再认领，锁释放后只有一个实例成功。queued 为等过锁，含排在它后面、等待期间已到点的触发，
// 和加入调度时已过的第一次触发：这些不是迟到，不受迟到宽限限制，积压过久按 latestDue 合并。
func (s *Scheduler) fireCluster(e *entry, planned time.Time, queued bool) (time.Time, bool, bool) {
	d := e.definition
	l := newLease(s.cluster.client, d)
	for {
		late := lateSeconds
		if queued {
			late = -1
			planned = latestDue(e.cron, planned, time.Now(), s.loc)
		}
		at := strconv.FormatInt(planned.Unix(), 10)
		status, err := claimDue(s.ctx, e.stop, func(ctx context.Context) (string, time.Duration, error) { return l.claim(ctx, at, late) })
		if err != nil {
			slog.Error("集群任务认领失败", "jobId", d.ID, "error", err)
			return planned, queued, true
		}
		switch status {
		case "": // 等到点期间已替换、暂停、删除或停止
			return planned, queued, false
		case "ok":
			if s.start(e, func() { s.runOwned(l, d, planned) }) {
				return planned, queued, true
			}
			if !l.owner(s.logCtx, "release") {
				slog.Warn("集群任务释放租约失败", "jobId", d.ID)
			}
			return planned, queued, false
		case "busy":
		case "early", "expired":
			slog.Warn("计划时刻与 Redis 时钟相差超过宽限，跳过本次触发", "jobId", d.ID, "status", status)
			return planned, queued, true
		default: // duplicate
			return planned, queued, true
		}
		queued = true
		select {
		case <-e.stop:
			return planned, queued, false
		case <-time.After(claimRetry):
		}
	}
}

// runCluster 手动触发在后台等锁，不改变 Cron 水位。
func (s *Scheduler) runCluster(d Definition) {
	l := newLease(s.cluster.client, d)
	for !s.isStopping() {
		status, _, err := l.claim(s.ctx, "manual", lateSeconds)
		if err != nil {
			slog.Error("集群任务认领失败", "jobId", d.ID, "error", err)
			return
		}
		if status == "ok" {
			s.runOwned(l, d, time.Time{})
			return
		}
		select {
		case <-s.stopped:
			return
		case <-time.After(claimRetry):
		}
	}
}

func (s *Scheduler) runOwned(l lease, d Definition, planned time.Time) {
	ctx, cancel := context.WithCancel(s.ctx)
	done := make(chan struct{})
	go func() {
		defer close(done)
		ticker := time.NewTicker(leaseDuration / 3)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				if !l.renew(ctx) {
					slog.Warn("集群任务失去租约，取消执行", "jobId", d.ID)
					cancel()
					return
				}
			}
		}
	}()
	defer func() {
		cancel()
		<-done
		if !l.owner(s.logCtx, "release") {
			slog.Warn("集群任务释放租约失败", "jobId", d.ID)
		}
	}()
	// 本实例的定义可能还没同步。计划时刻已经认领，其它实例不会再执行，所以按库里的定义执行而不是放弃
	current, err := s.cluster.current(ctx, d, planned)
	if err != nil {
		slog.Error("集群任务复核失败", "jobId", d.ID, "error", err)
		return
	}
	if current == nil || !reflect.DeepEqual(*current, d) {
		select {
		case s.cluster.wake <- struct{}{}:
		default:
		}
	}
	switch {
	case current == nil:
	case planned.IsZero():
		s.execute(ctx, *current, 0, 0, &l)
	default:
		s.execute(ctx, *current, current.RetryCount, current.RetryInterval, &l)
	}
}
