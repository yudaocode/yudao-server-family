package auth

import (
	"strings"

	"yudao-server-family/go/internal/framework/web"
	"yudao-server-family/go/internal/system/social"
)

func init() {
	web.RegisterPattern("auth_username", `^[a-zA-Z0-9]{4,30}$`)
}

// AuthLoginReqVO 管理后台 - 账号密码登录 Request VO。校验注解与文案取自 Java AuthLoginReqVO（含父类
// CaptchaVerificationReqVO，captchaVerification 只在开启验证码时按 CodeEnableGroup 校验）。
type AuthLoginReqVO struct {
	CaptchaVerification *string `json:"captchaVerification"`
	Username            string  `json:"username" validate:"required,length=4-30,auth_username" msg:"required=登录账号不能为空;length=账号长度为 4-30 位;auth_username=账号格式为数字以及字母"`
	Password            string  `json:"password" validate:"required,length=4-16" msg:"required=密码不能为空;length=密码长度为 4-16 位"`
	SocialType          *int32  `json:"socialType" validate:"omitempty,oneof=10 20 30 31 32 34 40 50 60" msg:"oneof=必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"`
	SocialCode          *string `json:"socialCode"`
	SocialState         *string `json:"socialState"`
}

// Check 对应 Java @AssertTrue 的 isSocialCodeValid、isSocialState。
func (r *AuthLoginReqVO) Check() string {
	if r.SocialType != nil && (r.SocialCode == nil || *r.SocialCode == "") {
		return "授权码不能为空"
	}
	if r.SocialType != nil && (r.SocialState == nil || *r.SocialState == "") {
		return "授权 state 不能为空"
	}
	if !social.WithinAuthParamLen(r.SocialCode) {
		return social.AuthCodeTooLong
	}
	if !social.WithinAuthParamLen(r.SocialState) {
		return social.AuthStateTooLong
	}
	return ""
}

// AuthLoginRespVO 管理后台 - 登录 Response VO。
type AuthLoginRespVO struct {
	UserID       web.Long `json:"userId"`
	AccessToken  string   `json:"accessToken"`
	RefreshToken string   `json:"refreshToken"`
	ExpiresTime  web.Time `json:"expiresTime"`
}

// AuthPermissionInfoRespVO 管理后台 - 登录用户的权限信息 Response VO。
type AuthPermissionInfoRespVO struct {
	User        UserVO   `json:"user"`
	Roles       []string `json:"roles"`
	Permissions []string `json:"permissions"`
	Menus       []MenuVO `json:"menus"`
}

// UserVO 用户信息 VO。
type UserVO struct {
	ID       web.Long  `json:"id"`
	Nickname string    `json:"nickname"`
	Avatar   *string   `json:"avatar"`
	DeptID   *web.Long `json:"deptId"`
	Username string    `json:"username"`
	Email    *string   `json:"email"`
}

// MenuVO 登录用户的菜单信息 VO；没有子菜单时 children 为 null。
type MenuVO struct {
	ID            web.Long `json:"id"`
	ParentID      web.Long `json:"parentId"`
	Name          string   `json:"name"`
	Path          *string  `json:"path"`
	Component     *string  `json:"component"`
	ComponentName *string  `json:"componentName"`
	Icon          *string  `json:"icon"`
	Visible       bool     `json:"visible"`
	KeepAlive     bool     `json:"keepAlive"`
	AlwaysShow    bool     `json:"alwaysShow"`
	Children      []MenuVO `json:"children"`
}

// isBlank Hutool StrUtil.isBlank。
func isBlank(value string) bool {
	return strings.TrimSpace(value) == ""
}
