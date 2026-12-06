package job

import (
	"context"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// LogService 定时任务执行日志，对应 Java JobLogServiceImpl（同时是调度器的 JobLogFrameworkService）。
type LogService struct {
	db *gorm.DB
}

// NewLogService 构造执行日志服务。
func NewLogService(gdb *gorm.DB) *LogService {
	return &LogService{db: gdb}
}

func logQuery(ctx context.Context, gdb *gorm.DB) *gorm.DB {
	return db.NotDeleted(gdb.WithContext(ctx).Table(model.TableJobLog), model.TableJobLog)
}

// CreateJobLog JobLogServiceImpl#createJobLog：写一条 RUNNING 日志。调度线程没有登录用户，creator、updater
// 取列默认值；result 不写（列默认空串）。
func (s *LogService) CreateJobLog(ctx context.Context, jobID int64, beginTime time.Time, handlerName string,
	handlerParam *string, executeIndex int) (int64, error) {
	row := &model.JobLog{JobID: jobID, HandlerName: handlerName, HandlerParam: handlerParam, ExecuteIndex: executeIndex,
		BeginTime: beginTime, Status: enums.JobLogStatusRunning}
	if err := db.InsertRow(s.db.WithContext(ctx), model.TableJobLog, row, nil); err != nil {
		return 0, err
	}
	return row.ID, nil
}

// UpdateJobLogResult JobLogServiceImpl#updateJobLogResultAsync：写结束时间、时长、状态与结果；result 为 nil 时不写
// （updateById 跳过 null）。结果超出列宽时按 MySQL strict 写库失败，日志停在 RUNNING（与 Java 一样只记错误）。
func (s *LogService) UpdateJobLogResult(ctx context.Context, logID int64, endTime time.Time, duration int, success bool,
	result *string) error {
	status := enums.JobLogStatusFailure
	if success {
		status = enums.JobLogStatusSuccess
	}
	values := map[string]any{"end_time": endTime, "duration": duration, "status": status}
	db.SetIfNotNil(values, "result", result)
	_, err := db.Updates(logQuery(ctx, s.db).Where("id = ?", logID), values, nil)
	return err
}

// CleanJobLog JobLogServiceImpl#cleanJobLog：物理删除创建时间早于 exceedDay 天前的日志，每批 deleteLimit 行。
func (s *LogService) CleanJobLog(ctx context.Context, exceedDay, deleteLimit int) (int, error) {
	return db.CleanBefore(ctx, s.db, model.TableJobLog, "create_time", web.TimeZone(), exceedDay, deleteLimit)
}

// GetJobLog JobLogServiceImpl#getJobLog。
func (s *LogService) GetJobLog(ctx context.Context, id int64) (*model.JobLog, error) {
	var rows []model.JobLog
	if err := logQuery(ctx, s.db).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil || len(rows) == 0 {
		return nil, err
	}
	return &rows[0], nil
}

// GetJobLogPage JobLogMapper#selectPage：任务编号、状态精确匹配，处理器名模糊匹配，开始时间不早于 beginTime、
// 结束时间不晚于 endTime，按编号倒序。
func (s *LogService) GetJobLogPage(ctx context.Context, req *JobLogPageReqVO) (web.PageResult[JobLogRespVO], error) {
	var rows []model.JobLog
	total, err := web.Paginate(func() *gorm.DB {
		q := db.EqIfPresent(logQuery(ctx, s.db), "job_id", req.JobID)
		q = db.LikeIfPresent(q, "handler_name", req.HandlerName)
		q = db.CompareIfPresent(q, "begin_time", ">=", req.BeginTime)
		q = db.CompareIfPresent(q, "end_time", "<=", req.EndTime)
		return db.EqIfPresent(q, "status", req.Status)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[JobLogRespVO]{}, err
	}
	return web.MapPage(total, rows, LogRespOf), nil
}
