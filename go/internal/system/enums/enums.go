// Package enums 是 system 模块的错误码与枚举，对应 Java module/system/enums。
package enums

import "yudao-server-family/go/internal/framework/common/exception"

// 错误码，数值与文案与 Java ErrorCodeConstants 一致（只列出已用到的项）。
var (
	AuthLoginBadCredentials      = exception.ErrorCode{Code: 1_002_000_000, Msg: "登录失败，账号密码不正确"}
	AuthLoginUserDisabled        = exception.ErrorCode{Code: 1_002_000_001, Msg: "登录失败，账号被禁用"}
	AuthLoginCaptchaCodeError    = exception.ErrorCode{Code: 1_002_000_004, Msg: "验证码不正确，原因：{}"}
	AuthThirdLoginNotBind        = exception.ErrorCode{Code: 1_002_000_005, Msg: "未绑定账号，需要进行绑定"}
	AuthMobileNotExists          = exception.ErrorCode{Code: 1_002_000_007, Msg: "手机号不存在"}
	AuthRegisterCaptchaCodeError = exception.ErrorCode{Code: 1_002_000_008, Msg: "验证码不正确，原因：{}"}
	AuthQrcodeInvalid            = exception.ErrorCode{Code: 1_002_000_009, Msg: "二维码已失效或领取凭证不正确，请重新扫码"}
	AuthQrcodeAlreadyConfirmed   = exception.ErrorCode{Code: 1_002_000_010, Msg: "二维码已被其他用户确认，请重新扫码"}

	MenuNameDuplicate          = exception.ErrorCode{Code: 1_002_001_000, Msg: "已经存在该名字的菜单"}
	MenuParentNotExists        = exception.ErrorCode{Code: 1_002_001_001, Msg: "父菜单不存在"}
	MenuParentError            = exception.ErrorCode{Code: 1_002_001_002, Msg: "不能设置自己为父菜单"}
	MenuNotExists              = exception.ErrorCode{Code: 1_002_001_003, Msg: "菜单不存在"}
	MenuExistsChildren         = exception.ErrorCode{Code: 1_002_001_004, Msg: "存在子菜单，无法删除"}
	MenuParentNotDirOrMenu     = exception.ErrorCode{Code: 1_002_001_005, Msg: "父菜单的类型必须是目录或者菜单"}
	MenuComponentNameDuplicate = exception.ErrorCode{Code: 1_002_001_006, Msg: "已经存在该组件名的菜单"}

	RoleNotExists                  = exception.ErrorCode{Code: 1_002_002_000, Msg: "角色不存在"}
	RoleNameDuplicate              = exception.ErrorCode{Code: 1_002_002_001, Msg: "已经存在名为【{}】的角色"}
	RoleCodeDuplicate              = exception.ErrorCode{Code: 1_002_002_002, Msg: "已经存在标识为【{}】的角色"}
	RoleCanNotUpdateSystemTypeRole = exception.ErrorCode{Code: 1_002_002_003, Msg: "不能操作类型为系统内置的角色"}
	RoleIsDisable                  = exception.ErrorCode{Code: 1_002_002_004, Msg: "名字为【{}】的角色已被禁用"}
	RoleAdminCodeError             = exception.ErrorCode{Code: 1_002_002_005, Msg: "标识【{}】不能使用"}

	UserUsernameExists       = exception.ErrorCode{Code: 1_002_003_000, Msg: "用户账号已经存在"}
	UserMobileExists         = exception.ErrorCode{Code: 1_002_003_001, Msg: "手机号已经存在"}
	UserEmailExists          = exception.ErrorCode{Code: 1_002_003_002, Msg: "邮箱已经存在"}
	UserNotExists            = exception.ErrorCode{Code: 1_002_003_003, Msg: "用户不存在"}
	UserImportListIsEmpty    = exception.ErrorCode{Code: 1_002_003_004, Msg: "导入用户数据不能为空！"}
	UserPasswordFailed       = exception.ErrorCode{Code: 1_002_003_005, Msg: "用户密码校验失败"}
	UserIsDisable            = exception.ErrorCode{Code: 1_002_003_006, Msg: "名字为【{}】的用户已被禁用"}
	UserCountMax             = exception.ErrorCode{Code: 1_002_003_008, Msg: "创建用户失败，原因：超过租户最大租户配额({})！"}
	UserImportInitPassword   = exception.ErrorCode{Code: 1_002_003_009, Msg: "初始密码不能为空"}
	UserMobileNotExists      = exception.ErrorCode{Code: 1_002_003_010, Msg: "该手机号尚未注册"}
	UserRegisterDisabled     = exception.ErrorCode{Code: 1_002_003_011, Msg: "注册功能已关闭"}
	UserAdminNotAllowDisable = exception.ErrorCode{Code: 1_002_003_012, Msg: "超级管理员或租户管理员账号不能禁用"}
	UserAdminNotAllowDelete  = exception.ErrorCode{Code: 1_002_003_013, Msg: "超级管理员或租户管理员账号不能删除"}

	DeptNameDuplicate  = exception.ErrorCode{Code: 1_002_004_000, Msg: "已经存在该名字的部门"}
	DeptParentNotExits = exception.ErrorCode{Code: 1_002_004_001, Msg: "父级部门不存在"}
	DeptNotFound       = exception.ErrorCode{Code: 1_002_004_002, Msg: "当前部门不存在"}
	DeptExitsChildren  = exception.ErrorCode{Code: 1_002_004_003, Msg: "存在子部门，无法删除"}
	DeptParentError    = exception.ErrorCode{Code: 1_002_004_004, Msg: "不能设置自己为父部门"}
	DeptNotEnable      = exception.ErrorCode{Code: 1_002_004_006, Msg: "部门({})不处于开启状态，不允许选择"}
	DeptParentIsChild  = exception.ErrorCode{Code: 1_002_004_007, Msg: "不能设置自己的子部门为父部门"}
	DeptNotInScope     = exception.ErrorCode{Code: 1_002_004_008, Msg: "部门({})不在数据权限范围内，禁止操作"}

	PostNotFound      = exception.ErrorCode{Code: 1_002_005_000, Msg: "当前岗位不存在"}
	PostNotEnable     = exception.ErrorCode{Code: 1_002_005_001, Msg: "岗位({}) 不处于开启状态，不允许选择"}
	PostNameDuplicate = exception.ErrorCode{Code: 1_002_005_002, Msg: "已经存在该名字的岗位"}
	PostCodeDuplicate = exception.ErrorCode{Code: 1_002_005_003, Msg: "已经存在该标识的岗位"}

	DictTypeNotExists     = exception.ErrorCode{Code: 1_002_006_001, Msg: "当前字典类型不存在"}
	DictTypeNotEnable     = exception.ErrorCode{Code: 1_002_006_002, Msg: "字典类型不处于开启状态，不允许选择"}
	DictTypeNameDuplicate = exception.ErrorCode{Code: 1_002_006_003, Msg: "已经存在该名字的字典类型"}
	DictTypeTypeDuplicate = exception.ErrorCode{Code: 1_002_006_004, Msg: "已经存在该类型的字典类型"}
	DictTypeHasChildren   = exception.ErrorCode{Code: 1_002_006_005, Msg: "无法删除，该字典类型还有字典数据"}

	DictDataNotExists      = exception.ErrorCode{Code: 1_002_007_001, Msg: "当前字典数据不存在"}
	DictDataNotEnable      = exception.ErrorCode{Code: 1_002_007_002, Msg: "字典数据({})不处于开启状态，不允许选择"}
	DictDataValueDuplicate = exception.ErrorCode{Code: 1_002_007_003, Msg: "已经存在该值的字典数据"}

	NoticeNotFound = exception.ErrorCode{Code: 1_002_008_001, Msg: "当前通知公告不存在"}

	SmsChannelNotExists   = exception.ErrorCode{Code: 1_002_011_000, Msg: "短信渠道不存在"}
	SmsChannelDisable     = exception.ErrorCode{Code: 1_002_011_001, Msg: "短信渠道不处于开启状态，不允许选择"}
	SmsChannelHasChildren = exception.ErrorCode{Code: 1_002_011_002, Msg: "无法删除，该短信渠道还有短信模板"}

	SmsTemplateNotExists        = exception.ErrorCode{Code: 1_002_012_000, Msg: "短信模板不存在"}
	SmsTemplateCodeDuplicate    = exception.ErrorCode{Code: 1_002_012_001, Msg: "已经存在编码为【{}】的短信模板"}
	SmsTemplateAPIError         = exception.ErrorCode{Code: 1_002_012_002, Msg: "短信 API 模板调用失败，原因是：{}"}
	SmsTemplateAPIAuditChecking = exception.ErrorCode{Code: 1_002_012_003, Msg: "短信 API 模版无法使用，原因：审批中"}
	SmsTemplateAPIAuditFail     = exception.ErrorCode{Code: 1_002_012_004, Msg: "短信 API 模版无法使用，原因：审批不通过，{}"}
	SmsTemplateAPINotFound      = exception.ErrorCode{Code: 1_002_012_005, Msg: "短信 API 模版无法使用，原因：模版不存在"}

	SmsSendMobileNotExists         = exception.ErrorCode{Code: 1_002_013_000, Msg: "手机号不存在"}
	SmsSendMobileTemplateParamMiss = exception.ErrorCode{Code: 1_002_013_001, Msg: "模板参数({})缺失"}
	SmsSendTemplateNotExists       = exception.ErrorCode{Code: 1_002_013_002, Msg: "短信模板不存在"}

	SmsCodeNotFound                           = exception.ErrorCode{Code: 1_002_014_000, Msg: "验证码不存在"}
	SmsCodeExpired                            = exception.ErrorCode{Code: 1_002_014_001, Msg: "验证码已过期"}
	SmsCodeUsed                               = exception.ErrorCode{Code: 1_002_014_002, Msg: "验证码已使用"}
	SmsCodeExceedSendMaximumQuantityPerDay    = exception.ErrorCode{Code: 1_002_014_004, Msg: "超过每日短信发送数量"}
	SmsCodeSendTooFast                        = exception.ErrorCode{Code: 1_002_014_005, Msg: "短信发送过于频繁"}
	SmsCodeExceedValidateMaximumQuantity      = exception.ErrorCode{Code: 1_002_014_006, Msg: "验证码错误次数过多，请重新获取"}
	SmsCodeExceedSendMaximumQuantityPerIPDay  = exception.ErrorCode{Code: 1_002_014_007, Msg: "超过当前 IP 每日短信发送数量"}
	SmsCodeExceedSendMaximumQuantityPerIPHour = exception.ErrorCode{Code: 1_002_014_008, Msg: "超过当前 IP 每小时短信发送数量"}

	TenantNotExists          = exception.ErrorCode{Code: 1_002_015_000, Msg: "租户不存在"}
	TenantDisable            = exception.ErrorCode{Code: 1_002_015_001, Msg: "名字为【{}】的租户已被禁用"}
	TenantExpire             = exception.ErrorCode{Code: 1_002_015_002, Msg: "名字为【{}】的租户已过期"}
	TenantCanNotUpdateSystem = exception.ErrorCode{Code: 1_002_015_003, Msg: "系统租户不能进行修改、删除等操作！"}
	TenantNameDuplicate      = exception.ErrorCode{Code: 1_002_015_004, Msg: "名字为【{}】的租户已存在"}
	TenantWebsiteDuplicate   = exception.ErrorCode{Code: 1_002_015_005, Msg: "域名为【{}】的租户已存在"}

	TenantPackageNotExists     = exception.ErrorCode{Code: 1_002_016_000, Msg: "租户套餐不存在"}
	TenantPackageUsed          = exception.ErrorCode{Code: 1_002_016_001, Msg: "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除"}
	TenantPackageDisable       = exception.ErrorCode{Code: 1_002_016_002, Msg: "名字为【{}】的租户套餐已被禁用"}
	TenantPackageNameDuplicate = exception.ErrorCode{Code: 1_002_016_003, Msg: "已经存在该名字的租户套餐"}

	SocialUserAuthFailure = exception.ErrorCode{Code: 1_002_018_000, Msg: "社交授权失败，原因是：{}"}
	SocialUserNotFound    = exception.ErrorCode{Code: 1_002_018_001, Msg: "社交授权失败，找不到对应的用户"}
	SocialClientNotExists = exception.ErrorCode{Code: 1_002_018_210, Msg: "社交客户端不存在"}
	SocialClientUnique    = exception.ErrorCode{Code: 1_002_018_211, Msg: "社交客户端已存在配置"}

	OAuth2ClientNotExists = exception.ErrorCode{Code: 1_002_020_000, Msg: "OAuth2 客户端不存在"}
	OAuth2ClientExists    = exception.ErrorCode{Code: 1_002_020_001, Msg: "OAuth2 客户端编号已存在"}
	OAuth2ClientDisable   = exception.ErrorCode{Code: 1_002_020_002, Msg: "OAuth2 客户端已禁用"}

	MailAccountNotExists            = exception.ErrorCode{Code: 1_002_023_000, Msg: "邮箱账号不存在"}
	MailAccountRelateTemplateExists = exception.ErrorCode{Code: 1_002_023_001, Msg: "无法删除，该邮箱账号还有邮件模板"}
	MailTemplateNotExists           = exception.ErrorCode{Code: 1_002_024_000, Msg: "邮件模版不存在"}
	MailTemplateCodeExists          = exception.ErrorCode{Code: 1_002_024_001, Msg: "邮件模版 code({}) 已存在"}
	MailSendTemplateParamMiss       = exception.ErrorCode{Code: 1_002_025_000, Msg: "模板参数({})缺失"}
	MailSendMailNotExists           = exception.ErrorCode{Code: 1_002_025_001, Msg: "邮箱不存在"}

	NotifyTemplateNotExists     = exception.ErrorCode{Code: 1_002_026_000, Msg: "站内信模版不存在"}
	NotifyTemplateCodeDuplicate = exception.ErrorCode{Code: 1_002_026_001, Msg: "已经存在编码为【{}】的站内信模板"}

	NotifySendTemplateParamMiss = exception.ErrorCode{Code: 1_002_028_000, Msg: "模板参数({})缺失"}
)

// CommonStatusEnum。
const (
	StatusEnable  = 0
	StatusDisable = 1
)

// SexEnum。
const (
	SexMale   = 1
	SexFemale = 2
)

// SmsSceneEnum：验证码发送场景对应的短信模板编码。
var SmsSceneTemplateCodes = map[int32]string{
	1: "user-sms-login", 2: "user-update-mobile", 3: "user-update-password", 4: "user-reset-password",
	5: "user-sms-register", 21: "admin-sms-login", 22: "admin-sms-register", 23: "admin-reset-password",
}

// SmsSceneEnum 中管理端用到的场景。
const (
	SmsSceneAdminLogin         = 21
	SmsSceneAdminResetPassword = 23
)

// LoginLogTypeEnum。
const (
	LoginLogTypeUsername     = 100
	LoginLogTypeSocial       = 101
	LoginLogTypeMobile       = 103
	LoginLogTypeQrcode       = 105
	LoginLogTypeLogout       = 200
	LoginLogTypeLogoutDelete = 202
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

// RoleCodeEnum。
const (
	RoleCodeSuperAdmin  = "super_admin"
	RoleCodeTenantAdmin = "tenant_admin"
	// RoleNameTenantAdmin RoleCodeEnum.TENANT_ADMIN 的名字。
	RoleNameTenantAdmin = "租户管理员"
)

// RoleTypeEnum。
const (
	RoleTypeSystem = 1
	RoleTypeCustom = 2
)

// DataScopeEnum。
const (
	DataScopeAll          = 1
	DataScopeDeptCustom   = 2
	DataScopeDeptOnly     = 3
	DataScopeDeptAndChild = 4
	DataScopeSelf         = 5
)

// DictTypeConstants 用到的字典类型。
const (
	DictTypeUserSex      = "system_user_sex"
	DictTypeCommonStatus = "common_status"
)

// LogRecordConstants：操作日志的模块类型与操作名。
const (
	LogUserType               = "SYSTEM 用户"
	LogUserCreateSubType      = "创建用户"
	LogUserUpdateSubType      = "更新用户"
	LogUserDeleteSubType      = "删除用户"
	LogUserUpdatePasswordType = "重置用户密码"
	LogRoleType               = "SYSTEM 角色"
	LogRoleCreateSubType      = "创建角色"
	LogRoleUpdateSubType      = "更新角色"
	LogRoleDeleteSubType      = "删除角色"
)

// OAuth2ClientConstants.CLIENT_ID_DEFAULT。
const OAuth2ClientIDDefault = "default"

// SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）。
var SocialTypeValues = []int{10, 20, 30, 31, 32, 34, 40, 50, 60}
