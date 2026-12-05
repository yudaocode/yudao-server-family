package tenant

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"yudao-server-family/go/internal/framework/exception"
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/enums"
)

// Handler 管理后台 - 租户（登录前用到的三个接口）。
type Handler struct {
	service *Service
}

// NewHandler 构造租户 handler。
func NewHandler(service *Service) *Handler {
	return &Handler{service: service}
}

// Register 登记路由。三个接口在 Java 上都是 @PermitAll + @TenantIgnore。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/tenant/get-id-by-name", web.PermitAllTenantIgnore, h.getTenantIDByName)
	routes.Handle(http.MethodGet, "/system/tenant/simple-list", web.PermitAllTenantIgnore, h.getTenantSimpleList)
	routes.Handle(http.MethodGet, "/system/tenant/get-by-website", web.PermitAllTenantIgnore, h.getTenantByWebsite)
}

// getTenantIDByName 使用租户名，获得租户编号。Java：TenantController#getTenantIdByName。
func (h *Handler) getTenantIDByName(c *gin.Context) {
	name, err := web.RequestParam(c, "name")
	if err != nil {
		web.Fail(c, err)
		return
	}
	tenant, err := h.service.GetTenantByName(c.Request.Context(), name)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if tenant == nil {
		web.Success[*web.Long](c, nil)
		return
	}
	id := web.Long(tenant.ID)
	web.Success(c, &id)
}

// getTenantSimpleList 获取开启状态的租户精简列表。Java：TenantController#getTenantSimpleList。
func (h *Handler) getTenantSimpleList(c *gin.Context) {
	tenants, err := h.service.GetTenantListByStatus(c.Request.Context(), enums.StatusEnable)
	if err != nil {
		web.Fail(c, err)
		return
	}
	list := make([]TenantRespVO, 0, len(tenants))
	for _, tenant := range tenants {
		list = append(list, TenantRespVO{ID: web.Long(tenant.ID), Name: tenant.Name})
	}
	web.Success(c, list)
}

// getTenantByWebsite 使用域名获得租户；不存在或已禁用时 data 为 null。Java：TenantController#getTenantByWebsite。
func (h *Handler) getTenantByWebsite(c *gin.Context) {
	website, err := web.RequestParam(c, "website")
	if err != nil {
		web.Fail(c, err)
		return
	}
	if !web.MatchPattern(websitePattern, website) {
		web.Fail(c, exception.InvalidParam("网站域名格式不正确"))
		return
	}
	tenant, err := h.service.GetTenantByWebsite(c.Request.Context(), website)
	if err != nil {
		web.Fail(c, err)
		return
	}
	if tenant == nil || tenant.Status == enums.StatusDisable {
		web.Success[*TenantRespVO](c, nil)
		return
	}
	web.Success(c, &TenantRespVO{ID: web.Long(tenant.ID), Name: tenant.Name})
}
