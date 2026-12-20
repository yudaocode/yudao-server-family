// Package infra 基础设施模块的装配：构造各功能的 service 与 handler 并登记路由。
//
// infra 不引用 system；system 需要 infra 的能力时只经 internal/infra/api。
package infra

import (
	"context"
	"errors"
	"time"

	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/apilog"
	fwdb "yudao-server-family/go/internal/framework/db"
	"yudao-server-family/go/internal/framework/dict"
	fwjob "yudao-server-family/go/internal/framework/job"
	frameworksse "yudao-server-family/go/internal/framework/sse"
	"yudao-server-family/go/internal/framework/web"
	frameworkws "yudao-server-family/go/internal/framework/websocket"
	"yudao-server-family/go/internal/infra/api"
	"yudao-server-family/go/internal/infra/codegen"
	"yudao-server-family/go/internal/infra/config"
	"yudao-server-family/go/internal/infra/datasource"
	"yudao-server-family/go/internal/infra/file"
	"yudao-server-family/go/internal/infra/job"
	"yudao-server-family/go/internal/infra/logger"
	"yudao-server-family/go/internal/infra/model"
	"yudao-server-family/go/internal/infra/redis"
	"yudao-server-family/go/internal/infra/sse"
	"yudao-server-family/go/internal/infra/websocket"
)

// Module infra 模块。
type Module struct {
	configs   *config.Service
	logs      *logger.Service
	webSocket *frameworkws.Handler
	sender    *frameworkws.Sender
	// sse、sseSender 在 SSE 关闭时为 nil
	sse       *frameworksse.Handler
	sseSender *frameworksse.Sender
	scheduler *fwjob.Scheduler
	jobs      *job.Service
	dicts     *lateDicts
	handlers  []interface{ Register(web.RouteGroup) }
}

// lateDicts 导出 Excel 的字典列用的字典数据（Java DictDataApi）：字典在 system 模块，system 在 infra 之后装配，
// 由 app 在对外服务前经 SetDictAPI 注入。
type lateDicts struct{ api dict.DictAPI }

func (d *lateDicts) GetDictDataList(ctx context.Context, dictType string) ([]dict.DictData, error) {
	if d.api == nil {
		return nil, errors.New("infra 模块未注入字典数据接口")
	}
	return d.api.GetDictDataList(ctx, dictType)
}

// SetDictAPI 注入字典数据接口（system 的字典），只在对外服务之前调用。
func (m *Module) SetDictAPI(api dict.DictAPI) {
	m.dicts.api = api
}

// Config infra 模块的配置。
type Config struct {
	// SSE yudao.sse.*；Enable 为 false 时不建 SSE 的连接与心跳（YudaoSseAutoConfiguration 不生效）。
	SSE frameworksse.Config
	// MasterDatabaseURL 本服务的主库连接串，作为数据源配置编号 0 展示（不含密码）。
	MasterDatabaseURL string
	// Encryptor 加密字段（数据源配置的密码）的加解密。
	Encryptor *fwdb.Encryptor
	// TimeZone 定时任务 CRON 表达式换算的时区（服务端时区）。
	TimeZone *time.Location
}

// New 装配 infra 模块。
func New(gdb *gorm.DB, redisClient *goredis.Client, moduleConfig Config) *Module {
	sseConfig := moduleConfig.SSE
	configs := config.NewService(gdb)
	logs := logger.NewService(gdb)
	fileConfigs := file.NewConfigService(gdb)
	sessions := frameworkws.NewSessionManager()
	sender := frameworkws.NewSender(sessions)
	m := &Module{
		configs:   configs,
		logs:      logs,
		webSocket: frameworkws.NewHandler(sessions, websocket.NewDemoListener(sender)),
		sender:    sender,
		dicts:     &lateDicts{},
	}
	if sseConfig.Enable {
		connections := frameworksse.NewManager(sseConfig.SendTimeout)
		m.sse = frameworksse.NewHandler(connections, sseConfig)
		m.sseSender = frameworksse.NewSender(connections, sseConfig.SendTimeout, sseConfig.MaxSendFailures)
	}
	dataSources := datasource.NewService(gdb, moduleConfig.Encryptor, moduleConfig.MasterDatabaseURL)
	jobLogs := job.NewLogService(gdb)
	m.scheduler = fwjob.NewScheduler(job.CleanHandlers(jobLogs, logs.CleanAccessLog, logs.CleanErrorLog), jobLogs,
		moduleConfig.TimeZone)
	m.jobs = job.NewService(gdb, m.scheduler)
	m.handlers = []interface{ Register(web.RouteGroup) }{
		config.NewHandler(configs, m.dicts),
		logger.NewHandler(logs, m.dicts),
		file.NewConfigHandler(fileConfigs),
		file.NewHandler(file.NewService(gdb, fileConfigs)),
		sse.NewHandler(sseConfig, m.sseSender),
		redis.NewHandler(redisClient),
		datasource.NewHandler(dataSources),
		codegen.NewHandler(codegen.NewService(gdb, dataSources)),
		job.NewHandler(m.jobs, jobLogs, m.dicts),
	}
	return m
}

// RegisterJobHandlers 登记其它模块的定时任务处理器（如 system 的 tokenCleanJob），只在 StartJobs 与对外服务之前调用。
func (m *Module) RegisterJobHandlers(handlers ...fwjob.Handler) {
	m.scheduler.Register(handlers...)
}

// StartJobs 按 infra_job 开始调度开启的任务（本地模式，go/AGENTS.md 第 9 节）。
func (m *Module) StartJobs(ctx context.Context) error {
	return m.jobs.Start(ctx)
}

// StandbyJobs 停止接受触发、不等待（停止服务时先于 HTTP 排空调用，见 fwjob.Scheduler.Standby）。
func (m *Module) StandbyJobs() {
	m.scheduler.Standby()
}

// StopJobs 停止调度并等正在执行的处理器结束，ctx 结束时取消处理器并返回 false。
func (m *Module) StopJobs(ctx context.Context) bool {
	return m.scheduler.Stop(ctx)
}

// APILogWriter API 访问日志与错误日志的写入（Java ApiAccessLogApiImpl、ApiErrorLogApiImpl）。
func (m *Module) APILogWriter() apilog.Writer {
	return m.logs
}

// WebSocketHandler /infra/ws 的握手与会话（登记在根路由上，不在 /admin-api 下）。
func (m *Module) WebSocketHandler() *frameworkws.Handler {
	return m.webSocket
}

// WebSocketSenderAPI 给 system 的 WebSocket 发送入口。
func (m *Module) WebSocketSenderAPI() api.WebSocketSenderAPI {
	return websocket.NewSenderAPI(m.sender)
}

// ConfigAPI 给 system 的参数配置读取（如 system.user.register-enabled）。
func (m *Module) ConfigAPI() api.ConfigAPI {
	return config.NewAPI(m.configs)
}

// SseSenderAPI 给 system 的 SSE 发送入口，SSE 关闭时不发送、不报错。
func (m *Module) SseSenderAPI() api.SseSenderAPI {
	return sse.NewSenderAPI(m.sseSender)
}

// SseHandler /infra/sse/connect、/infra/sse/close 与心跳（登记在根路由上）；SSE 关闭时为 nil。
func (m *Module) SseHandler() *frameworksse.Handler {
	return m.sse
}

// RequiredColumns 启动时只读检查的表和列。
func RequiredColumns() map[string][]string {
	return model.RequiredColumns()
}

// Register 登记 infra 的全部路由。
func (m *Module) Register(routes web.RouteGroup) {
	for _, handler := range m.handlers {
		handler.Register(routes)
	}
}
