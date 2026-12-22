package loginlog

import (
	"context"
	"net/http"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/db"
	fwdict "yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/dict"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// LoginLogRespVO 管理后台 - 登录日志 Response VO。
type LoginLogRespVO struct {
	ID         web.Long `json:"id"`
	LogType    int64    `json:"logType"`
	UserID     web.Long `json:"userId"`
	UserType   int      `json:"userType"`
	TraceID    string   `json:"traceId"`
	Username   string   `json:"username"`
	Result     int      `json:"result"`
	UserIP     string   `json:"userIp"`
	UserAgent  string   `json:"userAgent"`
	CreateTime web.Time `json:"createTime"`
}

func respOf(row model.LoginLog) LoginLogRespVO {
	return LoginLogRespVO{
		ID: web.Long(row.ID), LogType: row.LogType, UserID: web.Long(row.UserID), UserType: row.UserType,
		TraceID: row.TraceID, Username: row.Username, Result: row.Result, UserIP: row.UserIP,
		UserAgent: row.UserAgent, CreateTime: web.Time(row.CreateTime),
	}
}

// PageReq LoginLogPageReqVO。
type PageReq struct {
	Page       web.PageParam
	UserIP     *string
	Username   *string
	Status     *bool
	CreateTime web.TimeRange
}

func query(ctx context.Context, gdb *gorm.DB, scope tenant.Scope) *gorm.DB {
	return db.NotDeleted(scope.Table(gdb.WithContext(ctx), model.TableLoginLog), model.TableLoginLog)
}

// GetLoginLogPage LoginLogMapper#selectPage：status 为 true 只看成功，为 false 只看失败。
func (s *Service) GetLoginLogPage(ctx context.Context, scope tenant.Scope, req *PageReq) (web.PageResult[LoginLogRespVO], error) {
	var rows []model.LoginLog
	total, err := web.Paginate(func() *gorm.DB {
		q := query(ctx, s.db, scope)
		q = db.LikeIfPresent(q, "user_ip", req.UserIP)
		q = db.LikeIfPresent(q, "username", req.Username)
		q = db.BetweenIfPresent(q, "create_time", req.CreateTime[0], req.CreateTime[1])
		if req.Status != nil && *req.Status {
			q = q.Where("result = ?", enums.LoginResultSuccess)
		} else if req.Status != nil {
			q = q.Where("result > ?", enums.LoginResultSuccess)
		}
		return q
	}, "id DESC", req.Page, &rows)
	if err != nil {
		return web.PageResult[LoginLogRespVO]{}, err
	}
	return web.MapPage(total, rows, respOf), nil
}

// GetLoginLog LoginLogServiceImpl#getLoginLog。
func (s *Service) GetLoginLog(ctx context.Context, scope tenant.Scope, id int64) (*LoginLogRespVO, error) {
	var rows []model.LoginLog
	if err := query(ctx, s.db, scope).Where("id = ?", id).Limit(1).Find(&rows).Error; err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, nil
	}
	resp := respOf(rows[0])
	return &resp, nil
}

// Handler 管理后台 - 登录日志。
type Handler struct {
	service *Service
	dicts   fwdict.DictAPI
}

// NewHandler 构造登录日志 handler；dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, dicts fwdict.DictAPI) *Handler {
	return &Handler{service: service, dicts: dicts}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/login-log/export-excel", web.RequirePermission("system:login-log:export"), h.export,
		web.PageParams(),
		web.QueryParam("userIp", "string", false),
		web.QueryParam("username", "string", false),
		web.QueryParam("status", "boolean", false),
		web.QueryParam("createTime", "[]string", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/system/login-log/get", web.RequirePermission("system:login-log:query"), h.get, web.QueryParam("id", "integer", true), web.Result[LoginLogRespVO]())
	routes.Handle(http.MethodGet, "/system/login-log/page", web.RequirePermission("system:login-log:query"), h.page,
		web.PageParams(),
		web.QueryParam("userIp", "string", false),
		web.QueryParam("username", "string", false),
		web.QueryParam("status", "boolean", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[LoginLogRespVO]]())
}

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
	resp, err := h.service.GetLoginLog(c.Request.Context(), scope, id)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, resp)
}

// BindPageReq 绑定 LoginLogPageReqVO（@Valid）。
func BindPageReq(c *gin.Context) (*PageReq, error) {
	b := web.BindQuery(c)
	req := &PageReq{
		Page: b.Page(true), UserIP: b.String("userIp"), Username: b.String("username"),
		Status: b.Bool("status"), CreateTime: b.TimeRange("createTime", web.SchemaThenFormat),
	}
	if err := b.Err(); err != nil {
		return nil, err
	}
	return req, nil
}

func (h *Handler) page(c *gin.Context) {
	req, err := BindPageReq(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetLoginLogPage(c.Request.Context(), scope, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, resp)
}

// export LoginLogController#exportLoginLog：登录日志.xls，工作表「数据列表」。
func (h *Handler) export(c *gin.Context) {
	req, err := BindPageReq(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetLoginLogPage(c.Request.Context(), scope, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := fwdict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据列表", "日志主键", "日志类型", "用户账号", "登录结果", "登录 IP", "浏览器 UA", "登录时间")
	for _, row := range page.List {
		logType, err := excel.DictCell(dicts, dict.TypeLoginType, row.LogType)
		if err != nil {
			web.Fail(c, err)
			return
		}
		result, err := excel.DictCell(dicts, dict.TypeLoginResult, row.Result)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), logType, excel.Text(row.Username), result, excel.Text(row.UserIP),
			excel.Text(row.UserAgent), excel.DateTime(row.CreateTime))
	}
	excel.Write(c, "登录日志.xls", sheet)
}
