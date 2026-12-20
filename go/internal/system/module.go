// Package system 系统管理模块的装配：构造各功能的 service 与 handler、登记路由，并实现 framework 反向调用的
// 认证、授权与租户校验（security.Backend）。
package system

import (
	"context"

	goredis "github.com/redis/go-redis/v9"
	"gorm.io/gorm"

	"yudao-server-family/go/internal/framework/captcha"
	"yudao-server-family/go/internal/framework/datapermission"
	fwdict "yudao-server-family/go/internal/framework/dict"
	fwjob "yudao-server-family/go/internal/framework/job"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/infra/api"
	"yudao-server-family/go/internal/system/auth"
	captchaapi "yudao-server-family/go/internal/system/captcha"
	"yudao-server-family/go/internal/system/dept"
	"yudao-server-family/go/internal/system/dict"
	"yudao-server-family/go/internal/system/ip"
	"yudao-server-family/go/internal/system/job"
	"yudao-server-family/go/internal/system/logger/loginlog"
	"yudao-server-family/go/internal/system/logger/operatelog"
	"yudao-server-family/go/internal/system/mail"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/notice"
	"yudao-server-family/go/internal/system/notify"
	"yudao-server-family/go/internal/system/oauth2/client"
	"yudao-server-family/go/internal/system/oauth2/token"
	"yudao-server-family/go/internal/system/permission"
	"yudao-server-family/go/internal/system/post"
	"yudao-server-family/go/internal/system/sms"
	"yudao-server-family/go/internal/system/social"
	"yudao-server-family/go/internal/system/social/provider"
	tenantapi "yudao-server-family/go/internal/system/tenant"
	"yudao-server-family/go/internal/system/user"
)

// Config system 模块的配置。
type Config struct {
	// CaptchaEnable yudao.captcha.enable，默认 true。
	CaptchaEnable bool
	// Sms 短信（时区、验证码配置）。
	Sms sms.Config
	// Mail 邮件（时区、SMTP 选项）。
	Mail mail.Config
	// SocialAPIBaseOverride 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE：社交平台的服务端请求改发到这个本机地址
	// （只接受 http://127.0.0.1:端口，由 app 校验）。空串为生产配置。
	SocialAPIBaseOverride string
}

// InfraAPI system 用到的 infra 能力（经 internal/infra/api）。
type InfraAPI struct {
	WebSocketSender api.WebSocketSenderAPI
	SseSender       api.SseSenderAPI
	Config          api.ConfigAPI
}

// Module system 模块。
type Module struct {
	tenants     *tenantapi.Service
	tokens      *token.Service
	permissions *permission.Service
	sms         *sms.Service
	mail        *mail.Service
	dicts       fwdict.DictAPI
	jobs        []fwjob.Handler
	handlers    []interface{ Register(web.RouteGroup) }
}

// DictAPI 给 infra 导出 Excel 的字典数据（Java DictDataApi#getDictDataList）。
func (m *Module) DictAPI() fwdict.DictAPI {
	return m.dicts
}

// JobHandlers system 的定时任务处理器（tokenCleanJob、demoJob），由 infra 的调度器登记。
func (m *Module) JobHandlers() []fwjob.Handler {
	return m.jobs
}

// WaitBackground 停止服务时等待后台的短信、邮件发送结束，ctx 结束时放弃等待，仍有在途发送才返回 false。
func (m *Module) WaitBackground(ctx context.Context) bool {
	smsDone := m.sms.Wait(ctx)
	return m.mail.Wait(ctx) && smsDone
}

// New 装配 system 模块。
func New(gdb *gorm.DB, redis *goredis.Client, engine *captcha.Engine, config Config, infra InfraAPI) *Module {
	operateLogs := operatelog.NewService(gdb)
	depts := dept.NewService(gdb)
	posts := post.NewService(gdb)
	dicts := dict.NewService(gdb)
	excelDicts := dict.NewExcelDicts(dicts)
	permissions := permission.NewService(gdb, depts, operateLogs)
	tenants := tenantapi.NewService(gdb)
	users := user.NewService(gdb)
	clients := client.NewService(gdb)
	tokens := token.NewService(gdb, redis, users, clients)
	users.SetDeps(user.Deps{Depts: depts, Posts: posts, Permissions: permissions, Dicts: dicts, Logs: operateLogs,
		Configs: infra.Config}, tokens)
	tenants.SetDeps(tenantapi.Deps{Users: users, Permissions: permissions, Logs: operateLogs})
	loginLogs := loginlog.NewService(gdb)
	authService := auth.NewService(users, tokens, loginLogs, permissions, engine, config.CaptchaEnable)
	smsService := sms.NewService(gdb, redis, config.Sms)
	authService.SetSmsDeps(auth.SmsDeps{DB: gdb, Sms: smsService})
	mailService := mail.NewService(gdb, config.Mail)
	socialService := social.NewService(gdb, redis, provider.NewClient(provider.Options{
		Redis: redis, BaseOverride: config.SocialAPIBaseOverride,
	}))
	authService.SetSocial(socialService)
	authService.SetQrcodeStore(auth.NewQrcodeStore(redis))
	return &Module{
		tenants:     tenants,
		tokens:      tokens,
		permissions: permissions,
		sms:         smsService,
		mail:        mailService,
		dicts:       excelDicts,
		jobs:        job.Handlers(gdb, tokens),
		handlers: []interface{ Register(web.RouteGroup) }{
			auth.NewHandler(authService),
			auth.NewOAuth2TokenHandler(authService),
			client.NewHandler(clients),
			social.NewHandler(socialService),
			captchaapi.NewHandler(engine),
			tenantapi.NewHandler(tenants, excelDicts),
			dept.NewHandler(depts),
			post.NewHandler(posts, excelDicts),
			dict.NewHandler(dicts),
			permission.NewHandler(permissions, excelDicts),
			user.NewHandler(users),
			loginlog.NewHandler(loginLogs, excelDicts),
			operatelog.NewHandler(operateLogs),
			notice.NewHandler(notice.NewService(gdb), infra.WebSocketSender, infra.SseSender),
			notify.NewHandler(notify.NewService(gdb)),
			ip.NewHandler(),
			sms.NewHandler(smsService, nil, excelDicts),
			mail.NewHandler(mailService, func(ctx context.Context, scope tenant.Scope, id int64) (*model.AdminUser, error) {
				return users.GetUser(ctx, nil, scope, id)
			}),
		},
	}
}

// RequiredColumns 启动时只读检查的表和列。
func RequiredColumns() map[string][]string {
	return model.RequiredColumns()
}

// Register 登记 system 的全部路由。
func (m *Module) Register(routes web.RouteGroup) {
	for _, handler := range m.handlers {
		handler.Register(routes)
	}
}

// SecurityBackend framework 需要的认证、授权与租户校验能力。
func (m *Module) SecurityBackend() security.Backend {
	return backend{m}
}

type backend struct{ m *Module }

func (b backend) CheckAccessToken(ctx context.Context, accessToken string) (*security.LoginUser, error) {
	return b.m.tokens.CheckAccessToken(ctx, accessToken)
}

// HasAnyPermissions 角色与授权都在给定租户内判定（守卫传入当前租户；越权访问其它租户的请求已被拦截）。
func (b backend) HasAnyPermissions(ctx context.Context, user *security.LoginUser, tenantID int64, permissions ...string) (bool, error) {
	return b.m.permissions.HasAnyPermissions(ctx, tenant.Of(tenantID), user.ID, permissions...)
}

func (b backend) ValidTenant(ctx context.Context, tenantID int64) error {
	return b.m.tenants.ValidTenant(ctx, tenantID)
}

// GetDeptDataPermission 用户在给定租户内的部门数据权限（PermissionServiceImpl#getDeptDataPermission）。
func (b backend) GetDeptDataPermission(ctx context.Context, tenantID, userID int64) (datapermission.DeptDataPermission, error) {
	return b.m.permissions.GetDeptDataPermission(ctx, tenant.Of(tenantID), userID)
}
