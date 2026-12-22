package job

import (
	"net/http"
	"time"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/dict"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/enums"
	"yudao-server-family/go/internal/infra/model"
)

// JobSaveReqVO 管理后台 - 定时任务创建/修改 Request VO。
type JobSaveReqVO struct {
	ID             *int64  `json:"id"`
	Name           *string `json:"name" validate:"notempty" msg:"notempty=任务名称不能为空"`
	HandlerName    *string `json:"handlerName" validate:"notempty" msg:"notempty=处理器的名字不能为空"`
	HandlerParam   *string `json:"handlerParam"`
	CronExpression *string `json:"cronExpression" validate:"notempty" msg:"notempty=CRON 表达式不能为空"`
	RetryCount     *int32  `json:"retryCount" validate:"required" msg:"required=重试次数不能为空"`
	RetryInterval  *int32  `json:"retryInterval" validate:"required" msg:"required=重试间隔不能为空"`
	MonitorTimeout *int32  `json:"monitorTimeout"`
}

// JobPageReqVO 管理后台 - 定时任务分页 Request VO。
type JobPageReqVO struct {
	Page        web.PageParam
	Name        *string
	Status      *int32
	HandlerName *string
}

// JobRespVO 管理后台 - 定时任务 Response VO。
type JobRespVO struct {
	ID             web.Long `json:"id"`
	Name           string   `json:"name"`
	Status         int      `json:"status"`
	HandlerName    string   `json:"handlerName"`
	HandlerParam   *string  `json:"handlerParam"`
	CronExpression string   `json:"cronExpression"`
	RetryCount     int      `json:"retryCount"`
	RetryInterval  int      `json:"retryInterval"`
	MonitorTimeout int      `json:"monitorTimeout"`
	CreateTime     web.Time `json:"createTime"`
}

// RespOf JobDO 转 JobRespVO。
func RespOf(row model.Job) JobRespVO {
	return JobRespVO{
		ID: web.Long(row.ID), Name: row.Name, Status: row.Status, HandlerName: row.HandlerName,
		HandlerParam: row.HandlerParam, CronExpression: row.CronExpression, RetryCount: row.RetryCount,
		RetryInterval: row.RetryInterval, MonitorTimeout: row.MonitorTimeout, CreateTime: web.Time(row.CreateTime),
	}
}

// JobLogPageReqVO 管理后台 - 定时任务日志分页 Request VO。
type JobLogPageReqVO struct {
	Page        web.PageParam
	JobID       *int64
	HandlerName *string
	BeginTime   *time.Time
	EndTime     *time.Time
	Status      *int32
}

// JobLogRespVO 管理后台 - 定时任务日志 Response VO。
type JobLogRespVO struct {
	ID           web.Long  `json:"id"`
	JobID        web.Long  `json:"jobId"`
	HandlerName  string    `json:"handlerName"`
	HandlerParam *string   `json:"handlerParam"`
	ExecuteIndex int       `json:"executeIndex"`
	BeginTime    web.Time  `json:"beginTime"`
	EndTime      *web.Time `json:"endTime"`
	Duration     *int      `json:"duration"`
	Status       int       `json:"status"`
	Result       *string   `json:"result"`
	CreateTime   web.Time  `json:"createTime"`
}

// LogRespOf JobLogDO 转 JobLogRespVO。
func LogRespOf(row model.JobLog) JobLogRespVO {
	resp := JobLogRespVO{
		ID: web.Long(row.ID), JobID: web.Long(row.JobID), HandlerName: row.HandlerName, HandlerParam: row.HandlerParam,
		ExecuteIndex: row.ExecuteIndex, BeginTime: web.Time(row.BeginTime), Duration: row.Duration, Status: row.Status,
		Result: row.Result, CreateTime: web.Time(row.CreateTime),
	}
	if row.EndTime != nil {
		end := web.Time(*row.EndTime)
		resp.EndTime = &end
	}
	return resp
}

// Handler 管理后台 - 定时任务与定时任务日志。
type Handler struct {
	service *Service
	logs    *LogService
	dicts   dict.DictAPI
}

// NewHandler 构造定时任务 handler；dicts 是导出的字典列用的字典数据。
func NewHandler(service *Service, logs *LogService, dicts dict.DictAPI) *Handler {
	return &Handler{service: service, logs: logs, dicts: dicts}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/infra/job/export-excel", web.RequirePermission("infra:job:export"), h.export,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("handlerName", "string", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/infra/job-log/export-excel", web.RequirePermission("infra:job:export"), h.exportLog,
		web.PageParams(),
		web.QueryParam("jobId", "integer", false),
		web.QueryParam("handlerName", "string", false),
		web.QueryParam("beginTime", "string", false),
		web.QueryParam("endTime", "string", false),
		web.QueryParam("status", "integer", false),
		excel.Download())
	routes.Handle(http.MethodPost, "/infra/job/create", web.RequirePermission("infra:job:create"), h.create, web.JSONBody[JobSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/infra/job/update", web.RequirePermission("infra:job:update"), h.update, web.JSONBody[JobSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodPut, "/infra/job/update-status", web.RequirePermission("infra:job:update"), h.updateStatus,
		web.QueryParam("id", "integer", true),
		web.QueryParam("status", "integer", true),
		web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/job/delete", web.RequirePermission("infra:job:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/infra/job/delete-list", web.RequirePermission("infra:job:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodPut, "/infra/job/trigger", web.RequirePermission("infra:job:trigger"), h.trigger, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodPost, "/infra/job/sync", web.RequirePermission("infra:job:create"), h.sync, web.Result[bool]())
	routes.Handle(http.MethodGet, "/infra/job/get", web.RequirePermission("infra:job:query"), h.get, web.QueryParam("id", "integer", true), web.Result[JobRespVO]())
	routes.Handle(http.MethodGet, "/infra/job/page", web.RequirePermission("infra:job:query"), h.page,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("handlerName", "string", false),
		web.Result[web.PageResult[JobRespVO]]())
	routes.Handle(http.MethodGet, "/infra/job/get_next_times", web.RequirePermission("infra:job:query"), h.nextTimes,
		web.QueryParam("id", "integer", true),
		web.QueryParam("count", "integer", false),
		web.Result[[]web.Time]())
	routes.Handle(http.MethodGet, "/infra/job-log/get", web.RequirePermission("infra:job:query"), h.getLog, web.QueryParam("id", "integer", true), web.Result[JobLogRespVO]())
	routes.Handle(http.MethodGet, "/infra/job-log/page", web.RequirePermission("infra:job:query"), h.logPage,
		web.PageParams(),
		web.QueryParam("jobId", "integer", false),
		web.QueryParam("handlerName", "string", false),
		web.QueryParam("beginTime", "string", false),
		web.QueryParam("endTime", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[web.PageResult[JobLogRespVO]]())
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[JobSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateJob(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[JobSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateJob(c.Request.Context(), web.Operator(c), req))
}

func (h *Handler) updateStatus(c *gin.Context) {
	params := web.ParamsOf(c)
	id, err := params.RequiredLong("id")
	var status int32
	if err == nil {
		status, err = params.RequiredInt("status")
	}
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateJobStatus(c.Request.Context(), web.Operator(c), id, status))
}

func (h *Handler) delete(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteJob(c.Request.Context(), web.Operator(c), id))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err == nil && ids.Empty() {
		err = web.ErrSelectByIDsEmpty // JobServiceImpl#deleteJobList 先 selectByIds
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteJobList(c.Request.Context(), web.Operator(c), ids.Values))
}

func (h *Handler) trigger(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.TriggerJob(c.Request.Context(), id))
}

func (h *Handler) sync(c *gin.Context) {
	if err := web.Authorize(c); err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.SyncJob(c.Request.Context()))
}

func (h *Handler) get(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetJob(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*JobRespVO](c, nil, err)
		return
	}
	resp := RespOf(*row)
	web.Respond(c, &resp, nil)
}

// bindPage 绑定 JobPageReqVO（@Valid），再做权限校验。
func bindPage(c *gin.Context) (*JobPageReqVO, error) {
	b := web.BindQuery(c)
	req := &JobPageReqVO{Page: b.Page(true), Name: b.String("name"), Status: b.Int("status"),
		HandlerName: b.String("handlerName")}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	return req, err
}

func (h *Handler) page(c *gin.Context) {
	req, err := bindPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetJobPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

// nextTimes JobController#getJobNextTimes：count 缺省为 5。
func (h *Handler) nextTimes(c *gin.Context) {
	params := web.ParamsOf(c)
	id, err := params.RequiredLong("id")
	var count int32
	if err == nil {
		count, err = params.DefaultInt("count", 5)
	}
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	times, err := h.service.GetJobNextTimes(c.Request.Context(), id, count)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp := make([]web.Time, len(times))
	for i, at := range times {
		resp[i] = web.Time(at)
	}
	web.Respond(c, resp, nil)
}

func (h *Handler) getLog(c *gin.Context) {
	id, err := web.ID(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.logs.GetJobLog(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*JobLogRespVO](c, nil, err)
		return
	}
	resp := LogRespOf(*row)
	web.Respond(c, &resp, nil)
}

// bindLogPage 绑定 JobLogPageReqVO（@Valid），再做权限校验。
func bindLogPage(c *gin.Context) (*JobLogPageReqVO, error) {
	b := web.BindQuery(c)
	req := &JobLogPageReqVO{Page: b.Page(true), JobID: b.Long("jobId"), HandlerName: b.String("handlerName"),
		BeginTime: b.Time("beginTime", web.FormatThenSchema), EndTime: b.Time("endTime", web.FormatThenSchema), Status: b.Int("status")}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	return req, err
}

func (h *Handler) logPage(c *gin.Context) {
	req, err := bindLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.logs.GetJobLogPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}

// export JobController#exportJobExcel：定时任务.xls，工作表「数据」。
func (h *Handler) export(c *gin.Context) {
	req, err := bindPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.service.GetJobPage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := dict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "任务编号", "任务名称", "任务状态", "处理器的名字", "处理器的参数", "CRON 表达式",
		"监控超时时间", "创建时间")
	for _, row := range page.List {
		status, err := excel.DictCell(dicts, enums.DictTypeJobStatus, row.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Text(row.Name), status, excel.Text(row.HandlerName),
			excel.TextOf(row.HandlerParam), excel.Text(row.CronExpression), excel.Int(row.MonitorTimeout),
			excel.DateTime(row.CreateTime))
	}
	excel.Write(c, "定时任务.xls", sheet)
}

// exportLog JobLogController#exportJobLogExcel：任务日志.xls，工作表「数据」。
func (h *Handler) exportLog(c *gin.Context) {
	req, err := bindLogPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	req.Page.PageSize = web.PageSizeNone
	page, err := h.logs.GetJobLogPage(c.Request.Context(), req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	dicts := dict.NewDicts(c.Request.Context(), h.dicts)
	sheet := excel.NewSheet("数据", "日志编号", "任务编号", "处理器的名字", "处理器的参数", "第几次执行", "开始执行时间",
		"结束执行时间", "执行时长", "任务状态", "结果数据", "创建时间")
	for _, row := range page.List {
		status, err := excel.DictCell(dicts, enums.DictTypeJobLogStatus, row.Status)
		if err != nil {
			web.Fail(c, err)
			return
		}
		sheet.Add(excel.Long(row.ID), excel.Long(row.JobID), excel.Text(row.HandlerName), excel.TextOf(row.HandlerParam),
			excel.Int(row.ExecuteIndex), excel.DateTime(row.BeginTime), excel.DateTimeOf(row.EndTime),
			excel.IntOf(row.Duration), status, excel.TextOf(row.Result), excel.DateTime(row.CreateTime))
	}
	excel.Write(c, "任务日志.xls", sheet)
}
