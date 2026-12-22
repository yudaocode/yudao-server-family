package client

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/notify"
)

type OAuth2ClientSaveReqVO struct {
	ID                          *int64    `json:"id"`
	ClientID                    *string   `json:"clientId" validate:"required" msg:"required=客户端编号不能为空"`
	Secret                      *string   `json:"secret" validate:"required" msg:"required=客户端密钥不能为空"`
	Name                        *string   `json:"name" validate:"required" msg:"required=应用名不能为空"`
	Logo                        *string   `json:"logo" validate:"required,url" msg:"required=应用图标不能为空;url=应用图标的地址不正确"`
	Description                 *string   `json:"description"`
	Status                      *int32    `json:"status" validate:"required" msg:"required=状态不能为空"`
	AccessTokenValiditySeconds  *int32    `json:"accessTokenValiditySeconds" validate:"required" msg:"required=访问令牌的有效期不能为空"`
	RefreshTokenValiditySeconds *int32    `json:"refreshTokenValiditySeconds" validate:"required" msg:"required=刷新令牌的有效期不能为空"`
	RedirectURIs                []*string `json:"redirectUris" validate:"required,dive,notempty,url" msg:"required=可重定向的 URI 地址不能为空;notempty=重定向的 URI 不能为空;url=重定向的 URI 格式不正确"`
	AuthorizedGrantTypes        []*string `json:"authorizedGrantTypes" validate:"required" msg:"required=授权类型不能为空"`
	Scopes                      []*string `json:"scopes"`
	AutoApproveScopes           []*string `json:"autoApproveScopes"`
	Authorities                 []*string `json:"authorities"`
	ResourceIDs                 []*string `json:"resourceIds"`
	AdditionalInformation       *string   `json:"additionalInformation"`
}

// Check @AssertTrue isAdditionalInformationJson：StrUtil.isEmpty 或 JsonUtils.isJson（hutool JSONUtil.isTypeJSON）。
func (r *OAuth2ClientSaveReqVO) Check() string {
	if r.AdditionalInformation != nil && *r.AdditionalInformation != "" && !str.IsTypeJSON(*r.AdditionalInformation) {
		return "附加信息必须是 JSON 格式"
	}
	return ""
}

type OAuth2ClientPageReqVO struct {
	Page   web.PageParam
	Name   *string
	Status *int32
}

type OAuth2ClientRespVO struct {
	ID                          web.Long         `json:"id"`
	ClientID                    string           `json:"clientId"`
	Secret                      string           `json:"secret"`
	Name                        string           `json:"name"`
	Logo                        string           `json:"logo"`
	Description                 *string          `json:"description"`
	Status                      int              `json:"status"`
	AccessTokenValiditySeconds  int              `json:"accessTokenValiditySeconds"`
	RefreshTokenValiditySeconds int              `json:"refreshTokenValiditySeconds"`
	RedirectURIs                notify.ParamList `json:"redirectUris"`
	AuthorizedGrantTypes        notify.ParamList `json:"authorizedGrantTypes"`
	Scopes                      notify.ParamList `json:"scopes"`
	AutoApproveScopes           notify.ParamList `json:"autoApproveScopes"`
	Authorities                 notify.ParamList `json:"authorities"`
	ResourceIDs                 notify.ParamList `json:"resourceIds"`
	AdditionalInformation       *string          `json:"additionalInformation"`
	CreateTime                  web.Time         `json:"createTime"`
}

// RespOf OAuth2ClientDO 转 OAuth2ClientRespVO：列表列按 JacksonTypeHandler 读取，不是字符串数组时报错。
func RespOf(row model.OAuth2Client) (OAuth2ClientRespVO, error) {
	resp := OAuth2ClientRespVO{
		ID: web.Long(row.ID), ClientID: row.ClientID, Secret: row.Secret, Name: row.Name, Logo: row.Logo,
		Description: row.Description, Status: row.Status, AccessTokenValiditySeconds: row.AccessTokenValiditySeconds,
		RefreshTokenValiditySeconds: row.RefreshTokenValiditySeconds, AdditionalInformation: row.AdditionalInformation,
		CreateTime: web.Time(row.CreateTime),
	}
	for _, column := range []struct {
		text *string
		dst  *notify.ParamList
	}{
		{row.RedirectURIs, &resp.RedirectURIs}, {row.AuthorizedGrantTypes, &resp.AuthorizedGrantTypes},
		{row.Scopes, &resp.Scopes}, {row.AutoApproveScopes, &resp.AutoApproveScopes},
		{row.Authorities, &resp.Authorities}, {row.ResourceIDs, &resp.ResourceIDs},
	} {
		list, err := notify.DecodeParams(column.text)
		if err != nil {
			return OAuth2ClientRespVO{}, err
		}
		*column.dst = list
	}
	return resp, nil
}

// Handler 管理后台 - OAuth2 客户端（OAuth2ClientController）。
type Handler struct {
	service *Service
}

// NewHandler 构造 OAuth2 客户端 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/oauth2-client/create", web.RequirePermission("system:oauth2-client:create"), h.create, web.JSONBody[OAuth2ClientSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/oauth2-client/update", web.RequirePermission("system:oauth2-client:update"), h.update, web.JSONBody[OAuth2ClientSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/oauth2-client/delete", web.RequirePermission("system:oauth2-client:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/oauth2-client/delete-list", web.RequirePermission("system:oauth2-client:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/oauth2-client/get", web.RequirePermission("system:oauth2-client:query"), h.get, web.QueryParam("id", "integer", true), web.Result[OAuth2ClientRespVO]())
	routes.Handle(http.MethodGet, "/system/oauth2-client/page", web.RequirePermission("system:oauth2-client:query"), h.page,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[web.PageResult[OAuth2ClientRespVO]]())
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[OAuth2ClientSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateOAuth2Client(c.Request.Context(), web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[OAuth2ClientSaveReqVO](c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateOAuth2Client(c.Request.Context(), web.Operator(c), req))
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
	web.RespondTrue(c, h.service.DeleteOAuth2Client(c.Request.Context(), id, web.Operator(c)))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteOAuth2ClientList(c.Request.Context(), ids.Values, web.Operator(c))) // null 成员匹配不到行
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
	row, err := h.service.GetOAuth2Client(c.Request.Context(), id)
	if err != nil || row == nil {
		web.Respond[*OAuth2ClientRespVO](c, nil, err)
		return
	}
	resp, err := RespOf(*row)
	web.Respond(c, &resp, err)
}

func (h *Handler) page(c *gin.Context) {
	b := web.BindQuery(c)
	req := &OAuth2ClientPageReqVO{Page: b.Page(true), Name: b.String("name"), Status: b.Int("status")}
	err := b.Err()
	if err == nil {
		err = web.Authorize(c)
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetOAuth2ClientPage(c.Request.Context(), req)
	web.Respond(c, resp, err)
}
