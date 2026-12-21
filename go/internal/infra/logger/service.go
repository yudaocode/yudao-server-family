// Package logger API 访问日志与 API 错误日志，对应 Java ApiAccessLogServiceImpl、ApiErrorLogServiceImpl 与两个管理端控制器。
//
// 两张表的实体继承 BaseDO、没有 @TenantIgnore：读写都按租户。写入时的租户由 web 包按 Java 的租户上下文算好
// （请求有租户编号时为该租户，与路由是否忽略租户无关；没有租户时为 0）。
package logger

import (
	"context"
	"time"

	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/apilog"
	"yudao-server-family/go/internal/framework/common/exception"
	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// Service API 日志服务，同时实现 apilog.Writer。
type Service struct {
	db *gorm.DB
}

// NewService 构造 API 日志服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

// CleanAccessLog ApiAccessLogServiceImpl#cleanAccessLog：物理删除创建时间早于 exceedDay 天前的访问日志（全部租户），
// 每批 deleteLimit 行。
func (s *Service) CleanAccessLog(ctx context.Context, exceedDay, deleteLimit int) (int, error) {
	return db.CleanBefore(ctx, s.db, model.TableAPIAccessLog, "create_time", web.TimeZone(), exceedDay, deleteLimit)
}

// CleanErrorLog ApiErrorLogServiceImpl#cleanErrorLog：物理删除创建时间早于 exceedDay 天前的错误日志（全部租户），
// 每批 deleteLimit 行。
func (s *Service) CleanErrorLog(ctx context.Context, exceedDay, deleteLimit int) (int, error) {
	return db.CleanBefore(ctx, s.db, model.TableAPIErrorLog, "create_time", web.TimeZone(), exceedDay, deleteLimit)
}

var _ apilog.Writer = (*Service)(nil)

// CreateAccessLog ApiAccessLogServiceImpl#createApiAccessLog：request_params 截到 8000、result_msg 截到 512 已在入队前
// 完成（apilog.Dispatcher），其它列不截断（超出列宽时写库失败、这条丢失，与 Java 一致）。creator、updater 写 NULL
// （Java 在 Spring Security 外层提交，登录用户已清空）。
func (s *Service) CreateAccessLog(ctx context.Context, log apilog.AccessLog) error {
	resultMsg := log.ResultMsg
	row := model.APIAccessLog{
		TraceID: log.TraceID, UserID: log.UserID, UserType: log.UserType, ApplicationName: log.ApplicationName,
		RequestMethod: log.RequestMethod, RequestURL: log.RequestURL, UserIP: log.UserIP, UserAgent: log.UserAgent,
		OperateModule: log.OperateModule, OperateName: log.OperateName, OperateType: log.OperateType,
		BeginTime: log.BeginTime, EndTime: log.EndTime, Duration: log.Duration,
		ResultCode: log.ResultCode, ResultMsg: &resultMsg, RequestParams: log.RequestParams, TenantID: log.TenantID,
	}
	return db.InsertRowFilled(s.db.WithContext(ctx), model.TableAPIAccessLog, &row, nil)
}

// CreateErrorLog ApiErrorLogServiceImpl#createApiErrorLog：处理状态为未处理（request_params 已在入队前截到 8000）。
func (s *Service) CreateErrorLog(ctx context.Context, log apilog.ErrorLog) error {
	row := model.APIErrorLog{
		TraceID: log.TraceID, UserID: log.UserID, UserType: log.UserType, ApplicationName: log.ApplicationName,
		RequestMethod: log.RequestMethod, RequestURL: log.RequestURL,
		RequestParams: log.RequestParams,
		UserIP:        log.UserIP, UserAgent: log.UserAgent, ExceptionTime: log.ExceptionTime,
		ExceptionName: log.ExceptionName, ExceptionMessage: log.ExceptionMessage,
		ExceptionRootCauseMessage: log.ExceptionRootCauseMessage, ExceptionStackTrace: log.ExceptionStackTrace,
		ExceptionClassName: log.ExceptionClassName, ExceptionFileName: log.ExceptionFileName,
		ExceptionMethodName: log.ExceptionMethodName, ExceptionLineNumber: log.ExceptionLineNumber,
		ProcessStatus: enums.APIErrorLogProcessInit, TenantID: log.TenantID,
	}
	return db.InsertRow(s.db.WithContext(ctx), model.TableAPIErrorLog, &row, log.Operator)
}

func query(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, table string) *gorm.DB {
	return db.NotDeleted(scope.Table(gdb.WithContext(ctx), table), table)
}

// AccessLogPageReq ApiAccessLogPageReqVO。
type AccessLogPageReq struct {
	Page            web.PageParam
	UserID          *int64
	UserType        *int32
	ApplicationName *string
	RequestURL      *string
	BeginTime       web.TimeRange
	Duration        *int32
	ResultCode      *int32
}

// GetAccessLogPage ApiAccessLogMapper#selectPage：按编号倒序。
func (s *Service) GetAccessLogPage(ctx context.Context, scope tenant.Scope, req *AccessLogPageReq) (web.PageResult[AccessLogRespVO], error) {
	var rows []model.APIAccessLog
	total, err := web.Paginate(func() *gorm.DB {
		q := query(ctx, s.db, scope, model.TableAPIAccessLog)
		q = db.EqIfPresent(q, "user_id", req.UserID)
		q = db.EqIfPresent(q, "user_type", req.UserType)
		q = db.EqIfPresent(q, "application_name", req.ApplicationName)
		q = db.LikeIfPresent(q, "request_url", req.RequestURL)
		q = db.BetweenIfPresent(q, "begin_time", req.BeginTime[0], req.BeginTime[1])
		if req.Duration != nil {
			q = q.Where("duration >= ?", *req.Duration)
		}
		return db.EqIfPresent(q, "result_code", req.ResultCode)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[AccessLogRespVO]{}, err
	}
	return web.MapPage(total, rows, accessRespOf), nil
}

// GetAccessLog ApiAccessLogServiceImpl#getApiAccessLog：不存在时为 nil。
func (s *Service) GetAccessLog(ctx context.Context, scope tenant.Scope, id int64) (*AccessLogRespVO, error) {
	var rows []model.APIAccessLog
	if err := query(ctx, s.db, scope, model.TableAPIAccessLog).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	resp := accessRespOf(rows[0])
	return &resp, nil
}

// ErrorLogPageReq ApiErrorLogPageReqVO。
type ErrorLogPageReq struct {
	Page            web.PageParam
	UserID          *int64
	UserType        *int32
	ApplicationName *string
	RequestURL      *string
	ExceptionTime   web.TimeRange
	ProcessStatus   *int32
}

// GetErrorLogPage ApiErrorLogMapper#selectPage：按编号倒序。
func (s *Service) GetErrorLogPage(ctx context.Context, scope tenant.Scope, req *ErrorLogPageReq) (web.PageResult[ErrorLogRespVO], error) {
	var rows []model.APIErrorLog
	total, err := web.Paginate(func() *gorm.DB {
		q := query(ctx, s.db, scope, model.TableAPIErrorLog)
		q = db.EqIfPresent(q, "user_id", req.UserID)
		q = db.EqIfPresent(q, "user_type", req.UserType)
		q = db.EqIfPresent(q, "application_name", req.ApplicationName)
		q = db.LikeIfPresent(q, "request_url", req.RequestURL)
		q = db.BetweenIfPresent(q, "exception_time", req.ExceptionTime[0], req.ExceptionTime[1])
		return db.EqIfPresent(q, "process_status", req.ProcessStatus)
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[ErrorLogRespVO]{}, err
	}
	return web.MapPage(total, rows, errorRespOf), nil
}

// GetErrorLog ApiErrorLogServiceImpl#getApiErrorLog：不存在时为 nil。
func (s *Service) GetErrorLog(ctx context.Context, scope tenant.Scope, id int64) (*ErrorLogRespVO, error) {
	row, err := s.findErrorLog(ctx, s.db, scope, id)
	if err != nil || row == nil {
		return nil, err
	}
	resp := errorRespOf(*row)
	return &resp, nil
}

func (s *Service) findErrorLog(ctx context.Context, gdb *gorm.DB, scope tenant.Scope, id int64) (*model.APIErrorLog, error) {
	var rows []model.APIErrorLog
	if err := query(ctx, gdb, scope, model.TableAPIErrorLog).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

// UpdateErrorLogProcess ApiErrorLogServiceImpl#updateApiErrorLogProcess：只有未处理的日志能标记；处理状态的取值不校验。
// 与 Java 一样先查再按编号更新，不加锁。
func (s *Service) UpdateErrorLogProcess(ctx context.Context, scope tenant.Scope, id int64, status int32, operator *int64) error {
	row, err := s.findErrorLog(ctx, s.db, scope, id)
	if err != nil {
		return err
	}
	if row == nil {
		return exception.New(enums.APIErrorLogNotFound)
	}
	if row.ProcessStatus != enums.APIErrorLogProcessInit {
		return exception.New(enums.APIErrorLogProcessed)
	}
	values := map[string]any{"process_status": status, "process_time": time.Now()}
	if operator != nil {
		values["process_user_id"] = *operator
	}
	_, err = db.Updates(query(ctx, s.db, scope, model.TableAPIErrorLog).Where("id = ?", id), values, operator)
	return err
}
