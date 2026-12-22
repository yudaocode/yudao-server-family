// Package ip 地区与 IP（Java module-system 的 controller/admin/ip/AreaController），数据来自 framework/ip。
package ip

import (
	"errors"
	"net/http"

	"github.com/gin-gonic/gin"

	frameworkip "yudao-server-family/go/internal/framework/ip"
	"yudao-server-family/go/internal/framework/web"
)

// unknownArea IP 查到的地区编号不在 area.csv 里时的返回值。
const unknownArea = "未知"

// Handler 管理后台 - 地区。
type Handler struct{}

// NewHandler 创建处理器。
func NewHandler() *Handler {
	return &Handler{}
}

// Register 登记路由（只要求登录）。
func (h *Handler) Register(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/area/tree", web.Authenticated, h.getAreaTree, web.Result[[]AreaNodeRespVO]())
	routes.Handle(http.MethodGet, "/system/area/get-by-ip", web.Authenticated, h.getAreaByIP, web.QueryParam("ip", "string", true), web.Result[string]())
}

// RegisterApp 登记 /app-api 下的地区树（AppAreaController#getAreaTree）：@PermitAll 免登录，但仍过 TenantSecurityWebFilter
// （未传租户 400）；管理员令牌在 /app-api 下用户类型不符，由认证中间件返回 403。AppAreaNodeRespVO 与管理端的字段相同。
func (h *Handler) RegisterApp(routes web.RouteGroup) {
	routes.Handle(http.MethodGet, "/system/area/tree", web.PermitAll, h.getAreaTree, web.Result[[]AreaNodeRespVO]())
}

// AreaNodeRespVO 管理后台 - 地区节点 Response VO：叶子节点的 children 是空数组。
type AreaNodeRespVO struct {
	ID       int32            `json:"id"`
	Name     string           `json:"name"`
	Children []AreaNodeRespVO `json:"children"`
}

func toNodes(areas []*frameworkip.Area) []AreaNodeRespVO {
	nodes := make([]AreaNodeRespVO, 0, len(areas))
	for _, area := range areas {
		nodes = append(nodes, AreaNodeRespVO{ID: area.ID, Name: area.Name, Children: toNodes(area.Children)})
	}
	return nodes
}

// getAreaTree 中国的下级地区树。
func (h *Handler) getAreaTree(c *gin.Context) {
	china := frameworkip.GetArea(frameworkip.IDChina)
	if china == nil {
		web.Fail(c, errors.New("获取不到中国"))
		return
	}
	web.Success(c, toNodes(china.Children))
}

// getAreaByIP IP 对应的地区名。IP 不合法时 Java 由 ip2region 抛异常，落入系统异常。
func (h *Handler) getAreaByIP(c *gin.Context) {
	ip, err := web.ParamsOf(c).RequiredString("ip")
	if err != nil {
		web.Fail(c, err)
		return
	}
	id, err := frameworkip.GetAreaID(ip)
	if err != nil {
		web.Fail(c, err)
		return
	}
	name, ok := frameworkip.Format(id)
	if !ok {
		name = unknownArea
	}
	web.Success(c, name)
}
