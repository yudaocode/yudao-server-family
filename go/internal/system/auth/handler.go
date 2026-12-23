package auth

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/web"
)

// Handler 管理后台 - 认证。
type Handler struct {
	service *Service
}

// NewHandler 构造认证 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。AuthController 类上没有 @TenantIgnore：免登录接口也要求租户。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/auth/login", web.PermitAll, h.login,
		web.JSONBody[AuthLoginReqVO](),
		web.Result[AuthLoginRespVO]())
	routes.Handle(http.MethodPost, "/system/auth/logout", web.PermitAll, h.logout,
		web.Result[bool](),
		web.QueryParam("token", "string", false))
	routes.Handle(http.MethodPost, "/system/auth/refresh-token", web.PermitAll, h.refreshToken,
		web.Result[AuthLoginRespVO](),
		web.QueryParam("refreshToken", "string", true))
	routes.Handle(http.MethodGet, "/system/auth/get-permission-info", web.Authenticated, h.getPermissionInfo, web.Result[AuthPermissionInfoRespVO]())
	routes.Handle(http.MethodPost, "/system/auth/sms-login", web.PermitAll, h.smsLogin,
		web.JSONBody[AuthSmsLoginReqVO](),
		web.Result[AuthLoginRespVO]())
	routes.Handle(http.MethodPost, "/system/auth/send-sms-code", web.PermitAll, h.sendSmsCode,
		web.JSONBody[AuthSmsSendReqVO](),
		web.Result[bool]())
	routes.Handle(http.MethodPost, "/system/auth/reset-password", web.PermitAll, h.resetPassword,
		web.JSONBody[AuthResetPasswordReqVO](),
		web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/auth/social-auth-redirect", web.PermitAll, h.socialAuthRedirect,
		web.Result[string](),
		web.QueryParam("type", "integer", true),
		web.QueryParam("redirectUri", "string", true))
	routes.Handle(http.MethodPost, "/system/auth/social-login", web.PermitAll, h.socialLogin,
		web.JSONBody[AuthSocialLoginReqVO](),
		web.Result[AuthLoginRespVO]())
	routes.Handle(http.MethodPost, "/system/auth/register", web.PermitAll, h.register,
		web.JSONBody[AuthRegisterReqVO](),
		web.Result[AuthLoginRespVO]())
	routes.Handle(http.MethodPost, "/system/auth/create-qrcode", web.PermitAll, h.createQrcode, web.Result[AuthQrcodeCreateRespVO]())
	routes.Handle(http.MethodPost, "/system/auth/confirm-qrcode", web.Authenticated, h.confirmQrcode,
		web.JSONBody[AuthQrcodeConfirmReqVO](),
		web.Result[bool]())
	routes.Handle(http.MethodPost, "/system/auth/qrcode-login", web.PermitAll, h.qrcodeLogin,
		web.JSONBody[AuthQrcodePollReqVO](),
		web.Result[AuthQrcodePollRespVO]())
}

// clientOf 请求方信息；请求带有效令牌时记下登录用户，作为审计字段的操作人。
func clientOf(c *gin.Context) Client {
	client := Client{IP: web.ClientIP(c), UserAgent: web.UserAgent(c)}
	if user := web.LoginUser(c); user != nil {
		id := user.ID
		client.Operator = &id
	}
	return client
}

// login 使用账号密码登录。Java：AuthController#login，@PermitAll。
func (h *Handler) login(c *gin.Context) {
	var req AuthLoginReqVO
	if err := web.BindJSON(c, &req); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.Login(c.Request.Context(), scope, clientOf(c), &req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, resp)
}

// logout 登出系统，令牌不存在也返回 true。令牌取自 Authorization 请求头，或 token 参数（查询串、表单体）。
// Java：AuthController#logout，@PermitAll。
func (h *Handler) logout(c *gin.Context) {
	accessToken := web.ObtainAuthorization(c)
	if !str.IsBlank(accessToken) {
		scope, err := web.TenantScope(c)
		if err != nil {
			web.Fail(c, err)
			return
		}
		if err := h.service.Logout(c.Request.Context(), scope, clientOf(c), accessToken); err != nil {
			web.Fail(c, err)
			return
		}
	}
	web.Success(c, true)
}

// refreshToken 刷新令牌，refreshToken 可放查询串或表单。Java：AuthController#refreshToken，@PermitAll。
func (h *Handler) refreshToken(c *gin.Context) {
	refreshToken, err := web.RequestParam(c, "refreshToken")
	if err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.RefreshToken(c.Request.Context(), scope, clientOf(c), refreshToken)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, resp)
}

// getPermissionInfo 获取登录用户的权限信息，用户不存在时 data 为 null。Java：AuthController#getPermissionInfo。
func (h *Handler) getPermissionInfo(c *gin.Context) {
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	info, err := h.service.GetPermissionInfo(c.Request.Context(), scope, web.LoginUser(c).ID)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, info)
}
