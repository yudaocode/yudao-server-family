// Package infra 基础设施模块的装配：构造各功能的 service 与 handler 并登记路由。
//
// infra 不引用 system；system 需要 infra 的能力时只经 internal/infra/api。
package infra

import (
	"context"
	"time"

	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/apilog"
	fwdb "yudao-server-family/go/internal/framework/db"
	fwjob "yudao-server-family/go/internal/framework/job"
	"yudao-server-family/go/internal/framework/mq"
	frameworksse "yudao-server-family/go/internal/framework/sse"
	"yudao-server-family/go/internal/framework/web"
	frameworkws "yudao-server-family/go/internal/framework/websocket"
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
	configs *config.Service
	logs    *logger.Service
	// webSocket、sender 在 WebSocket 关闭时为 nil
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

// Config infra 模块的配置。
type Config struct {
	// WebSocketEnable yudao.websocket.enable；为 false 时不建连接管理与发送器（YudaoWebSocketAutoConfiguration 不生效）。
	WebSocketEnable bool
	// SSE yudao.sse.*；Enable 为 false 时不建 SSE 的连接与心跳（YudaoSseAutoConfiguration 不生效）。
	SSE frameworksse.Config
	// MasterDatabaseURL 本服务的主库连接串，作为数据源配置编号 0 展示（不含密码）。
	MasterDatabaseURL string
	// Encryptor 加密字段（数据源配置的密码）的加解密。
	Encryptor *fwdb.Encryptor
	// TimeZone 定时任务 CRON 表达式换算的时区（服务端时区）。
	TimeZone   *time.Location
	JobCluster bool
}

// New 装配 infra 模块。
func New(gdb *gorm.DB, redisClient *goredis.Client, moduleConfig Config) *Module {
	sseConfig := moduleConfig.SSE
	configs := config.NewService(gdb)
	logs := logger.NewService(gdb)
	fileConfigs := file.NewConfigService(gdb)
	m := &Module{configs: configs, logs: logs, dicts: &lateDicts{}}
	if moduleConfig.WebSocketEnable {
		sessions := frameworkws.NewSessionManager()
		m.sender = frameworkws.NewSender(sessions)
		m.webSocket = frameworkws.NewHandler(sessions, websocket.NewDemoListener(m.sender))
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
	if moduleConfig.JobCluster {
		m.scheduler.EnableCluster(redisClient, m.jobs.Current, m.jobs.Refresh)
	}
	m.handlers = []interface{ Register(web.RouteGroup) }{
		config.NewHandler(configs, m.dicts),
		logger.NewHandler(logs, m.dicts),
		file.NewConfigHandler(fileConfigs),
		file.NewHandler(file.NewService(gdb, fileConfigs)),
		sse.NewHandler(sseConfig, m.sseSender, moduleConfig.WebSocketEnable),
		redis.NewHandler(redisClient),
		datasource.NewHandler(dataSources),
		codegen.NewHandler(codegen.NewService(gdb, dataSources)),
		job.NewHandler(m.jobs, jobLogs, m.dicts),
	}
	return m
}

// SubscribePush 只订阅已开启的通道，启动失败时关闭之前建立的订阅。
func (m *Module) SubscribePush(ctx context.Context, client *goredis.Client, ws, sse mq.Config) (func(), error) {
	var buses []mq.Bus
	closeAll := func() {
		for _, b := range buses {
			b.Close()
		}
	}
	if ws.Type != "local" && m.sender != nil {
		bus, err := m.sender.SubscribePush(ctx, client, ws)
		if err != nil {
			return nil, err
		}
		buses = append(buses, bus)
	}
	if sse.Type != "local" && m.sseSender != nil {
		bus, err := m.sseSender.SubscribePush(ctx, client, sse)
		if err != nil {
			closeAll()
			return nil, err
		}
		buses = append(buses, bus)
	}
	return closeAll, nil
}

// RegisterJobHandlers 登记其它模块的定时任务处理器（如 system 的 tokenCleanJob），只在 StartJobs 与对外服务之前调用。
func (m *Module) RegisterJobHandlers(handlers ...fwjob.Handler) {
	m.scheduler.Register(handlers...)
}

// StartJobs 按 infra_job 开始调度开启的任务（go/AGENTS.md 第 9 节）。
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

// WebSocketHandler /infra/ws 的握手与会话（登记在根路由上，不在 /admin-api 下）；WebSocket 关闭时为 nil。
func (m *Module) WebSocketHandler() *frameworkws.Handler {
	return m.webSocket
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
