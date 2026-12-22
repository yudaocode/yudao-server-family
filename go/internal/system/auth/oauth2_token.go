package auth

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/oauth2/token"
)

type OAuth2AccessTokenRespVO struct {
	ID           web.Long `json:"id"`
	AccessToken  string   `json:"accessToken"`
	RefreshToken string   `json:"refreshToken"`
	UserID       web.Long `json:"userId"`
	UserType     int      `json:"userType"`
	ClientID     string   `json:"clientId"`
	CreateTime   web.Time `json:"createTime"`
	ExpiresTime  web.Time `json:"expiresTime"`
}

func accessTokenRespOf(row model.OAuth2AccessToken) OAuth2AccessTokenRespVO {
	return OAuth2AccessTokenRespVO{
		ID: web.Long(row.ID), AccessToken: row.AccessToken, RefreshToken: row.RefreshToken, UserID: web.Long(row.UserID),
		UserType: row.UserType, ClientID: row.ClientID, CreateTime: web.Time(row.CreateTime), ExpiresTime: web.Time(row.ExpiresTime),
	}
}

// OAuth2TokenHandler 管理后台 - OAuth2.0 令牌（OAuth2TokenController）。删除照 Java 走 AdminAuthService#logout，
// 登出日志类型为 LOGOUT_DELETE（202）。
type OAuth2TokenHandler struct {
	service *Service
}

// NewOAuth2TokenHandler 构造令牌管理 handler。
func NewOAuth2TokenHandler(service *Service) *OAuth2TokenHandler {
	return &OAuth2TokenHandler{service: service}
}

// Register 登记路由。
func (h *OAuth2TokenHandler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/oauth2-token/page", web.RequirePermission("system:oauth2-token:page"), h.page,
		web.PageParams(),
		web.QueryParam("userId", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("clientId", "string", false),
		web.Result[web.PageResult[OAuth2AccessTokenRespVO]]())
	routes.Handle(http.MethodDelete, "/system/oauth2-token/delete", web.RequirePermission("system:oauth2-token:delete"), h.delete, web.QueryParam("accessToken", "string", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/oauth2-token/delete-list", web.RequirePermission("system:oauth2-token:delete"), h.deleteList, web.QueryParam("accessTokens", "[]string", true), web.Result[bool]())
}

func (h *OAuth2TokenHandler) page(c *gin.Context) {
	b := web.BindQuery(c)
	req := &token.AccessTokenPageReq{Page: b.Page(true), UserID: b.Long("userId"), UserType: b.Int("userType"), ClientID: b.String("clientId")}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	total, rows, err := h.service.tokens.GetAccessTokenPage(c.Request.Context(), scope, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, web.MapPage(total, rows, accessTokenRespOf))
}

func (h *OAuth2TokenHandler) delete(c *gin.Context) {
	accessToken, err := web.RequestParam(c, "accessToken")
	if err != nil {
		web.Fail(c, err)
		return
	}
	h.logout(c, []string{accessToken})
}

func (h *OAuth2TokenHandler) deleteList(c *gin.Context) {
	accessTokens, err := web.ParamsOf(c).RequiredStringList("accessTokens")
	if err != nil {
		web.Fail(c, err)
		return
	}
	h.logout(c, accessTokens)
}

// logout 逐个按 logout(accessToken, LOGOUT_DELETE) 删除，前面的删除不因后面的失败回滚（同 Java，没有事务）。
func (h *OAuth2TokenHandler) logout(c *gin.Context, accessTokens []string) {
	scope, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	for _, accessToken := range accessTokens {
		if err := h.service.logout(c.Request.Context(), scope, clientOf(c), accessToken, enums.LoginLogTypeLogoutDelete); err != nil {
			web.Fail(c, err)
			return
		}
	}
	web.Success(c, true)
}
