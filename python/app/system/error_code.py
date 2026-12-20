"""System 错误码，数值和文案与 Java ErrorCodeConstants 一致（本阶段用到的部分），以及登录相关的枚举取值。"""

from __future__ import annotations

from app.framework.common.exception import ErrorCode

# ========== AUTH 模块 1-002-000-000 ==========
AUTH_LOGIN_BAD_CREDENTIALS = ErrorCode(1_002_000_000, "登录失败，账号密码不正确")
AUTH_LOGIN_USER_DISABLED = ErrorCode(1_002_000_001, "登录失败，账号被禁用")
AUTH_LOGIN_CAPTCHA_CODE_ERROR = ErrorCode(1_002_000_004, "验证码不正确，原因：{}")
AUTH_THIRD_LOGIN_NOT_BIND = ErrorCode(1_002_000_005, "未绑定账号，需要进行绑定")
AUTH_MOBILE_NOT_EXISTS = ErrorCode(1_002_000_007, "手机号不存在")
AUTH_REGISTER_CAPTCHA_CODE_ERROR = ErrorCode(1_002_000_008, "验证码不正确，原因：{}")
AUTH_QRCODE_INVALID = ErrorCode(1_002_000_009, "二维码已失效或领取凭证不正确，请重新扫码")
AUTH_QRCODE_ALREADY_CONFIRMED = ErrorCode(1_002_000_010, "二维码已被其他用户确认，请重新扫码")

# ========== 菜单模块 1-002-001-000 ==========
MENU_NAME_DUPLICATE = ErrorCode(1_002_001_000, "已经存在该名字的菜单")
MENU_PARENT_NOT_EXISTS = ErrorCode(1_002_001_001, "父菜单不存在")
MENU_PARENT_ERROR = ErrorCode(1_002_001_002, "不能设置自己为父菜单")
MENU_NOT_EXISTS = ErrorCode(1_002_001_003, "菜单不存在")
MENU_EXISTS_CHILDREN = ErrorCode(1_002_001_004, "存在子菜单，无法删除")
MENU_PARENT_NOT_DIR_OR_MENU = ErrorCode(1_002_001_005, "父菜单的类型必须是目录或者菜单")
MENU_COMPONENT_NAME_DUPLICATE = ErrorCode(1_002_001_006, "已经存在该组件名的菜单")

# ========== 角色模块 1-002-002-000 ==========
ROLE_NOT_EXISTS = ErrorCode(1_002_002_000, "角色不存在")
ROLE_NAME_DUPLICATE = ErrorCode(1_002_002_001, "已经存在名为【{}】的角色")
ROLE_CODE_DUPLICATE = ErrorCode(1_002_002_002, "已经存在标识为【{}】的角色")
ROLE_CAN_NOT_UPDATE_SYSTEM_TYPE_ROLE = ErrorCode(1_002_002_003, "不能操作类型为系统内置的角色")
ROLE_IS_DISABLE = ErrorCode(1_002_002_004, "名字为【{}】的角色已被禁用")
ROLE_ADMIN_CODE_ERROR = ErrorCode(1_002_002_005, "标识【{}】不能使用")

# ========== 用户模块 1-002-003-000 ==========
USER_USERNAME_EXISTS = ErrorCode(1_002_003_000, "用户账号已经存在")
USER_MOBILE_EXISTS = ErrorCode(1_002_003_001, "手机号已经存在")
USER_EMAIL_EXISTS = ErrorCode(1_002_003_002, "邮箱已经存在")
USER_NOT_EXISTS = ErrorCode(1_002_003_003, "用户不存在")
USER_PASSWORD_FAILED = ErrorCode(1_002_003_005, "用户密码校验失败")
USER_IS_DISABLE = ErrorCode(1_002_003_006, "名字为【{}】的用户已被禁用")
USER_COUNT_MAX = ErrorCode(1_002_003_008, "创建用户失败，原因：超过租户最大租户配额({})！")
USER_MOBILE_NOT_EXISTS = ErrorCode(1_002_003_010, "该手机号尚未注册")
USER_REGISTER_DISABLED = ErrorCode(1_002_003_011, "注册功能已关闭")
USER_ADMIN_NOT_ALLOW_DISABLE = ErrorCode(1_002_003_012, "超级管理员或租户管理员账号不能禁用")
USER_ADMIN_NOT_ALLOW_DELETE = ErrorCode(1_002_003_013, "超级管理员或租户管理员账号不能删除")

# ========== 部门模块 1-002-004-000 ==========
DEPT_NAME_DUPLICATE = ErrorCode(1_002_004_000, "已经存在该名字的部门")
DEPT_PARENT_NOT_EXITS = ErrorCode(1_002_004_001, "父级部门不存在")
DEPT_NOT_FOUND = ErrorCode(1_002_004_002, "当前部门不存在")
DEPT_EXITS_CHILDREN = ErrorCode(1_002_004_003, "存在子部门，无法删除")
DEPT_PARENT_ERROR = ErrorCode(1_002_004_004, "不能设置自己为父部门")
DEPT_NOT_ENABLE = ErrorCode(1_002_004_006, "部门({})不处于开启状态，不允许选择")
DEPT_PARENT_IS_CHILD = ErrorCode(1_002_004_007, "不能设置自己的子部门为父部门")
DEPT_NOT_IN_SCOPE = ErrorCode(1_002_004_008, "部门({})不在数据权限范围内，禁止操作")

# ========== 岗位模块 1-002-005-000 ==========
POST_NOT_FOUND = ErrorCode(1_002_005_000, "当前岗位不存在")
POST_NOT_ENABLE = ErrorCode(1_002_005_001, "岗位({}) 不处于开启状态，不允许选择")
POST_NAME_DUPLICATE = ErrorCode(1_002_005_002, "已经存在该名字的岗位")
POST_CODE_DUPLICATE = ErrorCode(1_002_005_003, "已经存在该标识的岗位")

# ========== 字典类型 1-002-006-000 ==========
DICT_TYPE_NOT_EXISTS = ErrorCode(1_002_006_001, "当前字典类型不存在")
DICT_TYPE_NOT_ENABLE = ErrorCode(1_002_006_002, "字典类型不处于开启状态，不允许选择")
DICT_TYPE_NAME_DUPLICATE = ErrorCode(1_002_006_003, "已经存在该名字的字典类型")
DICT_TYPE_TYPE_DUPLICATE = ErrorCode(1_002_006_004, "已经存在该类型的字典类型")
DICT_TYPE_HAS_CHILDREN = ErrorCode(1_002_006_005, "无法删除，该字典类型还有字典数据")

# ========== 字典数据 1-002-007-000 ==========
DICT_DATA_NOT_EXISTS = ErrorCode(1_002_007_001, "当前字典数据不存在")
DICT_DATA_NOT_ENABLE = ErrorCode(1_002_007_002, "字典数据({})不处于开启状态，不允许选择")
DICT_DATA_VALUE_DUPLICATE = ErrorCode(1_002_007_003, "已经存在该值的字典数据")

# ========== 通知公告 1-002-008-000 ==========
NOTICE_NOT_FOUND = ErrorCode(1_002_008_001, "当前通知公告不存在")

# ========== 短信渠道 1-002-011-000 ==========
SMS_CHANNEL_NOT_EXISTS = ErrorCode(1_002_011_000, "短信渠道不存在")
SMS_CHANNEL_DISABLE = ErrorCode(1_002_011_001, "短信渠道不处于开启状态，不允许选择")
SMS_CHANNEL_HAS_CHILDREN = ErrorCode(1_002_011_002, "无法删除，该短信渠道还有短信模板")

# ========== 短信模板 1-002-012-000 ==========
SMS_TEMPLATE_NOT_EXISTS = ErrorCode(1_002_012_000, "短信模板不存在")
SMS_TEMPLATE_CODE_DUPLICATE = ErrorCode(1_002_012_001, "已经存在编码为【{}】的短信模板")
SMS_TEMPLATE_API_ERROR = ErrorCode(1_002_012_002, "短信 API 模板调用失败，原因是：{}")
SMS_TEMPLATE_API_AUDIT_CHECKING = ErrorCode(1_002_012_003, "短信 API 模版无法使用，原因：审批中")
SMS_TEMPLATE_API_AUDIT_FAIL = ErrorCode(1_002_012_004, "短信 API 模版无法使用，原因：审批不通过，{}")
SMS_TEMPLATE_API_NOT_FOUND = ErrorCode(1_002_012_005, "短信 API 模版无法使用，原因：模版不存在")

# ========== 短信发送 1-002-013-000 ==========
SMS_SEND_MOBILE_NOT_EXISTS = ErrorCode(1_002_013_000, "手机号不存在")
SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS = ErrorCode(1_002_013_001, "模板参数({})缺失")
SMS_SEND_TEMPLATE_NOT_EXISTS = ErrorCode(1_002_013_002, "短信模板不存在")

# ========== 短信验证码 1-002-014-000 ==========
SMS_CODE_NOT_FOUND = ErrorCode(1_002_014_000, "验证码不存在")
SMS_CODE_EXPIRED = ErrorCode(1_002_014_001, "验证码已过期")
SMS_CODE_USED = ErrorCode(1_002_014_002, "验证码已使用")
SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_DAY = ErrorCode(1_002_014_004, "超过每日短信发送数量")
SMS_CODE_SEND_TOO_FAST = ErrorCode(1_002_014_005, "短信发送过于频繁")
SMS_CODE_EXCEED_VALIDATE_MAXIMUM_QUANTITY = ErrorCode(1_002_014_006, "验证码错误次数过多，请重新获取")
SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_DAY = ErrorCode(1_002_014_007, "超过当前 IP 每日短信发送数量")
SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_HOUR = ErrorCode(1_002_014_008, "超过当前 IP 每小时短信发送数量")

# ========== 租户信息 1-002-015-000 ==========
TENANT_NOT_EXISTS = ErrorCode(1_002_015_000, "租户不存在")
TENANT_DISABLE = ErrorCode(1_002_015_001, "名字为【{}】的租户已被禁用")
TENANT_EXPIRE = ErrorCode(1_002_015_002, "名字为【{}】的租户已过期")
TENANT_CAN_NOT_UPDATE_SYSTEM = ErrorCode(1_002_015_003, "系统租户不能进行修改、删除等操作！")
TENANT_NAME_DUPLICATE = ErrorCode(1_002_015_004, "名字为【{}】的租户已存在")
TENANT_WEBSITE_DUPLICATE = ErrorCode(1_002_015_005, "域名为【{}】的租户已存在")

# ========== 租户套餐 1-002-016-000 ==========
TENANT_PACKAGE_NOT_EXISTS = ErrorCode(1_002_016_000, "租户套餐不存在")
TENANT_PACKAGE_USED = ErrorCode(1_002_016_001, "租户正在使用该套餐，请给租户重新设置套餐后再尝试删除")
TENANT_PACKAGE_DISABLE = ErrorCode(1_002_016_002, "名字为【{}】的租户套餐已被禁用")
TENANT_PACKAGE_NAME_DUPLICATE = ErrorCode(1_002_016_003, "已经存在该名字的租户套餐")

# ========== OAuth2 客户端 1-002-020-000 ==========
OAUTH2_CLIENT_NOT_EXISTS = ErrorCode(1_002_020_000, "OAuth2 客户端不存在")
OAUTH2_CLIENT_EXISTS = ErrorCode(1_002_020_001, "OAuth2 客户端编号已存在")
OAUTH2_CLIENT_DISABLE = ErrorCode(1_002_020_002, "OAuth2 客户端已禁用")

# ========== 社交用户 1-002-018-000 ==========
SOCIAL_USER_AUTH_FAILURE = ErrorCode(1_002_018_000, "社交授权失败，原因是：{}")
SOCIAL_USER_NOT_FOUND = ErrorCode(1_002_018_001, "社交授权失败，找不到对应的用户")
SOCIAL_CLIENT_NOT_EXISTS = ErrorCode(1_002_018_210, "社交客户端不存在")
SOCIAL_CLIENT_UNIQUE = ErrorCode(1_002_018_211, "社交客户端已存在配置")

# ========== 邮箱账号 1-002-023-000 ==========
MAIL_ACCOUNT_NOT_EXISTS = ErrorCode(1_002_023_000, "邮箱账号不存在")
MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS = ErrorCode(1_002_023_001, "无法删除，该邮箱账号还有邮件模板")

# ========== 邮件模版 1-002-024-000 ==========
MAIL_TEMPLATE_NOT_EXISTS = ErrorCode(1_002_024_000, "邮件模版不存在")
MAIL_TEMPLATE_CODE_EXISTS = ErrorCode(1_002_024_001, "邮件模版 code({}) 已存在")

# ========== 邮件发送 1-002-025-000 ==========
MAIL_SEND_TEMPLATE_PARAM_MISS = ErrorCode(1_002_025_000, "模板参数({})缺失")
MAIL_SEND_MAIL_NOT_EXISTS = ErrorCode(1_002_025_001, "邮箱不存在")

# ========== 站内信模版 1-002-026-000 ==========
NOTIFY_TEMPLATE_NOT_EXISTS = ErrorCode(1_002_026_000, "站内信模版不存在")
NOTIFY_TEMPLATE_CODE_DUPLICATE = ErrorCode(1_002_026_001, "已经存在编码为【{}】的站内信模板")

# ========== 站内信发送 1-002-028-000 ==========
NOTIFY_SEND_TEMPLATE_PARAM_MISS = ErrorCode(1_002_028_000, "模板参数({})缺失")

# CommonStatusEnum
STATUS_ENABLE = 0
STATUS_DISABLE = 1
STATUS_VALUES = (STATUS_ENABLE, STATUS_DISABLE)

# DeptDO.PARENT_ID_ROOT
DEPT_PARENT_ID_ROOT = 0

# DataScopeEnum
DATA_SCOPE_ALL = 1
DATA_SCOPE_DEPT_CUSTOM = 2
DATA_SCOPE_DEPT_ONLY = 3
DATA_SCOPE_DEPT_AND_CHILD = 4
DATA_SCOPE_SELF = 5
DATA_SCOPE_VALUES = (1, 2, 3, 4, 5)

# RoleTypeEnum
ROLE_TYPE_SYSTEM = 1
ROLE_TYPE_CUSTOM = 2

# TenantPackageDO.PACKAGE_ID_SYSTEM：系统租户的套餐编号
PACKAGE_ID_SYSTEM = 0

# LogRecordConstants：角色
LOG_ROLE_TYPE = "SYSTEM 角色"
LOG_ROLE_CREATE_SUB_TYPE = "创建角色"
LOG_ROLE_UPDATE_SUB_TYPE = "更新角色"
LOG_ROLE_DELETE_SUB_TYPE = "删除角色"

# LogRecordConstants：用户
LOG_USER_TYPE = "SYSTEM 用户"
LOG_USER_CREATE_SUB_TYPE = "创建用户"
LOG_USER_UPDATE_SUB_TYPE = "更新用户"
LOG_USER_DELETE_SUB_TYPE = "删除用户"
LOG_USER_UPDATE_PASSWORD_SUB_TYPE = "重置用户密码"

# DictTypeConstants
DICT_TYPE_USER_SEX = "system_user_sex"
DICT_TYPE_COMMON_STATUS = "common_status"

# LoginLogTypeEnum
LOGIN_LOG_TYPE_USERNAME = 100
LOGIN_LOG_TYPE_SOCIAL = 101
LOGIN_LOG_TYPE_MOBILE = 103
LOGIN_LOG_TYPE_QRCODE = 105
LOGIN_LOG_TYPE_LOGOUT = 200
LOGIN_LOG_TYPE_LOGOUT_DELETE = 202  # 强制退出（管理后台删除访问令牌）

# LoginResultEnum
LOGIN_RESULT_SUCCESS = 0
LOGIN_RESULT_BAD_CREDENTIALS = 10
LOGIN_RESULT_USER_DISABLED = 20
LOGIN_RESULT_CAPTCHA_CODE_ERROR = 31

# MenuTypeEnum 与菜单根节点
MENU_TYPE_DIR = 1
MENU_TYPE_MENU = 2
MENU_TYPE_BUTTON = 3
MENU_ID_ROOT = 0

# RoleCodeEnum
ROLE_CODE_SUPER_ADMIN = "super_admin"
ROLE_CODE_TENANT_ADMIN = "tenant_admin"
ROLE_NAME_TENANT_ADMIN = "租户管理员"

# OAuth2ClientConstants.CLIENT_ID_DEFAULT
OAUTH2_CLIENT_ID_DEFAULT = "default"

# SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）
SOCIAL_TYPES = (10, 20, 30, 31, 32, 34, 40, 50, 60)

# SmsSceneEnum：验证码发送场景对应的短信模板编码
SMS_SCENE_TEMPLATE_CODES = {
    1: "user-sms-login",
    2: "user-update-mobile",
    3: "user-update-password",
    4: "user-reset-password",
    5: "user-sms-register",
    21: "admin-sms-login",
    22: "admin-sms-register",
    23: "admin-reset-password",
}
SMS_SCENES = tuple(SMS_SCENE_TEMPLATE_CODES)
SMS_SCENE_ADMIN_LOGIN = 21
SMS_SCENE_ADMIN_RESET_PASSWORD = 23
