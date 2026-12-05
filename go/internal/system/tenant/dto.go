package tenant

import "yudao-server-family/go/internal/framework/web"

// websitePattern TenantController#getTenantByWebsite 的 @Pattern。
const websitePattern = "tenant_website"

func init() {
	web.RegisterPattern(websitePattern, `^[a-zA-Z0-9.-]+(:\d{1,5})?$`)
}

// TenantRespVO 管理后台 - 租户 Response VO，字段顺序与 Java 一致；登录前接口只填 id、name，其余为 null。
type TenantRespVO struct {
	ID            web.Long  `json:"id"`
	Name          string    `json:"name"`
	ContactName   *string   `json:"contactName"`
	ContactMobile *string   `json:"contactMobile"`
	Status        *int      `json:"status"`
	Websites      []string  `json:"websites"`
	PackageID     *web.Long `json:"packageId"`
	ExpireTime    *web.Time `json:"expireTime"`
	AccountCount  *int      `json:"accountCount"`
	CreateTime    *web.Time `json:"createTime"`
}
