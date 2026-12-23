// Package operatelog 操作日志：写入（framework/operatelog.Writer）、分页与详情，对应 Java OperateLogServiceImpl、
// OperateLogController。
//
// 与 Java 的差异：Java 由 mzt-biz-log 在方法返回后异步写入，这里由最外层 service 在事务提交成功后同步写入
// （失败只记日志）；分页的 userName 按 easy-trans 的做法按租户查用户昵称、不套数据权限。
package operatelog

import (
	"context"
	"net/http"
	"unicode/utf8"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/excel"
	frameworklog "yudao-server-family/go/internal/framework/operatelog"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// Service 操作日志服务。
type Service struct {
	db *gorm.DB
}

// NewService 构造操作日志服务。
func NewService(gdb *gorm.DB) *Service {
	return &Service{db: gdb}
}

func query(ctx context.Context, gdb *gorm.DB, scope tenant.Scope) *gorm.DB {
	return db.NotDeleted(scope.Table(gdb.WithContext(ctx), model.TableOperateLog), model.TableOperateLog)
}

// CreateOperateLogs 写入操作日志（OperateLogServiceImpl#createOperateLog）。trace_id 为空串（未接入链路追踪）；
// 审计字段 creator、updater 取操作人（Java 的异步线程沿用请求的登录用户；实跑：output/opus56-go/oplog-probe）。
func (s *Service) CreateOperateLogs(ctx context.Context, tenantID int64, request frameworklog.Request, records []frameworklog.Record) error {
	for _, record := range records {
		row := model.OperateLog{
			UserID: request.UserID, UserType: request.UserType, Type: record.Type, SubType: record.SubType,
			BizID: record.BizID, Action: truncate(record.Action, 2000), Extra: truncate(record.Extra, 2000),
			RequestMethod: &request.Method, RequestURL: ptr(truncate(request.URL, 255)),
			UserIP: ptr(truncate(request.UserIP, 50)), UserAgent: ptr(truncate(request.UserAgent, 512)),
			TenantID: tenantID,
		}
		if err := db.InsertRow(s.db.WithContext(ctx), model.TableOperateLog, &row, request.Operator()); err != nil {
			return err
		}
	}
	return nil
}

func ptr(value string) *string {
	return &value
}

func truncate(value string, limit int) string {
	if utf8.RuneCountInString(value) <= limit {
		return value
	}
	return string([]rune(value)[:limit])
}

// OperateLogRespVO 管理后台 - 操作日志 Response VO。
type OperateLogRespVO struct {
	ID            web.Long `json:"id"`
	TraceID       string   `json:"traceId"`
	UserID        web.Long `json:"userId"`
	UserName      *string  `json:"userName"`
	UserType      int      `json:"userType"`
	Type          string   `json:"type"`
	SubType       string   `json:"subType"`
	BizID         web.Long `json:"bizId"`
	Action        string   `json:"action"`
	Extra         string   `json:"extra"`
	RequestMethod *string  `json:"requestMethod"`
	RequestURL    *string  `json:"requestUrl"`
	UserIP        *string  `json:"userIp"`
	UserAgent     *string  `json:"userAgent"`
	CreateTime    web.Time `json:"createTime"`
}

func respOf(row model.OperateLog) OperateLogRespVO {
	return OperateLogRespVO{
		ID: web.Long(row.ID), TraceID: row.TraceID, UserID: web.Long(row.UserID), UserType: row.UserType,
		Type: row.Type, SubType: row.SubType, BizID: web.Long(row.BizID), Action: row.Action, Extra: row.Extra,
		RequestMethod: row.RequestMethod, RequestURL: row.RequestURL, UserIP: row.UserIP, UserAgent: row.UserAgent,
		CreateTime: web.Time(row.CreateTime),
	}
}

// pageReq OperateLogPageReqVO。
type pageReq struct {
	page       web.PageParam
	userID     *int64
	bizID      *int64
	logType    *string
	subType    *string
	action     *string
	createTime web.TimeRange
}

func bindPageReq(c *gin.Context) (*pageReq, error) {
	b := web.BindQuery(c)
	req := &pageReq{
		page: b.Page(true), userID: b.Long("userId"), bizID: b.Long("bizId"), logType: b.String("type"),
		subType: b.String("subType"), action: b.String("action"), createTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	if err := b.Err(); err != nil {
		return nil, err
	}
	return req, nil
}

// GetOperateLogPage OperateLogMapper#selectPage(OperateLogPageReqVO)。
func (s *Service) GetOperateLogPage(ctx context.Context, scope tenant.Scope, req *pageReq) (int64, []model.OperateLog, error) {
	var rows []model.OperateLog
	total, err := web.Paginate(func() *gorm.DB {
		q := query(ctx, s.db, scope)
		q = db.EqIfPresent(q, "user_id", req.userID)
		q = db.EqIfPresent(q, "biz_id", req.bizID)
		q = db.LikeIfPresent(q, "type", req.logType)
		q = db.LikeIfPresent(q, "sub_type", req.subType)
		q = db.LikeIfPresent(q, "action", req.action)
		return db.BetweenIfPresent(q, "create_time", req.createTime[0], req.createTime[1])
	}, "id DESC", req.page, &rows)
	return total, rows, err
}

// GetOperateLog OperateLogServiceImpl#getOperateLog。
func (s *Service) GetOperateLog(ctx context.Context, scope tenant.Scope, id int64) (*model.OperateLog, error) {
	var rows []model.OperateLog
	if err := query(ctx, s.db, scope).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	return &rows[0], nil
}

// nicknames easy-trans 翻译 userId → AdminUserDO.nickname：按租户查，不套数据权限（Java 翻译时数据权限不生效）。
func (s *Service) nicknames(ctx context.Context, scope tenant.Scope, ids []int64) (map[int64]string, error) {
	result := map[int64]string{}
	if len(ids) == 0 {
		return result, nil
	}
	var users []model.AdminUser
	q := db.NotDeleted(scope.Table(s.db.WithContext(ctx), model.TableUsers), model.TableUsers)
	if err := q.Where("id IN ?", ids).Find(&users).Error; err != nil {
		return nil, err
	}
	for _, user := range users {
		result[user.ID] = user.Nickname
	}
	return result, nil
}

// PageOperateLog 分页并按 @TransMethodResult 填 userName。
func (s *Service) PageOperateLog(ctx context.Context, scope tenant.Scope, req *pageReq) (web.PageResult[OperateLogRespVO], error) {
	total, rows, err := s.GetOperateLogPage(ctx, scope, req)
	if err != nil {
		return web.PageResult[OperateLogRespVO]{}, err
	}
	ids := make([]int64, 0, len(rows))
	for _, row := range rows {
		ids = append(ids, row.UserID)
	}
	names, err := s.nicknames(ctx, scope, ids)
	if err != nil {
		return web.PageResult[OperateLogRespVO]{}, err
	}
	return web.MapPage(total, rows, func(row model.OperateLog) OperateLogRespVO {
		resp := respOf(row)
		if name, ok := names[row.UserID]; ok {
			resp.UserName = &name
		}
		return resp
	}), nil
}

// Handler 管理后台 - 操作日志。
type Handler struct {
	service *Service
}

// NewHandler 构造操作日志 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/operate-log/export-excel", web.RequirePermission("system:operate-log:export"), h.export,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("bizId", "integer", false),
		web.QueryParam("type", "string", false),
		web.QueryParam("subType", "string", false),
		web.QueryParam("action", "string", false),
		web.QueryParam("createTime", "[]string", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/system/operate-log/get", web.RequirePermission("system:operate-log:query"), h.get, web.QueryParam("id", "integer", true), web.Result[OperateLogRespVO]())
	routes.Handle(http.MethodGet, "/system/operate-log/page", web.RequirePermission("system:operate-log:query"), h.page,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("bizId", "integer", false),
		web.QueryParam("type", "string", false),
		web.QueryParam("subType", "string", false),
		web.QueryParam("action", "string", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[OperateLogRespVO]]())
}

// get Java OperateLogController#getOperateLog（没有 @TransMethodResult，userName 为 null）。
func (h *Handler) get(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetOperateLog(c.Request.Context(), scope, id)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if row == nil {
		web.Success[*OperateLogRespVO](c, nil)
		return
	}
	resp := respOf(*row)
	web.Success(c, &resp)
}

// page Java OperateLogController#pageOperateLog（@TransMethodResult 填 userName）。
func (h *Handler) page(c *gin.Context) {
	req, err := bindPageReq(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.PageOperateLog(c.Request.Context(), scope, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, resp)
}

// export OperateLogController#exportOperateLog：操作日志.xls，工作表「数据列表」，操作人按 @TransMethodResult 填昵称。
// 「用户类型」只有 @DictFormat、没有 DictConvert 转换器，Java 照写整数。
func (h *Handler) export(c *gin.Context) {
	req, err := bindPageReq(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.page.PageSize = web.PageSizeNone
	page, err := h.service.PageOperateLog(c.Request.Context(), scope, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	sheet := excel.NewSheet("数据列表", "日志编号", "操作人", "用户类型", "操作模块类型", "操作名", "操作模块业务编号")
	for _, row := range page.List {
		sheet.Add(excel.Long(row.ID), excel.TextOf(row.UserName), excel.Int(row.UserType), excel.Text(row.Type),
			excel.Text(row.SubType), excel.Long(row.BizID))
	}
	excel.Write(c, "操作日志.xls", sheet)
}
