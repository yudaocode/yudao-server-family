package permission

import (
	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/model"
)

// RoleSaveReqVO 管理后台 - 角色创建/更新 Request VO。
type RoleSaveReqVO struct {
	ID     *int64  `json:"id"`
	Name   *string `json:"name" validate:"notblank,length=0-30" msg:"notblank=角色名称不能为空;length=角色名称长度不能超过 30 个字符"`
	Code   *string `json:"code" validate:"notblank,length=0-100" msg:"notblank=角色标志不能为空;length=角色标志长度不能超过 100 个字符"`
	Sort   *int32  `json:"sort" validate:"required" msg:"required=显示顺序不能为空"`
	Status *int32  `json:"status" validate:"required,oneof=0 1" msg:"required=状态不能为空;oneof=状态必须是 [0, 1]"`
	Remark *string `json:"remark" validate:"omitnil,length=0-500" msg:"length=备注长度不能超过 500 个字符"`
}

// RolePageReqVO 管理后台 - 角色分页 Request VO（接口参数没有 @Valid）。
type RolePageReqVO struct {
	Page       web.PageParam
	Name       *string
	Code       *string
	Status     *int32
	CreateTime web.TimeRange
}

// RoleRespVO 管理后台 - 角色信息 Response VO。
type RoleRespVO struct {
	ID               web.Long    `json:"id"`
	Name             string      `json:"name"`
	Code             string      `json:"code"`
	Sort             int         `json:"sort"`
	Status           int         `json:"status"`
	Type             int         `json:"type"`
	Remark           *string     `json:"remark"`
	DataScope        int         `json:"dataScope"`
	DataScopeDeptIDs []*web.Long `json:"dataScopeDeptIds"`
	CreateTime       web.Time    `json:"createTime"`
}

// RoleRespOf RoleDO 转 RoleRespVO。
func RoleRespOf(row model.Role) RoleRespVO {
	return RoleRespVO{
		ID: web.Long(row.ID), Name: row.Name, Code: row.Code, Sort: row.Sort, Status: row.Status, Type: row.Type,
		Remark: row.Remark, DataScope: row.DataScope, DataScopeDeptIDs: web.NullableLongSet(row.DataScopeDeptIDs),
		CreateTime: web.Time(row.CreateTime),
	}
}

// RoleSimpleRespVO 管理后台 - 角色精简信息 Response VO。
type RoleSimpleRespVO struct {
	ID   web.Long `json:"id"`
	Name string   `json:"name"`
}

// MenuSaveVO 管理后台 - 菜单创建/修改 Request VO。
type MenuSaveVO struct {
	ID            *int64  `json:"id"`
	Name          *string `json:"name" validate:"notblank,length=0-50" msg:"notblank=菜单名称不能为空;length=菜单名称长度不能超过50个字符"`
	Permission    *string `json:"permission" validate:"omitnil,length=0-100" msg:"length=个数必须在0和100之间"`
	Type          *int32  `json:"type" validate:"required" msg:"required=菜单类型不能为空"`
	Sort          *int32  `json:"sort" validate:"required" msg:"required=显示顺序不能为空"`
	ParentID      *int64  `json:"parentId" validate:"required" msg:"required=父菜单 ID 不能为空"`
	Path          *string `json:"path" validate:"omitnil,length=0-200" msg:"length=路由地址不能超过200个字符"`
	Icon          *string `json:"icon"`
	Component     *string `json:"component" validate:"omitnil,length=0-200" msg:"length=组件路径不能超过255个字符"`
	ComponentName *string `json:"componentName"`
	Status        *int32  `json:"status" validate:"required" msg:"required=状态不能为空"`
	Visible       *bool   `json:"visible"`
	KeepAlive     *bool   `json:"keepAlive"`
	AlwaysShow    *bool   `json:"alwaysShow"`
}

// MenuRespVO 管理后台 - 菜单信息 Response VO。
type MenuRespVO struct {
	ID            web.Long `json:"id"`
	Name          string   `json:"name"`
	Permission    string   `json:"permission"`
	Type          int      `json:"type"`
	Sort          int      `json:"sort"`
	ParentID      web.Long `json:"parentId"`
	Path          *string  `json:"path"`
	Icon          *string  `json:"icon"`
	Component     *string  `json:"component"`
	ComponentName *string  `json:"componentName"`
	Status        int      `json:"status"`
	Visible       bool     `json:"visible"`
	KeepAlive     bool     `json:"keepAlive"`
	AlwaysShow    bool     `json:"alwaysShow"`
	CreateTime    web.Time `json:"createTime"`
}

// MenuRespOf MenuDO 转 MenuRespVO。
func MenuRespOf(row model.Menu) MenuRespVO {
	return MenuRespVO{
		ID: web.Long(row.ID), Name: row.Name, Permission: row.Permission, Type: row.Type, Sort: row.Sort,
		ParentID: web.Long(row.ParentID), Path: row.Path, Icon: row.Icon, Component: row.Component,
		ComponentName: row.ComponentName, Status: row.Status, Visible: bool(row.Visible), KeepAlive: bool(row.KeepAlive),
		AlwaysShow: bool(row.AlwaysShow), CreateTime: web.Time(row.CreateTime),
	}
}

// MenuSimpleRespVO 管理后台 - 菜单精简信息 Response VO。
type MenuSimpleRespVO struct {
	ID       web.Long `json:"id"`
	Name     string   `json:"name"`
	ParentID web.Long `json:"parentId"`
	Type     int      `json:"type"`
}

// PermissionAssignRoleMenuReqVO 管理后台 - 赋予角色菜单 Request VO；menuIds 缺省为空集合，显式 null 时为 nil；null 成员原位
// 保留，由租户菜单过滤决定去留（见 Service.AssignRoleMenuInTenant）。
type PermissionAssignRoleMenuReqVO struct {
	RoleID  *int64   `json:"roleId" validate:"required" msg:"required=角色编号不能为空"`
	MenuIDs []*int64 `json:"menuIds"`
}

// PermissionAssignRoleDataScopeReqVO 管理后台 - 赋予角色数据权限 Request VO；dataScopeDeptIds 的 null 成员原样保存
// （JacksonTypeHandler 写成 JSON null）。
type PermissionAssignRoleDataScopeReqVO struct {
	RoleID           *int64   `json:"roleId" validate:"required" msg:"required=角色编号不能为空"`
	DataScope        *int32   `json:"dataScope" validate:"required,oneof=1 2 3 4 5" msg:"required=数据范围不能为空;oneof=数据范围必须是 [1, 2, 3, 4, 5]"`
	DataScopeDeptIDs []*int64 `json:"dataScopeDeptIds"`
}

// PermissionAssignUserRoleReqVO 管理后台 - 赋予用户角色 Request VO。
type PermissionAssignUserRoleReqVO struct {
	UserID  *int64  `json:"userId" validate:"required" msg:"required=用户编号不能为空"`
	RoleIDs []int64 `json:"roleIds" nulls:"RoleIDsHasNull"`
	// RoleIDsHasNull roleIds 含 null 成员：Java 插入 role_id 为 NULL 的用户角色失败（系统异常）
	RoleIDsHasNull bool `json:"-"`
}
