package job

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"runtime/debug"
	"slices"
	"sync"
	"time"
)

// Handler 任务处理器，对应 Java JobHandler。Name 是 Java 的 Bean 名（infra_job.handler_name）。
// Execute 返回的结果写进执行日志；返回 nil 时不写（Java updateById 跳过 null，列保持默认的空串）。
type Handler interface {
	Name() string
	Execute(ctx context.Context, param *string) (*string, error)
}

// LogService 执行日志的写入，对应 Java JobLogFrameworkService（由 infra 实现）。
type LogService interface {
	CreateJobLog(ctx context.Context, jobID int64, beginTime time.Time, handlerName string, handlerParam *string,
		executeIndex int) (int64, error)
	UpdateJobLogResult(ctx context.Context, logID int64, endTime time.Time, duration int, success bool, result *string) error
}

// Definition 调度用到的任务定义（infra_job 一行）。
type Definition struct {
	ID             int64
	HandlerName    string
	HandlerParam   *string
	CronExpression string
	RetryCount     int
	RetryInterval  int // 毫秒
}

// Scheduler 默认本地调度，集群模式由 Redis 认领，不读写 qrtz_*，不需要额外的表。
//
//   - 每个调度中的任务一个计时 goroutine，按 Cron 算出下一次触发、到点在独立的 goroutine 里执行处理器，
//     计时不会被处理器卡住。停机期间错过的触发不补跑，启动后从下一次有效触发开始。
//   - 到点后先在锁内确认计时所属的 entry 仍是该任务当前的调度（未被替换、暂停或删除、未在停止），否则不执行；
//     没有下一次触发（自然耗尽）或计算出错时，计时结束并移出调度，已被替换的新 entry 不受影响。
//   - 同一处理器同一时刻只执行一次（Java @DisallowConcurrentExecution）：到点时该处理器仍在执行（含重试）则跳过
//     本次触发；手动触发排队等待，与其它执行串行。删除任务（Remove）时取消它排队中、尚未开始的手动触发。
//   - 失败后按重试次数与间隔（毫秒）重试，每次尝试写一条执行日志，execute_index 从 1 递增；手动触发不重试。
//   - 停止时不再触发、不再开始新的尝试（含已到点、尚未写日志的第一次），等计时 goroutine 与正在执行的处理器结束；
//     到期后取消处理器的 ctx，再至多等 stopGrace 让响应取消的处理器写完结果。执行日志的读写不用处理器的 ctx，
//     每次限时 logWriteTimeout，取消后仍能写完；Stop 返回时一并取消，之后不再写库（停机总期限，见 Stop）。
type Scheduler struct {
	cluster  *cluster
	handlers map[string]Handler
	logs     LogService
	loc      *time.Location

	ctx       context.Context // 处理器的 ctx，Stop 到期时取消
	cancel    context.CancelFunc
	logCtx    context.Context // 执行日志读写的父 ctx，Stop 返回前取消
	logCancel context.CancelFunc

	mu       sync.Mutex
	entries  map[int64]*entry
	busy     map[string]chan struct{}               // 每个处理器一个容量为 1 的信号量
	pending  map[int64]map[*pendingTrigger]struct{} // 按任务编号：排队中、尚未开始的手动触发
	stopping bool
	stopped  chan struct{}  // Stop 开始时关闭：重试等待与排队的手动触发随即结束
	running  sync.WaitGroup // 执行中的处理器
	timers   sync.WaitGroup // 计时 goroutine
}

type entry struct {
	definition Definition
	cron       *Cron
	first      time.Time // 第一次触发：Schedule 时算出，或 ScheduleFirst 传入（可能已过，立即触发）
	stop       chan struct{}
}

const (
	// logWriteTimeout 每次写执行日志（创建与记结果）的时限。
	logWriteTimeout = 10 * time.Second
	// stopGrace Stop 到期取消处理器的 ctx 之后，再等处理器结束、写完执行日志的时限。
	stopGrace = 3 * time.Second
)

// pendingTrigger 一次排队中的手动触发；cancelled 由 Remove 在 mu 内置位。
type pendingTrigger struct {
	cancelled bool
}

// NewScheduler 构造调度器，handlers 按 Name 登记（重名时后者覆盖），loc 是 Cron 换算的时区。
func NewScheduler(handlers []Handler, logs LogService, loc *time.Location) *Scheduler {
	ctx, cancel := context.WithCancel(context.Background())
	logCtx, logCancel := context.WithCancel(context.Background())
	byName := make(map[string]Handler, len(handlers))
	for _, handler := range handlers {
		byName[handler.Name()] = handler
	}
	return &Scheduler{handlers: byName, logs: logs, loc: loc, ctx: ctx, cancel: cancel, logCtx: logCtx, logCancel: logCancel,
		entries: map[int64]*entry{}, busy: map[string]chan struct{}{}, pending: map[int64]map[*pendingTrigger]struct{}{},
		stopped: make(chan struct{})}
}

// Register 追加登记处理器（重名时后者覆盖）。只在装配阶段、开始调度与对外服务之前调用：之后登记表只读，不加锁。
func (s *Scheduler) Register(handlers ...Handler) {
	for _, handler := range handlers {
		s.handlers[handler.Name()] = handler
	}
}

// HasHandler 处理器是否已登记（Java 按 Bean 名查找 JobHandler）。
func (s *Scheduler) HasHandler(name string) bool {
	_, ok := s.handlers[name]
	return ok
}

// Location Cron 换算的时区。
func (s *Scheduler) Location() *time.Location { return s.loc }

// Schedule 按 definition 替换该任务的调度，返回是否在调度中：表达式不能解析、没有下一次触发或计算出错时
// 只停止旧的调度、不登记（不计为调度成功）。正在执行的处理器与排队中的手动触发不受影响。
func (s *Scheduler) Schedule(definition Definition) bool {
	cron, err := ParseCron(definition.CronExpression)
	var first time.Time
	ok := false
	if err == nil {
		first, ok, err = cron.NextAfter(time.Now(), s.loc)
	}
	return s.schedule(definition, cron, first, ok, err)
}

// ScheduleFirst 同 Schedule，但第一次触发用调用方先算好的 first（任务创建、修改在写库之前按同一表达式算出，
// 对应 Quartz 加入调度时存进触发器的下一次触发时间）：first 已过时立即触发一次（Cron 触发器默认的 misfire 策略
// MISFIRE_INSTRUCTION_SMART_POLICY 即 FIRE_ONCE_NOW），之后从当前时刻起算；没有之后的触发时计时随之结束。
// 不会因为写库期间这一时刻已过而跳过一次性任务的最后一次触发。
func (s *Scheduler) ScheduleFirst(definition Definition, first time.Time) bool {
	cron, err := ParseCron(definition.CronExpression)
	return s.schedule(definition, cron, first, err == nil, err)
}

func (s *Scheduler) schedule(definition Definition, cron *Cron, first time.Time, ok bool, err error) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.unscheduleLocked(definition.ID)
	if s.stopping {
		return false
	}
	switch {
	case cron == nil:
		slog.Warn("定时任务的 CRON 表达式不正确，不调度", "jobId", definition.ID, "cron", definition.CronExpression)
		return false
	case err != nil:
		slog.Error("定时任务计算第一次触发时间失败，不调度", "jobId", definition.ID, "error", err)
		return false
	case !ok:
		slog.Info("定时任务没有下一次触发时间，不调度", "jobId", definition.ID)
		return false
	}
	e := &entry{definition: definition, cron: cron, first: first, stop: make(chan struct{})}
	s.entries[definition.ID] = e
	s.timers.Add(1)
	go s.loop(e)
	return true
}

// Unschedule 停止该任务的调度（暂停）；正在执行的处理器与排队中的手动触发不受影响。
func (s *Scheduler) Unschedule(id int64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.unscheduleLocked(id)
}

// Remove 任务已删除：停止调度，并取消它排队中、尚未开始的手动触发（Java deleteJob 连同任务的触发器一起删除）。
// 正在执行的处理器不受影响。
func (s *Scheduler) Remove(id int64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.unscheduleLocked(id)
	for p := range s.pending[id] {
		p.cancelled = true
	}
	delete(s.pending, id)
}

func (s *Scheduler) unscheduleLocked(id int64) {
	if e, ok := s.entries[id]; ok {
		close(e.stop)
		delete(s.entries, id)
	}
}

// ScheduledIDs 调度中的任务编号，升序。
func (s *Scheduler) ScheduledIDs() []int64 {
	s.mu.Lock()
	defer s.mu.Unlock()
	ids := make([]int64, 0, len(s.entries))
	for id := range s.entries {
		ids = append(ids, id)
	}
	slices.Sort(ids)
	return ids
}

// KnownIDs 调度中或有排队中手动触发的任务编号，升序（「同步」据此找出库里已没有的任务）。
func (s *Scheduler) KnownIDs() []int64 {
	s.mu.Lock()
	defer s.mu.Unlock()
	ids := make([]int64, 0, len(s.entries)+len(s.pending))
	for id := range s.entries {
		ids = append(ids, id)
	}
	for id := range s.pending {
		if _, ok := s.entries[id]; !ok {
			ids = append(ids, id)
		}
	}
	slices.Sort(ids)
	return ids
}

func (s *Scheduler) loop(e *entry) {
	defer s.timers.Done()
	var last time.Time
	for {
		next := e.first // 第一次用 Schedule 算好的触发时间
		if !last.IsZero() {
			from := time.Now()
			if last.After(from) {
				from = last
			}
			var ok bool
			var err error
			next, ok, err = e.cron.NextAfter(from, s.loc)
			if err != nil {
				slog.Error("定时任务计算下一次触发时间失败，停止调度", "jobId", e.definition.ID, "error", err)
				s.retire(e)
				return
			}
			if !ok {
				slog.Info("定时任务没有下一次触发时间，停止调度", "jobId", e.definition.ID)
				s.retire(e)
				return
			}
		}
		timer := time.NewTimer(time.Until(next))
		select {
		case <-e.stop:
			timer.Stop()
			return
		case <-timer.C:
		}
		last = next
		if !s.fireIf(e.definition, e, next) {
			return
		}
	}
}

// retire 计时结束（没有下一次触发或计算出错）：e 仍是该任务当前的 entry 时移出调度；已被替换的新 entry 不动。
func (s *Scheduler) retire(e *entry) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.entries[e.definition.ID] == e {
		s.unscheduleLocked(e.definition.ID)
	}
}

// fire Cron 到点：处理器空闲时在独立 goroutine 里执行，仍在执行时跳过本次。
func (s *Scheduler) fire(definition Definition) {
	s.fireIf(definition, nil, time.Now())
}

// fireIf 同 fire；e 不为 nil 时先在锁内确认它仍是该任务当前的 entry（计时与替换、暂停、删除并发时，
// select 可能先选中已到点的计时），不是时不执行并返回 false，计时随之结束。
func (s *Scheduler) fireIf(definition Definition, e *entry, planned time.Time) bool {
	s.mu.Lock()
	if s.stopping || (e != nil && s.entries[definition.ID] != e) {
		s.mu.Unlock()
		return false
	}
	if s.cluster != nil {
		s.running.Add(1)
		s.mu.Unlock()
		go func() {
			defer s.running.Done()
			s.runCluster(definition, planned)
		}()
		return true
	}
	sem := s.semaphoreLocked(definition.HandlerName)
	select {
	case sem <- struct{}{}:
	default:
		s.mu.Unlock()
		slog.Info("定时任务的处理器仍在执行，跳过本次触发", "jobId", definition.ID, "handler", definition.HandlerName)
		return true
	}
	s.running.Add(1)
	s.mu.Unlock()
	go func() {
		defer s.running.Done()
		defer func() { <-sem }()
		s.execute(s.ctx, definition, definition.RetryCount, definition.RetryInterval, nil)
	}()
	return true
}

// Trigger 「执行一次」：后台执行一次、不重试（SchedulerManager#triggerJob 不带重试参数），与同一处理器的其它执行串行；
// 立即返回，不等待结果。停止中时什么也不做；排队期间任务被 Remove 或调度器停止时不再执行。
func (s *Scheduler) Trigger(definition Definition) {
	s.mu.Lock()
	if s.stopping {
		s.mu.Unlock()
		return
	}
	sem := s.semaphoreLocked(definition.HandlerName)
	p := &pendingTrigger{}
	queued := s.pending[definition.ID]
	if queued == nil {
		queued = map[*pendingTrigger]struct{}{}
		s.pending[definition.ID] = queued
	}
	queued[p] = struct{}{}
	s.running.Add(1)
	s.mu.Unlock()
	go func() {
		defer s.running.Done()
		select {
		case sem <- struct{}{}:
		case <-s.stopped:
			s.dequeue(definition.ID, p)
			return
		}
		defer func() { <-sem }()
		if !s.dequeue(definition.ID, p) {
			return
		}
		if s.cluster != nil {
			s.runCluster(definition, time.Time{})
			return
		}
		s.execute(s.ctx, definition, 0, 0, nil)
	}()
}

// dequeue 排队结束（已取得处理器或调度器停止）：移出排队记录，返回是否仍可开始（未被 Remove 取消、未在停止）。
func (s *Scheduler) dequeue(id int64, p *pendingTrigger) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if queued := s.pending[id]; queued != nil {
		delete(queued, p)
		if len(queued) == 0 {
			delete(s.pending, id)
		}
	}
	return !p.cancelled && !s.stopping
}

func (s *Scheduler) semaphoreLocked(handlerName string) chan struct{} {
	sem, ok := s.busy[handlerName]
	if !ok {
		sem = make(chan struct{}, 1)
		s.busy[handlerName] = sem
	}
	return sem
}

func (s *Scheduler) isStopping() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.stopping
}

// execute JobHandlerInvoker#executeInternal 与 handleException：每次尝试先写 RUNNING 日志再执行处理器，
// 写日志失败时不执行处理器、按失败处理（Java 的 createJobLog 在同一个 try 里）。
// 停止开始后不再开始新的尝试（含第一次：到点或出队之后、写日志之前停止的同样不执行）。
func (s *Scheduler) execute(ctx context.Context, definition Definition, retryCount, retryInterval int, held *lease) {
	for refireCount := 0; ; refireCount++ {
		if s.isStopping() || ctx.Err() != nil {
			return
		}
		// 两次尝试的间隔可能短于续租周期。重试之前核对持有者，失锁后不再写新的执行日志。
		if held != nil && refireCount > 0 && !held.renew(ctx) {
			slog.Warn("集群任务失去租约，停止重试", "jobId", definition.ID)
			return
		}
		success := s.attempt(ctx, definition, refireCount+1)
		if success || refireCount >= retryCount {
			return
		}
		if retryInterval > 0 {
			timer := time.NewTimer(time.Duration(retryInterval) * time.Millisecond)
			select {
			case <-timer.C:
			case <-ctx.Done():
				timer.Stop()
				return
			case <-s.stopped:
				timer.Stop()
				return
			}
		}
	}
}

func (s *Scheduler) attempt(ctx context.Context, definition Definition, executeIndex int) bool {
	begin := time.Now()
	createCtx, cancelCreate := context.WithTimeout(s.logCtx, logWriteTimeout)
	logID, err := s.logs.CreateJobLog(createCtx, definition.ID, begin, definition.HandlerName, definition.HandlerParam, executeIndex)
	cancelCreate()
	var result *string
	if err == nil {
		// 写日志期间停止已到期（处理器的 ctx 已取消）：不再开始处理器，按失败记结果
		if err = ctx.Err(); err == nil {
			result, err = s.invoke(ctx, definition)
		}
	} else {
		slog.Error("创建定时任务日志失败", "jobId", definition.ID, "error", err)
		logID = 0
	}
	end := time.Now()
	success := err == nil
	if !success {
		message := rootCauseMessage(err)
		result = &message
		slog.Warn("定时任务执行失败", "jobId", definition.ID, "handler", definition.HandlerName,
			"executeIndex", executeIndex, "error", err.Error(), "rootCause", message)
	}
	if logID != 0 {
		duration := int(end.Sub(begin).Milliseconds())
		// 不用处理器的 ctx：停止到期取消处理器后，结果照常写入（限时、不晚于 Stop 返回），不留在 RUNNING
		updateCtx, cancelUpdate := context.WithTimeout(s.logCtx, logWriteTimeout)
		defer cancelUpdate()
		if err := s.logs.UpdateJobLogResult(updateCtx, logID, end, duration, success, result); err != nil {
			slog.Error("记录定时任务执行日志失败", "jobId", definition.ID, "logId", logID, "success", success, "error", err)
		}
	}
	return success
}

// rootCauseMessage 执行日志的结果：沿 errors.Unwrap 取最内层错误的文本（Java getRootCauseMessage 取根因异常的
// 「类简称: 消息」，Go 的错误没有对应的类名，只取文本）；完整的包装链只进运行日志。
func rootCauseMessage(err error) string {
	for {
		inner := errors.Unwrap(err)
		if inner == nil {
			return err.Error()
		}
		err = inner
	}
}

// invoke 执行处理器；未登记时同 Java applicationContext.getBean 的异常，panic 记为失败。
func (s *Scheduler) invoke(ctx context.Context, definition Definition) (result *string, err error) {
	handler, ok := s.handlers[definition.HandlerName]
	if !ok {
		return nil, fmt.Errorf("NoSuchBeanDefinitionException: No bean named '%s' available", definition.HandlerName)
	}
	defer func() {
		if r := recover(); r != nil {
			slog.Error("定时任务的处理器 panic", "jobId", definition.ID, "handler", definition.HandlerName,
				"panic", fmt.Sprintf("%T", r), "stack", string(debug.Stack()))
			result, err = nil, fmt.Errorf("处理器执行异常：%v", r)
		}
	}()
	return handler.Execute(ctx, definition.HandlerParam)
}

// Standby 停止接受触发（Stop 的第一步，不等待）：此后不再触发、不再开始新的尝试，重试等待与排队的手动触发立即结束，
// 调度全部移除、Schedule 不再登记；正在执行的处理器继续，由随后的 Stop 等待。应用停机时先于 HTTP 排空调用，
// 对应 Spring 先停 SchedulerFactoryBean（SmartLifecycle，Quartz standby）、再优雅关闭 Web 服务器的顺序。可重复调用。
func (s *Scheduler) Standby() {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.stopping {
		s.stopping = true
		close(s.stopped)
	}
	for id := range s.entries {
		s.unscheduleLocked(id)
	}
}

// Stop 停止调度：不再触发、不再开始新的尝试（重试等待与排队的手动触发立即结束），等计时 goroutine 与正在执行的
// 处理器结束并返回 true。ctx 结束时取消处理器的 ctx（协作取消），再至多等 stopGrace 让响应取消的处理器写完执行日志，
// 返回 false；仍不结束的处理器不再等待。等待计时、等待处理器与写执行日志共用这一个总期限：总时长不超过 ctx 的时限
// 加 stopGrace，返回前取消执行日志的 ctx，之后仍在运行的处理器不再写库（调用方随后关库）。
func (s *Scheduler) Stop(ctx context.Context) bool {
	s.Standby()
	defer s.logCancel()
	done := make(chan struct{})
	go func() {
		s.timers.Wait()
		s.running.Wait()
		close(done)
	}()
	select {
	case <-done:
		s.cancel()
		return true
	case <-ctx.Done():
		s.cancel()
		grace := time.NewTimer(stopGrace)
		defer grace.Stop()
		select {
		case <-done:
		case <-grace.C:
			slog.Warn("停止调度：取消后仍有处理器未结束，不再等待")
		}
		return false
	}
}
