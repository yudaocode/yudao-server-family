using Yudao.Framework.Common.Exceptions;

namespace Yudao.Module.System.Enums;

/// <summary>
/// System 错误码，数值和文案与 Java <c>ErrorCodeConstants</c>（9be291b8）一致，只列出已用到的项。
/// </summary>
public static class ErrorCodeConstants
{
    // ========== AUTH 模块 1-002-000-000 ==========
    public static readonly ErrorCode AuthLoginBadCredentials = new(1_002_000_000, "登录失败，账号密码不正确");
    public static readonly ErrorCode AuthLoginUserDisabled = new(1_002_000_001, "登录失败，账号被禁用");
    public static readonly ErrorCode AuthLoginCaptchaCodeError = new(1_002_000_004, "验证码不正确，原因：{}");
    public static readonly ErrorCode AuthThirdLoginNotBind = new(1_002_000_005, "未绑定账号，需要进行绑定");
    public static readonly ErrorCode AuthMobileNotExists = new(1_002_000_007, "手机号不存在");
    public static readonly ErrorCode AuthRegisterCaptchaCodeError = new(1_002_000_008, "验证码不正确，原因：{}");

    // ========== 菜单模块 1-002-001-000 ==========
    public static readonly ErrorCode MenuNameDuplicate = new(1_002_001_000, "已经存在该名字的菜单");
    public static readonly ErrorCode MenuParentNotExists = new(1_002_001_001, "父菜单不存在");
    public static readonly ErrorCode MenuParentError = new(1_002_001_002, "不能设置自己为父菜单");
    public static readonly ErrorCode MenuNotExists = new(1_002_001_003, "菜单不存在");
    public static readonly ErrorCode MenuExistsChildren = new(1_002_001_004, "存在子菜单，无法删除");
    public static readonly ErrorCode MenuParentNotDirOrMenu = new(1_002_001_005, "父菜单的类型必须是目录或者菜单");
    public static readonly ErrorCode MenuComponentNameDuplicate = new(1_002_001_006, "已经存在该组件名的菜单");

    // ========== 角色模块 1-002-002-000 ==========
    public static readonly ErrorCode RoleNotExists = new(1_002_002_000, "角色不存在");
    public static readonly ErrorCode RoleNameDuplicate = new(1_002_002_001, "已经存在名为【{}】的角色");
    public static readonly ErrorCode RoleCodeDuplicate = new(1_002_002_002, "已经存在标识为【{}】的角色");
    public static readonly ErrorCode RoleCanNotUpdateSystemTypeRole = new(1_002_002_003, "不能操作类型为系统内置的角色");
    public static readonly ErrorCode RoleIsDisable = new(1_002_002_004, "名字为【{}】的角色已被禁用");
    public static readonly ErrorCode RoleAdminCodeError = new(1_002_002_005, "标识【{}】不能使用");

    // ========== 用户模块 1-002-003-000 ==========
    public static readonly ErrorCode UserUsernameExists = new(1_002_003_000, "用户账号已经存在");
    public static readonly ErrorCode UserMobileExists = new(1_002_003_001, "手机号已经存在");
    public static readonly ErrorCode UserEmailExists = new(1_002_003_002, "邮箱已经存在");
    public static readonly ErrorCode UserNotExists = new(1_002_003_003, "用户不存在");
    public static readonly ErrorCode UserPasswordFailed = new(1_002_003_005, "用户密码校验失败");
    public static readonly ErrorCode UserIsDisable = new(1_002_003_006, "名字为【{}】的用户已被禁用");
    public static readonly ErrorCode UserCountMax = new(1_002_003_008, "创建用户失败，原因：超过租户最大租户配额({})！");
    public static readonly ErrorCode UserMobileNotExists = new(1_002_003_010, "该手机号尚未注册");
    public static readonly ErrorCode UserAdminNotAllowDisable = new(1_002_003_012, "超级管理员或租户管理员账号不能禁用");
    public static readonly ErrorCode UserAdminNotAllowDelete = new(1_002_003_013, "超级管理员或租户管理员账号不能删除");

    // ========== 部门模块 1-002-004-000 ==========
    public static readonly ErrorCode DeptNameDuplicate = new(1_002_004_000, "已经存在该名字的部门");
    public static readonly ErrorCode DeptParentNotExits = new(1_002_004_001, "父级部门不存在");
    public static readonly ErrorCode DeptNotFound = new(1_002_004_002, "当前部门不存在");
    public static readonly ErrorCode DeptExitsChildren = new(1_002_004_003, "存在子部门，无法删除");
    public static readonly ErrorCode DeptParentError = new(1_002_004_004, "不能设置自己为父部门");
    public static readonly ErrorCode DeptNotEnable = new(1_002_004_006, "部门({})不处于开启状态，不允许选择");
    public static readonly ErrorCode DeptParentIsChild = new(1_002_004_007, "不能设置自己的子部门为父部门");
    public static readonly ErrorCode DeptNotInScope = new(1_002_004_008, "部门({})不在数据权限范围内，禁止操作");

    // ========== 岗位模块 1-002-005-000 ==========
    public static readonly ErrorCode PostNotFound = new(1_002_005_000, "当前岗位不存在");
    public static readonly ErrorCode PostNotEnable = new(1_002_005_001, "岗位({}) 不处于开启状态，不允许选择");
    public static readonly ErrorCode PostNameDuplicate = new(1_002_005_002, "已经存在该名字的岗位");
    public static readonly ErrorCode PostCodeDuplicate = new(1_002_005_003, "已经存在该标识的岗位");

    // ========== 字典类型 1-002-006-000 ==========
    public static readonly ErrorCode DictTypeNotExists = new(1_002_006_001, "当前字典类型不存在");
    public static readonly ErrorCode DictTypeNotEnable = new(1_002_006_002, "字典类型不处于开启状态，不允许选择");
    public static readonly ErrorCode DictTypeNameDuplicate = new(1_002_006_003, "已经存在该名字的字典类型");
    public static readonly ErrorCode DictTypeTypeDuplicate = new(1_002_006_004, "已经存在该类型的字典类型");
    public static readonly ErrorCode DictTypeHasChildren = new(1_002_006_005, "无法删除，该字典类型还有字典数据");

    // ========== 字典数据 1-002-007-000 ==========
    public static readonly ErrorCode DictDataNotExists = new(1_002_007_001, "当前字典数据不存在");
    public static readonly ErrorCode DictDataNotEnable = new(1_002_007_002, "字典数据({})不处于开启状态，不允许选择");
    public static readonly ErrorCode DictDataValueDuplicate = new(1_002_007_003, "已经存在该值的字典数据");

    // ========== 通知公告 1-002-008-000 ==========
    public static readonly ErrorCode NoticeNotFound = new(1_002_008_001, "当前通知公告不存在");

    // ========== 短信渠道 1-002-011-000 ==========
    public static readonly ErrorCode SmsChannelNotExists = new(1_002_011_000, "短信渠道不存在");
    public static readonly ErrorCode SmsChannelDisable = new(1_002_011_001, "短信渠道不处于开启状态，不允许选择");
    public static readonly ErrorCode SmsChannelHasChildren = new(1_002_011_002, "无法删除，该短信渠道还有短信模板");

    // ========== 短信模板 1-002-012-000 ==========
    public static readonly ErrorCode SmsTemplateNotExists = new(1_002_012_000, "短信模板不存在");
    public static readonly ErrorCode SmsTemplateCodeDuplicate = new(1_002_012_001, "已经存在编码为【{}】的短信模板");
    public static readonly ErrorCode SmsTemplateApiError = new(1_002_012_002, "短信 API 模板调用失败，原因是：{}");
    public static readonly ErrorCode SmsTemplateApiAuditChecking = new(1_002_012_003, "短信 API 模版无法使用，原因：审批中");
    public static readonly ErrorCode SmsTemplateApiAuditFail = new(1_002_012_004, "短信 API 模版无法使用，原因：审批不通过，{}");
    public static readonly ErrorCode SmsTemplateApiNotFound = new(1_002_012_005, "短信 API 模版无法使用，原因：模版不存在");

    // ========== 短信发送 1-002-013-000 ==========
    public static readonly ErrorCode SmsSendMobileNotExists = new(1_002_013_000, "手机号不存在");
    public static readonly ErrorCode SmsSendMobileTemplateParamMiss = new(1_002_013_001, "模板参数({})缺失");
    public static readonly ErrorCode SmsSendTemplateNotExists = new(1_002_013_002, "短信模板不存在");

    // ========== 短信验证码 1-002-014-000 ==========
    public static readonly ErrorCode SmsCodeNotFound = new(1_002_014_000, "验证码不存在");
    public static readonly ErrorCode SmsCodeExpired = new(1_002_014_001, "验证码已过期");
    public static readonly ErrorCode SmsCodeUsed = new(1_002_014_002, "验证码已使用");
    public static readonly ErrorCode SmsCodeExceedSendMaximumQuantityPerDay = new(1_002_014_004, "超过每日短信发送数量");
    public static readonly ErrorCode SmsCodeSendTooFast = new(1_002_014_005, "短信发送过于频繁");
    public static readonly ErrorCode SmsCodeExceedValidateMaximumQuantity = new(1_002_014_006, "验证码错误次数过多，请重新获取");
    public static readonly ErrorCode SmsCodeExceedSendMaximumQuantityPerIpDay = new(1_002_014_007, "超过当前 IP 每日短信发送数量");
    public static readonly ErrorCode SmsCodeExceedSendMaximumQuantityPerIpHour = new(1_002_014_008, "超过当前 IP 每小时短信发送数量");

    // ========== 租户信息 1-002-015-000 ==========
    public static readonly ErrorCode TenantNotExists = new(1_002_015_000, "租户不存在");
    public static readonly ErrorCode TenantDisable = new(1_002_015_001, "名字为【{}】的租户已被禁用");
    public static readonly ErrorCode TenantExpire = new(1_002_015_002, "名字为【{}】的租户已过期");
    public static readonly ErrorCode TenantCanNotUpdateSystem = new(1_002_015_003, "系统租户不能进行修改、删除等操作！");
    public static readonly ErrorCode TenantNameDuplicate = new(1_002_015_004, "名字为【{}】的租户已存在");
    public static readonly ErrorCode TenantWebsiteDuplicate = new(1_002_015_005, "域名为【{}】的租户已存在");

    // ========== 租户套餐 1-002-016-000 ==========
    public static readonly ErrorCode TenantPackageNotExists = new(1_002_016_000, "租户套餐不存在");
    public static readonly ErrorCode TenantPackageUsed = new(1_002_016_001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除");
    public static readonly ErrorCode TenantPackageDisable = new(1_002_016_002, "名字为【{}】的租户套餐已被禁用");
    public static readonly ErrorCode TenantPackageNameDuplicate = new(1_002_016_003, "已经存在该名字的租户套餐");

    // ========== 社交用户 1-002-018-000 ==========
    public static readonly ErrorCode SocialUserAuthFailure = new(1_002_018_000, "社交授权失败，原因是：{}");
    public static readonly ErrorCode SocialUserNotFound = new(1_002_018_001, "社交授权失败，找不到对应的用户");
    public static readonly ErrorCode SocialClientNotExists = new(1_002_018_210, "社交客户端不存在");
    public static readonly ErrorCode SocialClientUnique = new(1_002_018_211, "社交客户端已存在配置");

    // ========== OAuth2 客户端 1-002-020-000 ==========
    public static readonly ErrorCode OAuth2ClientNotExists = new(1_002_020_000, "OAuth2 客户端不存在");
    public static readonly ErrorCode OAuth2ClientExists = new(1_002_020_001, "OAuth2 客户端编号已存在");
    public static readonly ErrorCode OAuth2ClientDisable = new(1_002_020_002, "OAuth2 客户端已禁用");

    // ========== 邮箱账号 1-002-023-000 ==========
    public static readonly ErrorCode MailAccountNotExists = new(1_002_023_000, "邮箱账号不存在");
    public static readonly ErrorCode MailAccountRelateTemplateExists = new(1_002_023_001, "无法删除，该邮箱账号还有邮件模板");

    // ========== 邮件模版 1-002-024-000 ==========
    public static readonly ErrorCode MailTemplateNotExists = new(1_002_024_000, "邮件模版不存在");
    public static readonly ErrorCode MailTemplateCodeExists = new(1_002_024_001, "邮件模版 code({}) 已存在");

    // ========== 邮件发送 1-002-025-000 ==========
    public static readonly ErrorCode MailSendTemplateParamMiss = new(1_002_025_000, "模板参数({})缺失");
    public static readonly ErrorCode MailSendMailNotExists = new(1_002_025_001, "邮箱不存在");

    // ========== 站内信模版 1-002-026-000 ==========
    public static readonly ErrorCode NotifyTemplateNotExists = new(1_002_026_000, "站内信模版不存在");
    public static readonly ErrorCode NotifyTemplateCodeDuplicate = new(1_002_026_001, "已经存在编码为【{}】的站内信模板");

    // ========== 站内信发送 1-002-028-000 ==========
    public static readonly ErrorCode NotifySendTemplateParamMiss = new(1_002_028_000, "模板参数({})缺失");
}

/// <summary>
/// System 用到的枚举取值（CommonStatusEnum、LoginLogTypeEnum、LoginResultEnum、MenuTypeEnum、RoleCodeEnum、OAuth2ClientConstants）。
/// </summary>
public static class SystemEnums
{
    public const int StatusEnable = 0;
    public const int StatusDisable = 1;

    /// <summary>CommonStatusEnum 的取值（@InEnum(CommonStatusEnum.class)）。</summary>
    public static readonly int[] Statuses = [StatusEnable, StatusDisable];

    /// <summary>DataScopeEnum：全部、指定部门、本部门、本部门及以下、仅本人。</summary>
    public const int DataScopeAll = 1;
    public const int DataScopeDeptCustom = 2;
    public const int DataScopeDeptOnly = 3;
    public const int DataScopeDeptAndChild = 4;
    public const int DataScopeSelf = 5;

    /// <summary>DeptDO.PARENT_ID_ROOT。</summary>
    public const long DeptParentIdRoot = 0;

    public const long LoginLogTypeUsername = 100;
    public const long LoginLogTypeSocial = 101;
    public const long LoginLogTypeMobile = 103;
    public const long LoginLogTypeLogout = 200;
    /// <summary>LoginLogTypeEnum.LOGOUT_DELETE：管理端强制退出（删除令牌）。</summary>
    public const long LoginLogTypeLogoutDelete = 202;

    public const int LoginResultSuccess = 0;
    public const int LoginResultBadCredentials = 10;
    public const int LoginResultUserDisabled = 20;
    public const int LoginResultCaptchaCodeError = 31;

    public const int MenuTypeDir = 1;
    public const int MenuTypeMenu = 2;
    public const int MenuTypeButton = 3;
    public const long MenuIdRoot = 0;

    public const string RoleCodeSuperAdmin = "super_admin";

    /// <summary>RoleCodeEnum.TENANT_ADMIN 的标识与名称。</summary>
    public const string RoleCodeTenantAdmin = "tenant_admin";
    public const string RoleNameTenantAdmin = "租户管理员";

    /// <summary>RoleTypeEnum：系统内置、自定义。</summary>
    public const int RoleTypeSystem = 1;
    public const int RoleTypeCustom = 2;

    /// <summary>DataScopeEnum 的取值（@InEnum(DataScopeEnum.class)）。</summary>
    public static readonly int[] DataScopes = [DataScopeAll, DataScopeDeptCustom, DataScopeDeptOnly, DataScopeDeptAndChild, DataScopeSelf];

    public const string OAuth2ClientIdDefault = "default";

    /// <summary>SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）。</summary>
    public static readonly int[] SocialTypes = [10, 20, 30, 31, 32, 34, 40, 50, 60];

    /// <summary>SmsSceneEnum：验证码发送场景对应的短信模板编码。</summary>
    public static readonly IReadOnlyDictionary<int, string> SmsSceneTemplateCodes = new Dictionary<int, string>
    {
        [1] = "user-sms-login",
        [2] = "user-update-mobile",
        [3] = "user-update-password",
        [4] = "user-reset-password",
        [5] = "user-sms-register",
        [21] = "admin-sms-login",
        [22] = "admin-sms-register",
        [23] = "admin-reset-password",
    };

    /// <summary>SmsSceneEnum 中管理端用到的场景。</summary>
    public const int SmsSceneAdminLogin = 21;
    public const int SmsSceneAdminResetPassword = 23;
}
