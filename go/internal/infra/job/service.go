// Package job 定时任务与执行日志，对应 Java JobController、JobLogController、JobServiceImpl、JobLogServiceImpl
// 与 JobMapper、JobLogMapper；调度在 framework/job（go/AGENTS.md 第 9 节）。
//
// infra_job、infra_job_log 的 JobDO、JobLogDO 标注 @TenantIgnore，表没有 tenant_id 列，所有租户共用。
//
// 调度以 infra_job 为准。本地模式只有一个调度实例（go/AGENTS.md 第 9 节），任务的改动与调度对齐在同一把进程内的
// 锁里串行：创建、修改（处理器名查重 → 写库 → 替换调度）、改状态、删除、「执行一次」（确认存在 → 排队）、启动与
// 「同步」（读库 → 对齐调度）。因此同一处理器名的并发创建只有一个成功，修改的查重用同一约束；删除之后不会再有
// 新的排队，已排队未开始的随删除取消。这把锁不是持久认领，不约束其它进程或直接写库。集群模式的创建与修改另在写库
// 事务里持有数据库命名锁并重新查重（saveTransaction），多个实例同时保存同名处理器时只有一个成功。
// 等锁与校验、查询用请求的 ctx：请求在开始写库之前取消（含与取得锁同时发生）时不再等锁、不做改动。从写库开始改用
// 不随请求取消、限时 writeTimeout 的 ctx，写库成功后按写入的值（锁内与库一致）替换调度、不再读库，客户端断开不会
// 留下已提交而未同步到调度的状态（例如已暂停、已删除的任务继续触发）。写库返回 MySQL 自己的错误（如主键冲突）时
// 语句没有写入，保持当前调度；其它错误（连接中断、超时，提交与否不确定）另以限时 ctx 重读本次请求涉及的任务、按库
// 对齐调度：修改、删除按编号，创建只认与本次写入的各列一致的行。重读也失败时只记日志，由「同步」对齐。
package job

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"reflect"
	"time"

	"github.com/go-sql-driver/mysql"
	"github.com/jackc/pgx/v5/pgconn"
	mssql "github.com/microsoft/go-mssqldb"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	fwjob "yudao-server-family/go/internal/framework/job"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

const (
	// maxNextTimes get_next_times 的 count 上限。Java 按 count 预分配列表并逐个计算，没有上限；这里超过时按系统异常。
	maxNextTimes = 10_000
	// writeTimeout 写库的时限：长于 MySQL innodb_lock_wait_timeout 的默认 50 秒，正常的锁等待由数据库先报错。
	writeTimeout = 60 * time.Second
	// refreshTimeout 写库出错后重读任务的时限。
	refreshTimeout = 10 * time.Second
	// saveLockName 集群模式下创建、修改任务的数据库命名锁，被占用时每隔 saveLockRetry 重试，以写库的时限为界。
	saveLockName  = "infra_job:save"
	saveLockRetry = 50 * time.Millisecond
)

// Service 定时任务服务。
type Service struct {
	db        *gorm.DB
	scheduler *fwjob.Scheduler
	mu        chan struct{} // 容量 1：任务改动与调度对齐的锁（见包注释），等锁可随请求取消
	// expired 定期同步时已判定不能调度的开启任务（没有下一次触发或表达式不正确），定义不变时不再重复计算与记日志。
	expired map[int64]fwjob.Definition
}

// NewService 构造定时任务服务。
func NewService(gdb *gorm.DB, scheduler *fwjob.Scheduler) *Service {
	return &Service{db: gdb, scheduler: scheduler, mu: make(chan struct{}, 1)}
}

// lock 取得 s.mu；ctx 已结束时返回其错误、不持有锁。取得锁与 ctx 结束同时就绪时 select 随机选择，
// 所以取得之后再检查一次，同样按取消处理。
func (s *Service) lock(ctx context.Context) error {
	select {
	case s.mu <- struct{}{}:
		if err := ctx.Err(); err != nil {
			s.unlock()
			return err
		}
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func (s *Service) unlock() { <-s.mu }

// writeContext 写库用的 ctx：不随请求取消，限时 writeTimeout。请求在此之前已取消时返回其错误、不写库；
// 之后的取消不再影响写库与调度的对齐。
func writeContext(ctx context.Context) (context.Context, context.CancelFunc, error) {
	if err := ctx.Err(); err != nil {
		return nil, nil, err
	}
	writeCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), writeTimeout)
	return writeCtx, cancel, nil
}

// notWritten 写库返回数据库自己的错误（MySQL、PostgreSQL、SQL Server 服务端报的主键或唯一键冲突、锁等待超时等）：这条语句在
// 服务端失败、没有写入（自动提交下即失败；创建、修改的事务随之回滚，见 writePlanned）。事务里重新校验得到的业务错误
// 同样已回滚。连接中断、超时等其它错误不能确定是否已提交。
func notWritten(err error) bool {
	var mysqlErr *mysql.MySQLError
	var pgErr *pgconn.PgError
	var sqlServerErr mssql.Error
	var serviceErr *exception.ServiceError
	return errors.As(err, &mysqlErr) || errors.As(err, &pgErr) || errors.As(err, &sqlServerErr) || errors.As(err, &serviceErr)
}

// refreshLocked 写库出错后对齐调度。writeErr 是 MySQL 自己的错误时没有写入，保持当前调度；其它错误（写入可能已
// 提交）按库重读 where 选中的任务：未删除的按状态替换调度，ids 中已不在库中的停止调度并取消排队中的手动触发。
// 重读失败时保留当前调度、记日志。plan 不为 nil 时（创建、修改、恢复）重读到的行按写库前算好的第一次触发调度，
// 同写库成功的路径（applyPlanned）。调用方持有 s.mu。
func (s *Service) refreshLocked(ctx context.Context, writeErr error, where func(*gorm.DB) *gorm.DB, ids []int64,
	plan *firePlan) {
	if notWritten(writeErr) {
		return
	}
	readCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), refreshTimeout)
	defer cancel()
	var rows []model.Job
	if err := where(query(readCtx, s.db)).Order("id").Find(&rows).Error; err != nil {
		slog.Error("写库出错后重读定时任务失败，调度可能与库不一致，请执行「同步」", "jobIds", ids, "error", err)
		return
	}
	present := make(map[int64]bool, len(rows))
	for i := range rows {
		present[rows[i].ID] = true
		if plan != nil {
			s.applyPlanned(rows[i].ID, &rows[i], *plan)
		} else {
			s.apply(rows[i].ID, &rows[i], true)
		}
	}
	for _, id := range ids {
		if !present[id] {
			s.scheduler.Remove(id)
		}
	}
}

func query(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableJob), model.TableJob)
}

func firstOf(q *gorm.DB) (*model.Job, error) {
	var rows []model.Job
	if err := q.Order("id").Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// Start 启动时加载开启的任务。处理器未登记的开启任务跳过并记警告：Java 启动只恢复 Quartz 存储（qrtz_*）里已有的任务，
// 全新的库什么都不跑，而根 SQL 的 infra_job 有四个开启的其它模块任务（如每 5 秒的 ai2IndexJob）。
func (s *Service) Start(ctx context.Context) error {
	count, err := s.reconcileAll(ctx, false, false)
	if err != nil {
		return err
	}
	s.scheduler.StartRefresh()
	slog.Info("定时任务调度已启动", "count", count)
	return nil
}

// Current 集群认领后的普通读，返回应执行的定义（fwjob.CurrentFunc）。
func (s *Service) Current(ctx context.Context, d fwjob.Definition, planned time.Time) (*fwjob.Definition, error) {
	row, err := s.GetJob(ctx, d.ID)
	if err != nil || row == nil {
		return nil, err
	}
	return dueDefinition(row, d, planned, s.scheduler.Location()), nil
}

// dueDefinition 其它实例可能刚改过任务。手动触发按点击时的定义执行（Java 把参数放进触发器），允许暂停状态；计划触发按库里
// 的定义执行，任务已暂停或新表达式在 planned 不触发时不执行。认领按处理器名区分，换了处理器的由新定义自行认领。
func dueDefinition(row *model.Job, d fwjob.Definition, planned time.Time, loc *time.Location) *fwjob.Definition {
	if row.HandlerName != d.HandlerName {
		return nil
	}
	if planned.IsZero() {
		return &d
	}
	if row.Status != enums.JobStatusNormal {
		return nil
	}
	current := definitionOf(row)
	if current.CronExpression != d.CronExpression {
		cron, err := fwjob.ParseCron(current.CronExpression)
		if err != nil {
			return nil
		}
		next, ok, err := cron.NextAfter(planned.Add(-time.Second), loc)
		if err != nil || !ok || !next.Equal(planned) {
			return nil
		}
	}
	return &current
}

// Refresh 定期同步其他实例的改动，保留未变化任务的下一次触发时间。
func (s *Service) Refresh(ctx context.Context) error {
	_, err := s.reconcileAll(ctx, false, true)
	return err
}

// reconcileAll 按 infra_job 全量对齐调度：开启的重新调度，暂停的与库里已没有的停止调度。
// 读库失败时不改动当前调度、返回错误。
func (s *Service) reconcileAll(ctx context.Context, scheduleUnknown, refresh bool) (int, error) {
	if err := s.lock(ctx); err != nil {
		return 0, err
	}
	defer s.unlock()
	var rows []model.Job
	if err := query(ctx, s.db).Order("id").Find(&rows).Error; err != nil {
		slog.Error("读取定时任务失败，保留当前调度", "error", err)
		return 0, err
	}
	present := make(map[int64]bool, len(rows))
	for _, row := range rows {
		present[row.ID] = true
	}
	// 含只有排队中手动触发的任务：库里已删除（含直接写库）时取消这些排队
	for _, id := range s.scheduler.KnownIDs() {
		if !present[id] {
			slog.Info("定时任务已不在库中，停止调度", "jobId", id)
			s.scheduler.Remove(id)
		}
	}
	count := 0
	expired := map[int64]fwjob.Definition{}
	for i := range rows {
		id := rows[i].ID
		normal := refresh && rows[i].Status == enums.JobStatusNormal
		d := definitionOf(&rows[i])
		if normal {
			if s.scheduler.Matches(d) {
				count++
				continue
			}
			if !s.scheduler.HasHandler(d.HandlerName) {
				s.scheduler.Unschedule(id)
				continue
			}
			if reflect.DeepEqual(s.expired[id], d) {
				expired[id] = d
				continue
			}
		}
		scheduled := false
		if scheduleUnknown {
			scheduled = s.applyNew(&rows[i])
		} else {
			scheduled = s.apply(id, &rows[i], false)
		}
		if scheduled {
			count++
		} else if normal {
			expired[id] = d
		}
	}
	s.expired = expired
	return count, nil
}

// apply 按任务的当前状态替换调度：开启的调度，暂停的停止调度（排队中的手动触发保留）。调用方持有 s.mu。
func (s *Service) apply(id int64, row *model.Job, scheduleUnknown bool) bool {
	if row == nil || row.Status != enums.JobStatusNormal {
		s.scheduler.Unschedule(id)
		return false
	}
	if !s.scheduler.HasHandler(row.HandlerName) {
		if !scheduleUnknown {
			slog.Warn("定时任务的处理器未登记，启动时跳过；「同步」后按 Java 调度", "jobId", id, "handler", row.HandlerName)
			s.scheduler.Unschedule(id)
			return false
		}
		slog.Warn("定时任务的处理器未登记，到点将写失败日志", "jobId", id, "handler", row.HandlerName)
	}
	return s.scheduler.Schedule(definitionOf(row))
}

// applyNew 「同步」对每个任务先删后加（Java deleteJob、addJob），第一次触发同创建。算不出时同 apply。
func (s *Service) applyNew(row *model.Job) bool {
	if cron, err := fwjob.ParseCron(row.CronExpression); err == nil {
		if plan, err := s.validateWillFire(cron); err == nil {
			return s.applyPlanned(row.ID, row, plan)
		}
	}
	return s.apply(row.ID, row, true)
}

// applyPlanned 按算好的第一次触发调度（见 writePlanned、resumePlan），已过时立即触发。行不是开启状态或表达式与
// 计算时不同时同 apply。调用方持有 s.mu。
func (s *Service) applyPlanned(id int64, row *model.Job, plan firePlan) bool {
	if row == nil || row.Status != enums.JobStatusNormal || row.CronExpression != plan.cron.String() {
		return s.apply(id, row, true)
	}
	if !s.scheduler.HasHandler(row.HandlerName) {
		slog.Warn("定时任务的处理器未登记，到点将写失败日志", "jobId", id, "handler", row.HandlerName)
	}
	return s.scheduler.ScheduleFirst(definitionOf(row), plan.first)
}

func definitionOf(row *model.Job) fwjob.Definition {
	return fwjob.Definition{ID: row.ID, HandlerName: row.HandlerName, HandlerParam: row.HandlerParam,
		CronExpression: row.CronExpression, RetryCount: row.RetryCount, RetryInterval: row.RetryInterval}
}

// CreateJob JobServiceImpl#createJob：校验 CRON、处理器名唯一、处理器已登记；Java 加入 Quartz 时
// 表达式不再触发（如过去的年份）或计算出错会抛异常并回滚，这里先算下一次触发，失败时按系统异常、不写库。
// 请求里的 id 照写（BeanUtils 同名映射）；Java 先以 INIT 插入、加入调度后改为 NORMAL，结果与直接写 NORMAL 相同。
// 负数编号：Java 插入后回填生成键越界（db.CheckGeneratedKey），createJob 有事务、随之回滚，不留行；这里在写库前
// 返回同样的系统异常、不写库（与没有事务、行保留的部门等创建不同，go/AGENTS.md 第 13 节）。
// 写库前先算一次（不再触发时不写库），写库后在同一事务里按此刻重算（writePlanned）：写库期间一次性表达式的唯一
// 触发已过时同 Java 回滚、按系统异常；提交后按重算的第一次触发调度，提交前恰好已过的立即触发一次。
func (s *Service) CreateJob(ctx context.Context, operator *int64, req *JobSaveReqVO) (int64, error) {
	cron, err := validateCronExpression(*req.CronExpression)
	if err != nil {
		return 0, err
	}
	if err := s.lock(ctx); err != nil {
		return 0, err
	}
	defer s.unlock()
	if err := validateHandlerUnique(ctx, s.db, *req.HandlerName, 0); err != nil {
		return 0, err
	}
	if err := s.validateJobHandlerExists(*req.HandlerName); err != nil {
		return 0, err
	}
	// Java 先插入（负数编号在这里失败）、再加入 Quartz（不再触发在这里失败）；PostgreSQL 的主键取序列值，请求编号不生效
	if !db.IsPostgres(s.db) {
		if err := db.CheckGeneratedKey(explicitID(req.ID)); err != nil {
			return 0, err
		}
	}
	plan, err := s.validateWillFire(cron)
	if err != nil {
		return 0, err
	}
	row := &model.Job{
		ID: explicitID(req.ID), Name: *req.Name, Status: enums.JobStatusNormal, HandlerName: *req.HandlerName,
		HandlerParam: req.HandlerParam, CronExpression: *req.CronExpression, RetryCount: int(*req.RetryCount),
		RetryInterval: int(*req.RetryInterval), MonitorTimeout: monitorTimeoutOf(req.MonitorTimeout),
	}
	writeCtx, cancel, err := writeContext(ctx)
	if err != nil {
		return 0, err
	}
	defer cancel()
	plan, planErr, err := s.writePlanned(writeCtx, plan, func(tx *gorm.DB) error {
		if s.scheduler.Clustered() {
			if err := validateHandlerUnique(writeCtx, tx, row.HandlerName, 0); err != nil {
				return err
			}
		}
		return db.InsertRow(tx, model.TableJob, row, operator)
	})
	if planErr != nil {
		return 0, planErr
	}
	if err != nil {
		s.refreshLocked(ctx, err, func(q *gorm.DB) *gorm.DB { return insertedRow(q, row) }, nil, &plan)
		return 0, err
	}
	s.applyPlanned(row.ID, row, plan)
	return row.ID, nil
}

// insertedRow 创建写库出错、提交与否不确定时，库里能归属本次写入的行：自增编号未知，按写入的各列（InsertRow 已
// 填好审计字段；值为 nil、取列默认值的不比较）与创建时间（datetime 按秒取整，前后 1 秒）匹配，显式编号时再比较编号。
// 锁内查重时没有同名处理器的未删除任务，同一进程不会另有匹配的行。
func insertedRow(q *gorm.DB, row *model.Job) *gorm.DB {
	q = q.Where("handler_name = ? AND name = ? AND status = ? AND cron_expression = ?",
		row.HandlerName, row.Name, row.Status, row.CronExpression).
		Where("retry_count = ? AND retry_interval = ? AND monitor_timeout = ?",
			row.RetryCount, row.RetryInterval, row.MonitorTimeout).
		Where("create_time BETWEEN ? AND ?", row.CreateTime.Add(-time.Second), row.CreateTime.Add(time.Second))
	if row.HandlerParam != nil {
		q = q.Where("handler_param = ?", *row.HandlerParam)
	}
	if row.Creator != nil {
		q = q.Where("creator = ?", *row.Creator)
	}
	if row.ID != 0 {
		q = q.Where("id = ?", row.ID)
	}
	return q
}

// UpdateJob JobServiceImpl#updateJob：只有开启状态可以修改；handlerParam 为 null 时不改（updateById 跳过 null），
// monitorTimeout 为 null 时写 0。处理器名改成其它未删除任务在用的名字时报 1_001_001_001（Java 不校验，
// Quartz 仍按旧名执行；这里按任务编号调度、执行新处理器，与 Rust 相同）。
func (s *Service) UpdateJob(ctx context.Context, operator *int64, req *JobSaveReqVO) error {
	cron, err := validateCronExpression(*req.CronExpression)
	if err != nil {
		return err
	}
	if err := s.lock(ctx); err != nil {
		return err
	}
	defer s.unlock()
	job, err := s.validateJobExists(ctx, req.ID)
	if err != nil {
		return err
	}
	if job.Status != enums.JobStatusNormal {
		return exception.New(enums.JobUpdateOnlyNormalStatus)
	}
	if err := s.validateJobHandlerExists(*req.HandlerName); err != nil {
		return err
	}
	if *req.HandlerName != job.HandlerName {
		if err := validateHandlerUnique(ctx, s.db, *req.HandlerName, job.ID); err != nil {
			return err
		}
	}
	plan, err := s.validateWillFire(cron)
	if err != nil {
		return err
	}
	values := map[string]any{
		"name": *req.Name, "handler_name": *req.HandlerName, "cron_expression": *req.CronExpression,
		"retry_count": *req.RetryCount, "retry_interval": *req.RetryInterval,
		"monitor_timeout": monitorTimeoutOf(req.MonitorTimeout),
	}
	db.SetIfNotNil(values, "handler_param", req.HandlerParam)
	writeCtx, cancel, err := writeContext(ctx)
	if err != nil {
		return err
	}
	defer cancel()
	plan, planErr, err := s.writePlanned(writeCtx, plan, func(tx *gorm.DB) error {
		if s.scheduler.Clustered() {
			// 另一实例可能已给本任务改名，原来的名字也可能已被新任务占用，按锁内读到的当前名字判断
			current, err := firstOf(query(writeCtx, tx).Where("id = ?", job.ID))
			if err != nil {
				return err
			}
			if current == nil {
				return exception.New(enums.JobNotExists)
			}
			if current.HandlerName != *req.HandlerName {
				if err := validateHandlerUnique(writeCtx, tx, *req.HandlerName, job.ID); err != nil {
					return err
				}
			}
		}
		_, err := db.Updates(query(writeCtx, tx).Where("id = ?", job.ID), values, operator)
		return err
	})
	if planErr != nil {
		return planErr
	}
	if err != nil {
		s.refreshLocked(ctx, err, byIDs(job.ID), []int64{job.ID}, &plan)
		return err
	}
	updated := *job
	updated.Name, updated.HandlerName, updated.CronExpression = *req.Name, *req.HandlerName, *req.CronExpression
	updated.RetryCount, updated.RetryInterval = int(*req.RetryCount), int(*req.RetryInterval)
	updated.MonitorTimeout = monitorTimeoutOf(req.MonitorTimeout)
	if req.HandlerParam != nil {
		updated.HandlerParam = req.HandlerParam
	}
	s.applyPlanned(job.ID, &updated, plan)
	return nil
}

// resumePlan 恢复时的第一次触发。Quartz 暂停时保留下次触发时间，resumeTrigger 之后补上已过的；这里取暂停时刻之后的
// 第一个时刻。暂停的任务不能修改，更新时间就是暂停时刻。算不出时返回 nil。
func (s *Service) resumePlan(row *model.Job) *firePlan {
	cron, err := fwjob.ParseCron(row.CronExpression)
	if err != nil {
		return nil
	}
	first, ok, err := cron.NextAfter(row.UpdateTime, s.scheduler.Location())
	if err != nil || !ok {
		return nil
	}
	return &firePlan{cron: cron, first: first}
}

// UpdateJobStatus JobServiceImpl#updateJobStatus：只能改为开启或暂停，且与当前状态不同。
func (s *Service) UpdateJobStatus(ctx context.Context, operator *int64, id int64, status int32) error {
	if status != enums.JobStatusNormal && status != enums.JobStatusStop {
		return exception.New(enums.JobChangeStatusInvalid)
	}
	if err := s.lock(ctx); err != nil {
		return err
	}
	defer s.unlock()
	job, err := s.validateJobExists(ctx, &id)
	if err != nil {
		return err
	}
	if job.Status == int(status) {
		return exception.New(enums.JobChangeStatusEquals)
	}
	var plan *firePlan
	if status == enums.JobStatusNormal {
		plan = s.resumePlan(job)
	}
	writeCtx, cancel, err := writeContext(ctx)
	if err != nil {
		return err
	}
	defer cancel()
	if _, err := db.Updates(query(writeCtx, s.db).Where("id = ?", id), map[string]any{"status": status},
		operator); err != nil {
		s.refreshLocked(ctx, err, byIDs(id), []int64{id}, plan)
		return err
	}
	job.Status = int(status)
	if plan != nil {
		s.applyPlanned(id, job, *plan)
	} else {
		s.apply(id, job, true)
	}
	return nil
}

// TriggerJob JobServiceImpl#triggerJob：校验存在后在后台执行一次，不等待结果、不重试，暂停的任务同样执行。
// 确认存在与排队在 s.mu 内，与删除互斥：删除之后不会再排队。
func (s *Service) TriggerJob(ctx context.Context, id int64) error {
	if err := s.lock(ctx); err != nil {
		return err
	}
	defer s.unlock()
	job, err := s.validateJobExists(ctx, &id)
	if err != nil {
		return err
	}
	s.scheduler.Trigger(definitionOf(job))
	return nil
}

// SyncJob JobServiceImpl#syncJob：按库重建调度。开启的任务（含处理器未登记的，到点写失败日志）重新调度，
// 暂停的与库里已删除的停止调度。
func (s *Service) SyncJob(ctx context.Context) error {
	count, err := s.reconcileAll(ctx, true, false)
	if err != nil {
		return err
	}
	slog.Info("[syncJob][同步完成]", "count", count)
	return nil
}

// DeleteJob JobServiceImpl#deleteJob：逻辑删除（写 updater）后停止调度，并取消排队中、尚未开始的手动执行。
func (s *Service) DeleteJob(ctx context.Context, operator *int64, id int64) error {
	if err := s.lock(ctx); err != nil {
		return err
	}
	defer s.unlock()
	if _, err := s.validateJobExists(ctx, &id); err != nil {
		return err
	}
	return s.deleteJobsLocked(ctx, operator, []int64{id})
}

// DeleteJobList JobServiceImpl#deleteJobList：不校验存在，删除后同单个删除。
func (s *Service) DeleteJobList(ctx context.Context, operator *int64, ids []int64) error {
	if err := s.lock(ctx); err != nil {
		return err
	}
	defer s.unlock()
	return s.deleteJobsLocked(ctx, operator, ids)
}

func (s *Service) deleteJobsLocked(ctx context.Context, operator *int64, ids []int64) error {
	writeCtx, cancel, err := writeContext(ctx)
	if err != nil {
		return err
	}
	defer cancel()
	gdb := s.db.WithContext(writeCtx)
	if _, err := db.MarkDeletedBy(gdb.Table(model.TableJob).Where("id IN ?", ids), model.TableJob, operator); err != nil {
		s.refreshLocked(ctx, err, byIDs(ids...), ids, nil)
		return err
	}
	for _, id := range ids {
		s.scheduler.Remove(id)
	}
	return nil
}

func byIDs(ids ...int64) func(*gorm.DB) *gorm.DB {
	return func(q *gorm.DB) *gorm.DB { return q.Where("id IN ?", ids) }
}

// GetJob JobServiceImpl#getJob。
func (s *Service) GetJob(ctx context.Context, id int64) (*model.Job, error) {
	return firstOf(query(ctx, s.db).Where("id = ?", id))
}

// GetJobPage JobMapper#selectPage：名称、处理器名模糊匹配，状态精确匹配，按编号倒序。
func (s *Service) GetJobPage(ctx context.Context, req *JobPageReqVO) (web.PageResult[JobRespVO], error) {
	var rows []model.Job
	total, err := web.Paginate(func() *gorm.DB {
		q := db.LikeIfPresent(query(ctx, s.db), "name", req.Name)
		q = db.EqIfPresent(q, "status", req.Status)
		return db.LikeIfPresent(q, "handler_name", req.HandlerName)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[JobRespVO]{}, err
	}
	return web.MapPage(total, rows, RespOf), nil
}

// GetJobNextTimes JobController#getJobNextTimes：任务不存在返回空列表；表达式不能解析时按系统异常
// （CronUtils 抛 IllegalArgumentException），count 为负数同样（ArrayList 的容量不合法）。
func (s *Service) GetJobNextTimes(ctx context.Context, id int64, count int32) ([]time.Time, error) {
	job, err := s.GetJob(ctx, id)
	if err != nil || job == nil {
		return []time.Time{}, err
	}
	cron, err := fwjob.ParseCron(job.CronExpression)
	if err != nil {
		return nil, fmt.Errorf("CRON 表达式 %q 不正确：%w", job.CronExpression, err)
	}
	if count < 0 {
		return nil, fmt.Errorf("Illegal Capacity: %d", count)
	}
	if count > maxNextTimes {
		return nil, fmt.Errorf("count %d 超过上限 %d", count, maxNextTimes)
	}
	return cron.NextTimes(time.Now(), int(count), s.scheduler.Location())
}

func (s *Service) validateJobExists(ctx context.Context, id *int64) (*model.Job, error) {
	if id == nil {
		return nil, exception.New(enums.JobNotExists) // selectById(null) 返回 null
	}
	job, err := s.GetJob(ctx, *id)
	if err != nil {
		return nil, err
	}
	if job == nil {
		return nil, exception.New(enums.JobNotExists)
	}
	return job, nil
}

// validateHandlerUnique 处理器名不能与 id 之外的未删除任务相同，创建时 id 传 0。库里已有多行时按系统异常（selectOne）。
func validateHandlerUnique(ctx context.Context, gdb *gorm.DB, handlerName string, id int64) error {
	found, err := db.SelectOne[model.Job](query(ctx, gdb).Where("handler_name = ? AND id <> ?", handlerName, id))
	if err != nil {
		return err
	}
	if found != nil {
		return exception.New(enums.JobHandlerExists)
	}
	return nil
}

// validateJobHandlerExists Java 按 Bean 名查找 JobHandler；这里只在登记的处理器里找，Java 的「Bean 类型不正确」
// （1_001_001_007）不会出现。
func (s *Service) validateJobHandlerExists(handlerName string) error {
	if !s.scheduler.HasHandler(handlerName) {
		return exception.New(enums.JobHandlerBeanNotExists)
	}
	return nil
}

// firePlan 写库前算出的第一次触发，写库成功后按它调度（applyPlanned）。
type firePlan struct {
	cron  *fwjob.Cron
	first time.Time
}

// validateWillFire Quartz scheduleJob/rescheduleJob 先计算第一次触发：没有时抛 SchedulerException
// （「will never fire」），计算出错时抛运行时异常，都按系统异常。Java 在事务里插入或更新之后、提交之前计算并存进
// 触发器，提交后到点（已过时按 Cron 触发器默认的 misfire 策略立即触发一次）；这里写库前先算一次作校验，写库后在
// 同一事务里重算（writePlanned），计算时刻与 Java 相同：写库期间到点的最后一次触发同样回滚。
func (s *Service) validateWillFire(cron *fwjob.Cron) (firePlan, error) {
	first, ok, err := cron.FirstFire(time.Now(), s.scheduler.Location())
	if err != nil {
		return firePlan{}, err
	}
	if !ok {
		return firePlan{}, fmt.Errorf("Based on configured schedule, the given trigger will never fire: %q", cron.String())
	}
	return firePlan{cron: cron, first: first}, nil
}

// writePlanned 创建、修改的写库：同 Java 在事务里 INSERT / UPDATE 之后、提交之前由 Quartz 计算第一次触发，写库
// 返回后按此刻重算（写库被锁挡住期间一次性表达式的唯一触发已过时，这里不再触发）。不再触发或计算出错时回滚，
// planErr 为该错误（系统异常），库里没有写入、不调度；否则返回重算的 plan，写库或提交出错时 err 为该错误、plan
// 仍为写库前算好的（重算之前出错时）或重算的。提交之后到点前已过的，按 plan 立即触发一次（applyPlanned）。
func (s *Service) writePlanned(writeCtx context.Context, plan firePlan, write func(tx *gorm.DB) error) (
	firePlan, error, error) {
	var planErr error
	err := s.saveTransaction(writeCtx, func(tx *gorm.DB) error {
		if err := write(tx); err != nil {
			return err
		}
		next, err := s.validateWillFire(plan.cron)
		if err != nil {
			planErr = err
			return err
		}
		plan = next
		return nil
	})
	if planErr != nil {
		return plan, planErr, nil
	}
	return plan, nil, err
}

// saveTransaction 创建、修改的事务。集群模式下持有命名锁（读已提交），被其它实例占用时重试到 ctx 结束，等待期间不占连接。
func (s *Service) saveTransaction(ctx context.Context, fn func(tx *gorm.DB) error) error {
	if !s.scheduler.Clustered() {
		return s.db.WithContext(ctx).Transaction(fn)
	}
	for {
		err := db.WithNamedLock(ctx, s.db, saveLockName, func(tx *gorm.DB) error {
			if err := db.LockOceanBaseRow(tx, saveLockName, model.TableJob, "name", "status", "handler_name", "cron_expression"); err != nil {
				return err
			}
			return fn(tx)
		})
		if !errors.Is(err, db.ErrLockBusy) {
			return err
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(saveLockRetry):
		}
	}
}

func validateCronExpression(expression string) (*fwjob.Cron, error) {
	cron, err := fwjob.ParseCron(expression)
	if err != nil {
		return nil, exception.New(enums.JobCronExpressionValid)
	}
	return cron, nil
}

func monitorTimeoutOf(value *int32) int {
	if value == nil {
		return 0
	}
	return int(*value)
}

// explicitID 请求里的 id：null 时为 0，由数据库自增。
func explicitID(id *int64) int64 {
	if id == nil {
		return 0
	}
	return *id
}
