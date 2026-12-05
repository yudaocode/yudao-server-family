package auth

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/security"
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
	routes.Handle(http.MethodPost, "/system/auth/login", web.PermitAll, h.login)
	routes.Handle(http.MethodPost, "/system/auth/logout", web.PermitAll, h.logout)
	routes.Handle(http.MethodPost, "/system/auth/refresh-token", web.PermitAll, h.refreshToken)
	routes.Handle(http.MethodGet, "/system/auth/get-permission-info", web.Authenticated, h.getPermissionInfo)
}

func clientOf(c *gin.Context) Client {
	return Client{IP: web.ClientIP(c), UserAgent: web.UserAgent(c)}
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

// logout 登出系统，令牌不存在也返回 true。Java：AuthController#logout，@PermitAll。
func (h *Handler) logout(c *gin.Context) {
	accessToken := security.ObtainAuthorization(c.GetHeader(security.TokenHeader), c.Query(security.TokenParameter))
	if !isBlank(accessToken) {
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
	resp, err := h.service.RefreshToken(c.Request.Context(), scope, refreshToken)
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
