package social

import (
	"net/http"
	"unicode/utf8"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/security"
	"yudao-server-family/go/internal/framework/tenant"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
	"yudao-server-family/go/internal/system/social/provider"
)

// 授权码与 state 在提交给平台前限制长度（Java 不限制；表里这两列是 varchar(256)）。
const (
	AuthParamMaxChars = 256
	AuthCodeTooLong   = "授权码长度不能超过 256 个字符"
	AuthStateTooLong  = "state 长度不能超过 256 个字符"
)

// WithinAuthParamLen 授权码、state 不超过 256 个字符（null 通过）。
func WithinAuthParamLen(value *string) bool {
	return value == nil || utf8.RuneCountInString(*value) <= AuthParamMaxChars
}

type SocialClientSaveReqVO struct {
	ID           *int64  `json:"id"`
	Name         *string `json:"name" validate:"required" msg:"required=应用名不能为空"`
	SocialType   *int32  `json:"socialType" validate:"required,oneof=10 20 30 31 32 34 40 50 60" msg:"required=社交平台的类型不能为空;oneof=必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"`
	UserType     *int32  `json:"userType" validate:"required,oneof=1 2" msg:"required=用户类型不能为空;oneof=必须在指定范围 [1, 2]"`
	ClientID     *string `json:"clientId" validate:"required" msg:"required=客户端编号不能为空"`
	ClientSecret *string `json:"clientSecret" validate:"required" msg:"required=客户端密钥不能为空"`
	AgentID      *string `json:"agentId"`
	PublicKey    *string `json:"publicKey"`
	Status       *int32  `json:"status" validate:"required,oneof=0 1" msg:"required=状态不能为空;oneof=必须在指定范围 [0, 1]"`
}

// Check @AssertTrue isAgentIdValid、isPublicKeyValid（StrUtil.isEmpty）。
func (r *SocialClientSaveReqVO) Check() string {
	empty := func(value *string) bool { return value == nil || *value == "" }
	if r.SocialType != nil && *r.SocialType == provider.SocialTypeWeChatEnterprise && empty(r.AgentID) {
		return "agentId 不能为空"
	}
	if r.SocialType != nil && *r.SocialType == provider.SocialTypeAlipayMini && empty(r.PublicKey) {
		return "publicKey 不能为空"
	}
	return ""
}

type SocialClientPageReqVO struct {
	Page       web.PageParam
	Name       *string
	SocialType *int32
	UserType   *int32
	ClientID   *string
	Status     *int32
}

// SocialClientRespVO 与 Java 一样返回密钥（编辑表单回显）。
type SocialClientRespVO struct {
	ID           web.Long `json:"id"`
	Name         string   `json:"name"`
	SocialType   int      `json:"socialType"`
	UserType     int      `json:"userType"`
	ClientID     string   `json:"clientId"`
	ClientSecret string   `json:"clientSecret"`
	AgentID      *string  `json:"agentId"`
	PublicKey    *string  `json:"publicKey"`
	Status       int      `json:"status"`
	CreateTime   web.Time `json:"createTime"`
}

// ClientRespOf SocialClientDO 转 SocialClientRespVO。
func ClientRespOf(row model.SocialClient) SocialClientRespVO {
	return SocialClientRespVO{
		ID: web.Long(row.ID), Name: row.Name, SocialType: row.SocialType, UserType: row.UserType, ClientID: row.ClientID,
		ClientSecret: row.ClientSecret, AgentID: row.AgentID, PublicKey: row.PublicKey, Status: row.Status,
		CreateTime: web.Time(row.CreateTime),
	}
}

type SocialUserBindReqVO struct {
	Type  *int32  `json:"type" validate:"required,oneof=10 20 30 31 32 34 40 50 60" msg:"required=社交平台的类型不能为空;oneof=必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"`
	Code  *string `json:"code" validate:"notempty" msg:"notempty=授权码不能为空"`
	State *string `json:"state" validate:"notempty" msg:"notempty=state 不能为空"`
}

// Check 授权码与 state 的长度（Go 额外的限制，见「社交登录的差异」）。
func (r *SocialUserBindReqVO) Check() string {
	if !WithinAuthParamLen(r.Code) {
		return AuthCodeTooLong
	}
	if !WithinAuthParamLen(r.State) {
		return AuthStateTooLong
	}
	return ""
}

// SocialUserUnbindReqVO 接口参数没有 @Valid，不校验。
type SocialUserUnbindReqVO struct {
	Type   *int32  `json:"type"`
	Openid *string `json:"openid"`
}

type SocialUserPageReqVO struct {
	Page       web.PageParam
	Type       *int32
	Nickname   *string
	Openid     *string
	CreateTime web.TimeRange
}

// SocialUserRespVO 绑定列表只填编号、类型、openid、昵称、头像，其余为 null（同 Java）。详情与分页不返回可复用的授权
// 材料：token、code、state 为 null，原始数据去掉凭据字段、不是合法 JSON 时为 null（库里可能有 Java 写入的完整令牌）。
type SocialUserRespVO struct {
	ID           web.Long  `json:"id"`
	Type         int       `json:"type"`
	Openid       string    `json:"openid"`
	Token        *string   `json:"token"`
	RawTokenInfo *string   `json:"rawTokenInfo"`
	Nickname     string    `json:"nickname"`
	Avatar       *string   `json:"avatar"`
	RawUserInfo  *string   `json:"rawUserInfo"`
	Code         *string   `json:"code"`
	State        *string   `json:"state"`
	CreateTime   *web.Time `json:"createTime"`
	UpdateTime   *web.Time `json:"updateTime"`
}

func scrubbed(text string) *string {
	value, ok := provider.ScrubJSON(text)
	if !ok {
		return nil
	}
	return &value
}

// UserRespOf SocialUserDO 转 SocialUserRespVO（详情、分页）。
func UserRespOf(row model.SocialUser) SocialUserRespVO {
	createTime, updateTime := web.Time(row.CreateTime), web.Time(row.UpdateTime)
	return SocialUserRespVO{
		ID: web.Long(row.ID), Type: row.Type, Openid: row.Openid, RawTokenInfo: scrubbed(row.RawTokenInfo),
		Nickname: row.Nickname, Avatar: row.Avatar, RawUserInfo: scrubbed(row.RawUserInfo),
		CreateTime: &createTime, UpdateTime: &updateTime,
	}
}

// briefRespOf get-bind-list 的精简信息。
func briefRespOf(row model.SocialUser) SocialUserRespVO {
	return SocialUserRespVO{ID: web.Long(row.ID), Type: row.Type, Openid: row.Openid, Nickname: row.Nickname, Avatar: row.Avatar}
}

// Handler 管理后台 - 社交客户端（SocialClientController）、社交用户（SocialUserController）。小程序订阅消息测试
// `send-subscribe-message` 不在首版范围。
type Handler struct {
	service *Service
}

// NewHandler 构造社交 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodPost, "/system/social-user/bind", web.Authenticated, h.bind, web.JSONBody[SocialUserBindReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/social-user/unbind", web.Authenticated, h.unbind, web.JSONBody[SocialUserUnbindReqVO](), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/social-user/get-bind-list", web.Authenticated, h.getBindList, web.Result[[]SocialUserRespVO]())
	routes.Handle(http.MethodGet, "/system/social-user/get", web.RequirePermission("system:social-user:query"), h.getUser, web.QueryParam("id", "integer", true), web.Result[SocialUserRespVO]())
	routes.Handle(http.MethodGet, "/system/social-user/page", web.RequirePermission("system:social-user:query"), h.userPage,
		web.PageParams(),
		web.QueryParam("type", "integer", false),
		web.QueryParam("nickname", "string", false),
		web.QueryParam("openid", "string", false),
		web.QueryParam("createTime", "[]string", false),
		web.Result[web.PageResult[SocialUserRespVO]]())
	routes.Handle(http.MethodPost, "/system/social-client/create", web.RequirePermission("system:social-client:create"), h.createClient, web.JSONBody[SocialClientSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/social-client/update", web.RequirePermission("system:social-client:update"), h.updateClient, web.JSONBody[SocialClientSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/social-client/delete", web.RequirePermission("system:social-client:delete"), h.deleteClient, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/social-client/delete-list", web.RequirePermission("system:social-client:delete"), h.deleteClientList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/social-client/get", web.RequirePermission("system:social-client:query"), h.getClient, web.QueryParam("id", "integer", true), web.Result[SocialClientRespVO]())
	routes.Handle(http.MethodGet, "/system/social-client/page", web.RequirePermission("system:social-client:query"), h.clientPage,
		web.PageParams(),
		web.QueryParam("name", "string", false),
		web.QueryParam("socialType", "integer", false),
		web.QueryParam("userType", "integer", false),
		web.QueryParam("clientId", "string", false),
		web.QueryParam("status", "integer", false),
		web.Result[web.PageResult[SocialClientRespVO]]())
}

// ownTenant 本人的绑定、解绑与绑定列表按登录用户自己的租户读写，不随 visit-tenant-id 切换（Java 这三个接口不在
// ignore-visit-urls 里，访问其它租户时会在目标租户写入或清理本人编号的绑定）。
func ownTenant(c *gin.Context) (tenant.Scope, *security.LoginUser, error) {
	ts, err := web.TenantScope(c)
	if err != nil {
		return ts, nil, err
	}
	user := web.LoginUser(c)
	if ts.IsIgnore() {
		return ts, user, nil
	}
	return tenant.Of(user.TenantID), user, nil
}

func (h *Handler) bind(c *gin.Context) {
	req, err := web.Bind[SocialUserBindReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, user, err := ownTenant(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	_, err = h.service.BindSocialUser(c.Request.Context(), ts, user.ID, enums.UserTypeAdmin, *req.Type, *req.Code, *req.State,
		web.Operator(c), BindForProfile)
	web.RespondTrue(c, err)
}

func (h *Handler) unbind(c *gin.Context) {
	req, err := web.Bind[SocialUserUnbindReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, user, err := ownTenant(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UnbindSocialUser(c.Request.Context(), ts, user.ID, enums.UserTypeAdmin, req.Type, req.Openid))
}

func (h *Handler) getBindList(c *gin.Context) {
	ts, user, err := ownTenant(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	rows, err := h.service.GetSocialUserList(c.Request.Context(), ts, user.ID, enums.UserTypeAdmin)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.Success(c, web.MapList(rows, briefRespOf))
}

func (h *Handler) getUser(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetSocialUser(c.Request.Context(), ts, id)
	if err != nil || row == nil {
		web.Respond[*SocialUserRespVO](c, nil, err)
		return
	}
	resp := UserRespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) userPage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &SocialUserPageReqVO{Page: b.Page(true), Type: b.Int("type"), Nickname: b.String("nickname"), Openid: b.String("openid"),
		CreateTime: b.TimeRange("createTime", web.SchemaThenFormat)}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetSocialUserPage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
}

func (h *Handler) createClient(c *gin.Context) {
	req, err := web.Bind[SocialClientSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateSocialClient(c.Request.Context(), ts, web.Operator(c), req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) updateClient(c *gin.Context) {
	req, err := web.Bind[SocialClientSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateSocialClient(c.Request.Context(), ts, web.Operator(c), req))
}

func (h *Handler) deleteClient(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteSocialClient(c.Request.Context(), ts, id, web.Operator(c)))
}

func (h *Handler) deleteClientList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteSocialClientList(c.Request.Context(), ts, ids.Values, web.Operator(c)))
}

func (h *Handler) getClient(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	row, err := h.service.GetSocialClient(c.Request.Context(), ts, id)
	if err != nil || row == nil {
		web.Respond[*SocialClientRespVO](c, nil, err)
		return
	}
	resp := ClientRespOf(*row)
	web.Respond(c, &resp, nil)
}

func (h *Handler) clientPage(c *gin.Context) {
	b := web.BindQuery(c)
	req := &SocialClientPageReqVO{Page: b.Page(true), Name: b.String("name"), SocialType: b.Int("socialType"),
		UserType: b.Int("userType"), ClientID: b.String("clientId"), Status: b.Int("status")}
	if err := b.Err(); err != nil {
		web.Fail(c, err)
		return
	}
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetSocialClientPage(c.Request.Context(), ts, req)
	web.Respond(c, resp, err)
}
