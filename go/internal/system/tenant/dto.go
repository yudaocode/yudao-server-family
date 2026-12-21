package tenant

import (
	"time"

	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// websitePattern TenantController#getTenantByWebsite 的 @Pattern。
const websitePattern = "tenant_website"

func init() {
	web.RegisterPattern(websitePattern, `^[a-zA-Z0-9.-]+(:\d{1,5})?$`)
}

// AppTenantRespVO 用户 App - 租户 Response VO。
type AppTenantRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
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

func init() {
	web.RegisterPattern("tenant_username", `^[a-zA-Z0-9]{4,30}$`)
}

// TenantRespOf TenantDO 转 TenantRespVO（管理接口填全部字段）。
func TenantRespOf(row model.Tenant) TenantRespVO {
	status, accountCount := row.Status, row.AccountCount
	packageID := web.Long(row.PackageID)
	expire, created := web.Time(row.ExpireTime), web.Time(row.CreateTime)
	contactName := row.ContactName
	return TenantRespVO{
		ID: web.Long(row.ID), Name: row.Name, ContactName: &contactName, ContactMobile: row.ContactMobile,
		Status: &status, Websites: row.Websites, PackageID: &packageID, ExpireTime: &expire,
		AccountCount: &accountCount, CreateTime: &created,
	}
}

// TenantSaveReqVO 管理后台 - 租户创建/修改 Request VO。
type TenantSaveReqVO struct {
	ID            *int64  `json:"id"`
	Name          *string `json:"name" validate:"required" msg:"required=租户名不能为空"`
	ContactName   *string `json:"contactName" validate:"required" msg:"required=联系人不能为空"`
	ContactMobile *string `json:"contactMobile"`
	Status        *int32  `json:"status" validate:"required" msg:"required=租户状态"`
	// Websites null 成员原位保留：查重时跳过，写库时 CollUtil.join 写成文本 null（见 websitesText）
	Websites     []*string  `json:"websites"`
	PackageID    *int64     `json:"packageId" validate:"required" msg:"required=租户套餐编号不能为空"`
	ExpireTime   *time.Time `json:"expireTime" validate:"required" msg:"required=过期时间不能为空"`
	AccountCount *int32     `json:"accountCount" validate:"required" msg:"required=账号数量不能为空"`
	Username     *string    `json:"username" validate:"omitnil,tenant_username,length=4-30" msg:"tenant_username=用户账号由 数字、字母 组成;length=用户账号长度为 4-30 个字符"`
	Password     *string    `json:"password" validate:"omitnil,length=4-16" msg:"length=密码长度为 4-16 位"`
}

// Check 对应 Java @AssertTrue isUsernameValid：创建时账号、密码都不能为空。
func (r *TenantSaveReqVO) Check() string {
	if r.ID == nil && (r.Username == nil || *r.Username == "" || r.Password == nil || *r.Password == "") {
		return "用户账号、密码不能为空"
	}
	return ""
}

// TenantPageReqVO 管理后台 - 租户分页 Request VO（@Valid）。
type TenantPageReqVO struct {
	Page          web.PageParam
	Name          *string
	ContactName   *string
	ContactMobile *string
	Status        *int32
	CreateTime    web.TimeRange
}

// TenantPackageSaveReqVO 管理后台 - 租户套餐创建/修改 Request VO。
type TenantPackageSaveReqVO struct {
	ID     *int64  `json:"id"`
	Name   *string `json:"name" validate:"notempty" msg:"notempty=套餐名不能为空"`
	Status *int32  `json:"status" validate:"required,oneof=0 1" msg:"required=状态不能为空;oneof=状态必须是 [0, 1]"`
	Remark *string `json:"remark"`
	// MenuIDs null 成员原样保存（JacksonTypeHandler 写成 JSON null）
	MenuIDs []*int64 `json:"menuIds" validate:"required" msg:"required=关联的菜单编号不能为空"`
}

// TenantPackagePageReqVO 管理后台 - 租户套餐分页 Request VO（@Valid）。
type TenantPackagePageReqVO struct {
	Page       web.PageParam
	Name       *string
	Status     *int32
	Remark     *string
	CreateTime web.TimeRange
}

// TenantPackageRespVO 管理后台 - 租户套餐 Response VO。
type TenantPackageRespVO struct {
	ID         web.Long    `json:"id"`
	Name       string      `json:"name"`
	Status     int         `json:"status"`
	Remark     *string     `json:"remark"`
	MenuIDs    []*web.Long `json:"menuIds"`
	CreateTime web.Time    `json:"createTime"`
}

// PackageRespOf TenantPackageDO 转 TenantPackageRespVO。
func PackageRespOf(row model.TenantPackage) TenantPackageRespVO {
	return TenantPackageRespVO{
		ID: web.Long(row.ID), Name: row.Name, Status: row.Status, Remark: row.Remark,
		MenuIDs: web.NullableLongSet(row.MenuIDs), CreateTime: web.Time(row.CreateTime),
	}
}

// TenantPackageSimpleRespVO 管理后台 - 租户套餐精简 Response VO。
type TenantPackageSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
}
