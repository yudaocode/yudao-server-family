// Package model 是 system 模块共用的表结构，字段与仓库根 sql/ 的表一一对应，只映射用到的列。
//
// 逻辑删除列 deleted 不映射：查询统一经 framework/db.NotDeleted，删除经 framework/db.MarkDeleted。
package model

import (
	"time"

	"yudao-server-family/go/internal/framework/db"
)

// 表名。带 tenant_id 的表访问时必须经 framework/tenant 的作用域。
const (
	TableTenant             = "system_tenant"               // 无 tenant_id
	TableUsers              = "system_users"                // 带 tenant_id
	TableRole               = "system_role"                 // 带 tenant_id
	TableUserRole           = "system_user_role"            // 带 tenant_id
	TableRoleMenu           = "system_role_menu"            // 带 tenant_id
	TableMenu               = "system_menu"                 // 无 tenant_id
	TableOAuth2Client       = "system_oauth2_client"        // 无 tenant_id
	TableOAuth2AccessToken  = "system_oauth2_access_token"  // 带 tenant_id
	TableOAuth2RefreshToken = "system_oauth2_refresh_token" // 带 tenant_id
	TableLoginLog           = "system_login_log"            // 带 tenant_id
)

// Tenant system_tenant，对应 Java TenantDO（@TenantIgnore）。
type Tenant struct {
	ID            int64     `gorm:"column:id;primaryKey"`
	Name          string    `gorm:"column:name"`
	ContactUserID *int64    `gorm:"column:contact_user_id"`
	ContactName   string    `gorm:"column:contact_name"`
	ContactMobile *string   `gorm:"column:contact_mobile"`
	Status        int       `gorm:"column:status"`
	Websites      *string   `gorm:"column:websites"`
	PackageID     int64     `gorm:"column:package_id"`
	ExpireTime    time.Time `gorm:"column:expire_time"`
	AccountCount  int       `gorm:"column:account_count"`
	CreateTime    time.Time `gorm:"column:create_time"`
}

// AdminUser system_users，对应 Java AdminUserDO。
type AdminUser struct {
	ID         int64      `gorm:"column:id;primaryKey"`
	Username   string     `gorm:"column:username"`
	Password   string     `gorm:"column:password"`
	Nickname   string     `gorm:"column:nickname"`
	DeptID     *int64     `gorm:"column:dept_id"`
	Email      *string    `gorm:"column:email"`
	Mobile     *string    `gorm:"column:mobile"`
	Avatar     *string    `gorm:"column:avatar"`
	Status     int        `gorm:"column:status"`
	LoginIP    *string    `gorm:"column:login_ip"`
	LoginDate  *time.Time `gorm:"column:login_date"`
	TenantID   int64      `gorm:"column:tenant_id"`
	CreateTime time.Time  `gorm:"column:create_time"`
}

// Role system_role，对应 Java RoleDO。
type Role struct {
	ID       int64  `gorm:"column:id;primaryKey"`
	Name     string `gorm:"column:name"`
	Code     string `gorm:"column:code"`
	Sort     int    `gorm:"column:sort"`
	Status   int    `gorm:"column:status"`
	Type     int    `gorm:"column:type"`
	TenantID int64  `gorm:"column:tenant_id"`
}

// UserRole system_user_role，对应 Java UserRoleDO。
type UserRole struct {
	ID       int64 `gorm:"column:id;primaryKey"`
	UserID   int64 `gorm:"column:user_id"`
	RoleID   int64 `gorm:"column:role_id"`
	TenantID int64 `gorm:"column:tenant_id"`
}

// RoleMenu system_role_menu，对应 Java RoleMenuDO。
type RoleMenu struct {
	ID       int64 `gorm:"column:id;primaryKey"`
	RoleID   int64 `gorm:"column:role_id"`
	MenuID   int64 `gorm:"column:menu_id"`
	TenantID int64 `gorm:"column:tenant_id"`
}

// Menu system_menu，对应 Java MenuDO（@TenantIgnore）。
type Menu struct {
	ID            int64   `gorm:"column:id;primaryKey"`
	Name          string  `gorm:"column:name"`
	Permission    string  `gorm:"column:permission"`
	Type          int     `gorm:"column:type"`
	Sort          int     `gorm:"column:sort"`
	ParentID      int64   `gorm:"column:parent_id"`
	Path          *string `gorm:"column:path"`
	Icon          *string `gorm:"column:icon"`
	Component     *string `gorm:"column:component"`
	ComponentName *string `gorm:"column:component_name"`
	Status        int     `gorm:"column:status"`
	Visible       db.Bit  `gorm:"column:visible"`
	KeepAlive     db.Bit  `gorm:"column:keep_alive"`
	AlwaysShow    db.Bit  `gorm:"column:always_show"`
}

// OAuth2Client system_oauth2_client，对应 Java OAuth2ClientDO（无租户）。
type OAuth2Client struct {
	ID                          int64  `gorm:"column:id;primaryKey"`
	ClientID                    string `gorm:"column:client_id"`
	Status                      int    `gorm:"column:status"`
	AccessTokenValiditySeconds  int    `gorm:"column:access_token_validity_seconds"`
	RefreshTokenValiditySeconds int    `gorm:"column:refresh_token_validity_seconds"`
}

// OAuth2AccessToken system_oauth2_access_token，对应 Java OAuth2AccessTokenDO。
type OAuth2AccessToken struct {
	ID           int64     `gorm:"column:id;primaryKey"`
	UserID       int64     `gorm:"column:user_id"`
	UserType     int       `gorm:"column:user_type"`
	UserInfo     string    `gorm:"column:user_info"`
	AccessToken  string    `gorm:"column:access_token"`
	RefreshToken string    `gorm:"column:refresh_token"`
	ClientID     string    `gorm:"column:client_id"`
	Scopes       *string   `gorm:"column:scopes"`
	ExpiresTime  time.Time `gorm:"column:expires_time"`
	CreateTime   time.Time `gorm:"column:create_time"`
	UpdateTime   time.Time `gorm:"column:update_time"`
	TenantID     int64     `gorm:"column:tenant_id"`
}

// OAuth2RefreshToken system_oauth2_refresh_token，对应 Java OAuth2RefreshTokenDO。
type OAuth2RefreshToken struct {
	ID           int64     `gorm:"column:id;primaryKey"`
	UserID       int64     `gorm:"column:user_id"`
	RefreshToken string    `gorm:"column:refresh_token"`
	UserType     int       `gorm:"column:user_type"`
	ClientID     string    `gorm:"column:client_id"`
	Scopes       *string   `gorm:"column:scopes"`
	ExpiresTime  time.Time `gorm:"column:expires_time"`
	CreateTime   time.Time `gorm:"column:create_time"`
	UpdateTime   time.Time `gorm:"column:update_time"`
	TenantID     int64     `gorm:"column:tenant_id"`
}

// LoginLog system_login_log，对应 Java LoginLogDO。
type LoginLog struct {
	ID         int64     `gorm:"column:id;primaryKey"`
	LogType    int64     `gorm:"column:log_type"`
	TraceID    string    `gorm:"column:trace_id"`
	UserID     int64     `gorm:"column:user_id"`
	UserType   int       `gorm:"column:user_type"`
	Username   string    `gorm:"column:username"`
	Result     int       `gorm:"column:result"`
	UserIP     string    `gorm:"column:user_ip"`
	UserAgent  string    `gorm:"column:user_agent"`
	Creator    *string   `gorm:"column:creator"`
	CreateTime time.Time `gorm:"column:create_time"`
	Updater    *string   `gorm:"column:updater"`
	UpdateTime time.Time `gorm:"column:update_time"`
	TenantID   int64     `gorm:"column:tenant_id"`
}

// RequiredColumns 启动时只读检查的表和列（本阶段用到的）。
func RequiredColumns() map[string][]string {
	common := []string{"creator", "create_time", "updater", "update_time", "deleted"}
	with := func(columns ...string) []string { return append(columns, common...) }
	return map[string][]string{
		TableTenant:             with("id", "name", "contact_user_id", "contact_name", "contact_mobile", "status", "websites", "package_id", "expire_time", "account_count"),
		TableUsers:              with("id", "username", "password", "nickname", "dept_id", "email", "mobile", "avatar", "status", "login_ip", "login_date", "tenant_id"),
		TableRole:               with("id", "name", "code", "sort", "status", "type", "tenant_id"),
		TableUserRole:           with("id", "user_id", "role_id", "tenant_id"),
		TableRoleMenu:           with("id", "role_id", "menu_id", "tenant_id"),
		TableMenu:               with("id", "name", "permission", "type", "sort", "parent_id", "path", "icon", "component", "component_name", "status", "visible", "keep_alive", "always_show"),
		TableOAuth2Client:       with("id", "client_id", "status", "access_token_validity_seconds", "refresh_token_validity_seconds"),
		TableOAuth2AccessToken:  with("id", "user_id", "user_type", "user_info", "access_token", "refresh_token", "client_id", "scopes", "expires_time", "tenant_id"),
		TableOAuth2RefreshToken: with("id", "user_id", "refresh_token", "user_type", "client_id", "scopes", "expires_time", "tenant_id"),
		TableLoginLog:           with("id", "log_type", "trace_id", "user_id", "user_type", "username", "result", "user_ip", "user_agent", "tenant_id"),
	}
}
