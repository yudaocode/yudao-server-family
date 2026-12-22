package user

import (
	"net/http"
	"strings"

	"github.com/gin-gonic/gin"

	commonenums "yudao-server-family/go/internal/framework/common/enums"
	"yudao-server-family/go/internal/framework/common/util/str"
	"yudao-server-family/go/internal/framework/excel"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
	"yudao-server-family/go/internal/system/model"
)

// Handler 管理后台 - 用户、用户个人中心。
type Handler struct {
	service *Service
}

// NewHandler 构造用户 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/user/export-excel", web.RequirePermission("system:user:export"), h.export,
		web.PageParams(),
		web.QueryParam("username", "string", false),
		web.QueryParam("mobile", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.QueryParam("deptId", "integer", false),
		web.QueryParam("roleId", "integer", false),
		excel.Download())
	routes.Handle(http.MethodGet, "/system/user/get-import-template", web.Authenticated, h.importTemplate, excel.Download())
	routes.Handle(http.MethodPost, "/system/user/import", web.RequirePermission("system:user:import"), h.importExcel,
		web.FileUpload("updateSupport", "boolean"),
		web.QueryParam("updateSupport", "boolean", false),
		web.Result[UserImportRespVO]())
	routes.Handle(http.MethodPost, "/system/user/create", web.RequirePermission("system:user:create"), h.create, web.JSONBody[UserSaveReqVO](), web.Result[web.Long]())
	routes.Handle(http.MethodPut, "/system/user/update", web.RequirePermission("system:user:update"), h.update, web.JSONBody[UserSaveReqVO](), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/user/delete", web.RequirePermission("system:user:delete"), h.delete, web.QueryParam("id", "integer", true), web.Result[bool]())
	routes.Handle(http.MethodDelete, "/system/user/delete-list", web.RequirePermission("system:user:delete"), h.deleteList, web.QueryParam("ids", "[]integer", true), web.Result[bool]())
	routes.Handle(http.MethodPut, "/system/user/update-password", web.RequirePermission("system:user:update-password"), h.updatePassword, web.JSONBody[UserUpdatePasswordReqVO](), web.Result[bool]())
	routes.Handle(http.MethodPut, "/system/user/update-status", web.RequirePermission("system:user:update"), h.updateStatus, web.JSONBody[UserUpdateStatusReqVO](), web.Result[bool]())
	routes.Handle(http.MethodGet, "/system/user/page", web.RequirePermission("system:user:query"), h.page,
		web.PageParams(),
		web.QueryParam("username", "string", false),
		web.QueryParam("mobile", "string", false),
		web.QueryParam("status", "integer", false),
		web.QueryParam("createTime", "[]string", false),
		web.QueryParam("deptId", "integer", false),
		web.QueryParam("roleId", "integer", false),
		web.Result[web.PageResult[UserRespVO]]())
	routes.Handle(http.MethodGet, "/system/user/list", web.RequirePermission("system:user:query"), h.list, web.QueryParam("ids", "[]integer", true), web.Result[[]UserRespVO]())
	routes.Handle(http.MethodGet, "/system/user/list-all-simple", web.Authenticated, h.simpleList, web.QueryParam("deptId", "integer", false), web.Result[[]UserSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/user/simple-list", web.Authenticated, h.simpleList, web.QueryParam("deptId", "integer", false), web.Result[[]UserSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/user/get", web.RequirePermission("system:user:query"), h.get, web.QueryParam("id", "integer", true), web.Result[UserRespVO]())
	routes.Handle(http.MethodGet, "/system/user/get-simple", web.Authenticated, h.getSimple, web.QueryParam("id", "integer", true), web.Result[UserSimpleRespVO]())
	routes.Handle(http.MethodGet, "/system/user/list-by-nickname", web.Authenticated, h.listByNickname, web.QueryParam("nickname", "string", true), web.Result[[]UserSimpleRespVO]())

	routes.Handle(http.MethodGet, "/system/user/profile/get", web.Authenticated, h.getProfile, web.Result[UserProfileRespVO]())
	routes.Handle(http.MethodPut, "/system/user/profile/update", web.Authenticated, h.updateProfile, web.JSONBody[UserProfileUpdateReqVO](), web.Result[bool]())
	routes.Handle(http.MethodPut, "/system/user/profile/update-password", web.Authenticated, h.updateProfilePassword, web.JSONBody[UserProfileUpdatePasswordReqVO](), web.Result[bool]())
}

func (h *Handler) create(c *gin.Context) {
	req, err := web.Bind[UserSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := h.service.CreateUserWithLog(c.Request.Context(), web.OperateRequest(c), ts, ds, req)
	web.Respond(c, web.Long(id), err)
}

func (h *Handler) update(c *gin.Context) {
	req, err := web.Bind[UserSaveReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateUser(c.Request.Context(), web.OperateRequest(c), ts, ds, req))
}

func (h *Handler) delete(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteUser(c.Request.Context(), web.OperateRequest(c), ts, ds, id))
}

func (h *Handler) deleteList(c *gin.Context) {
	ids, err := web.IDs(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.DeleteUserList(c.Request.Context(), web.Operator(c), ts, ds, ids))
}

func (h *Handler) updatePassword(c *gin.Context) {
	req, err := web.Bind[UserUpdatePasswordReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateUserPassword(c.Request.Context(), web.OperateRequest(c), ts, ds, *req.ID, *req.Password))
}

func (h *Handler) updateStatus(c *gin.Context) {
	req, err := web.Bind[UserUpdateStatusReqVO](c)
	if err == nil {
		// @InDict(type = common_status) 在 Bean Validation 阶段查字典
		err = h.service.deps.Dicts.ValidateInDict(c.Request.Context(), enums.DictTypeCommonStatus, req.Status, "")
	}
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateUserStatus(c.Request.Context(), web.Operator(c), ts, ds, *req.ID, *req.Status))
}

// bindPage 绑定 UserPageReqVO（分页 @Valid、导出 @Validated）。
func bindPage(c *gin.Context) (*UserPageReqVO, error) {
	b := web.BindQuery(c)
	req := &UserPageReqVO{
		Page: b.Page(true), Username: b.String("username"), Mobile: b.String("mobile"), Status: b.Int("status"),
		CreateTime: b.TimeRange("createTime", web.SchemaThenFormat), DeptID: b.Long("deptId"), RoleID: b.Long("roleId"),
	}
	return req, b.Err()
}

func (h *Handler) page(c *gin.Context) {
	req, err := bindPage(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	total, rows, err := h.service.GetUserPage(ctx, ts, ds, req)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if len(rows) == 0 {
		web.Success(c, web.PageResult[UserRespVO]{List: []UserRespVO{}, Total: web.Long(total)})
		return
	}
	depts, err := h.service.DeptMap(ctx, ts, ds, rows)
	web.Respond(c, web.MapPage(total, rows, func(row model.AdminUser) UserRespVO { return RespOf(row, depts) }), err)
}

func (h *Handler) list(c *gin.Context) {
	ids, err := web.IDs(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	rows, err := h.service.GetUserList(ctx, ts, ds, ids.Values) // null 成员按 IN (NULL) 匹配不到行
	if err != nil || len(rows) == 0 {
		web.Respond(c, []UserRespVO{}, err)
		return
	}
	depts, err := h.service.DeptMap(ctx, ts, ds, rows)
	web.Respond(c, web.MapList(rows, func(row model.AdminUser) UserRespVO { return RespOf(row, depts) }), err)
}

func (h *Handler) simpleList(c *gin.Context) {
	deptID, err := web.ParamsOf(c).OptionalLong("deptId")
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	rows, err := h.service.GetUserListByStatus(ctx, ts, ds, commonenums.StatusEnable, deptID)
	if err != nil {
		web.Fail(c, err)
		return
	}
	depts, err := h.service.DeptMap(ctx, ts, ds, rows)
	web.Respond(c, web.MapList(rows, func(row model.AdminUser) UserSimpleRespVO { return SimpleOf(row, depts) }), err)
}

func (h *Handler) get(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	row, err := h.service.GetUserScoped(ctx, ts, ds, id)
	if err != nil || row == nil {
		web.Respond[*UserRespVO](c, nil, err)
		return
	}
	depts, err := h.service.DeptMap(ctx, ts, ds, []model.AdminUser{*row})
	resp := RespOf(*row, depts)
	web.Respond(c, &resp, err)
}

func (h *Handler) getSimple(c *gin.Context) {
	id, err := web.ID(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ctx := c.Request.Context()
	row, err := h.service.GetUserScoped(ctx, ts, ds, id)
	if err != nil || row == nil {
		web.Respond[*UserSimpleRespVO](c, nil, err)
		return
	}
	depts, err := h.service.DeptMap(ctx, ts, ds, []model.AdminUser{*row})
	resp := SimpleOf(*row, depts)
	web.Respond(c, &resp, err)
}

// listByNickname 按昵称模糊搜索用户精简信息。
func (h *Handler) listByNickname(c *gin.Context) {
	nickname, err := web.RequestParam(c, "nickname")
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	keyword, ok := nicknameKeyword(nickname)
	if !ok {
		web.Success(c, []UserSimpleRespVO{})
		return
	}
	ctx := c.Request.Context()
	rows, err := h.service.GetUserListByNickname(ctx, ts, ds, keyword)
	if err != nil {
		web.Fail(c, err)
		return
	}
	depts, err := h.service.DeptMap(ctx, ts, ds, rows)
	web.Respond(c, web.MapList(rows, func(row model.AdminUser) UserSimpleRespVO { return SimpleOf(row, depts) }), err)
}

// nicknameKeyword 判空用 StrUtil.isBlank，非空关键词只按 String.trim 去除首尾不大于 U+0020 的字符。
func nicknameKeyword(nickname string) (string, bool) {
	if str.IsBlank(nickname) {
		return "", false
	}
	return strings.TrimFunc(nickname, func(r rune) bool { return r <= ' ' }), true
}

func (h *Handler) getProfile(c *gin.Context) {
	ts, err := web.TenantScope(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	resp, err := h.service.GetUserProfile(c.Request.Context(), ts, web.LoginUser(c).ID)
	web.Respond(c, resp, err)
}

func (h *Handler) updateProfile(c *gin.Context) {
	req, err := web.Bind[UserProfileUpdateReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateUserProfile(c.Request.Context(), ts, ds, web.LoginUser(c).ID, req))
}

func (h *Handler) updateProfilePassword(c *gin.Context) {
	req, err := web.Bind[UserProfileUpdatePasswordReqVO](c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	ts, ds, err := web.Scopes(c)
	if err != nil {
		web.Fail(c, err)
		return
	}
	web.RespondTrue(c, h.service.UpdateUserProfilePassword(c.Request.Context(), ts, ds, web.LoginUser(c).ID, req))
}
