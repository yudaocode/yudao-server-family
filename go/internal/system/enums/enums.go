// Package enums 是 system 模块的错误码与枚举，对应 Java module/system/enums。
package enums

import "yudao-server-family/go/internal/framework/exception"

// 错误码，数值与文案与 Java ErrorCodeConstants 一致（只列出已用到的项）。
var (
	AuthLoginBadCredentials   = exception.ErrorCode{Code: 1_002_000_000, Msg: "登录失败，账号密码不正确"}
	AuthLoginUserDisabled     = exception.ErrorCode{Code: 1_002_000_001, Msg: "登录失败，账号被禁用"}
	AuthLoginCaptchaCodeError = exception.ErrorCode{Code: 1_002_000_004, Msg: "验证码不正确，原因：{}"}

	TenantNotExists = exception.ErrorCode{Code: 1_002_015_000, Msg: "租户不存在"}
	TenantDisable   = exception.ErrorCode{Code: 1_002_015_001, Msg: "名字为【{}】的租户已被禁用"}
	TenantExpire    = exception.ErrorCode{Code: 1_002_015_002, Msg: "名字为【{}】的租户已过期"}

	OAuth2ClientNotExists = exception.ErrorCode{Code: 1_002_020_000, Msg: "OAuth2 客户端不存在"}
	OAuth2ClientDisable   = exception.ErrorCode{Code: 1_002_020_002, Msg: "OAuth2 客户端已禁用"}
)

// CommonStatusEnum。
const (
	StatusEnable  = 0
	StatusDisable = 1
)

// LoginLogTypeEnum。
const (
	LoginLogTypeUsername = 100
	LoginLogTypeLogout   = 200
)

// LoginResultEnum。
const (
	LoginResultSuccess          = 0
	LoginResultBadCredentials   = 10
	LoginResultUserDisabled     = 20
	LoginResultCaptchaCodeError = 31
)

// MenuTypeEnum 与菜单根节点。
const (
	MenuTypeDir    = 1
	MenuTypeMenu   = 2
	MenuTypeButton = 3
	MenuIDRoot     = 0
)

// RoleCodeEnum.SUPER_ADMIN。
const RoleCodeSuperAdmin = "super_admin"

// OAuth2ClientConstants.CLIENT_ID_DEFAULT。
const OAuth2ClientIDDefault = "default"

// SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）。
var SocialTypeValues = []int{10, 20, 30, 31, 32, 34, 40, 50, 60}
