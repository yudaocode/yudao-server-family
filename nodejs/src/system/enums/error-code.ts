/**
 * System 模块错误码，数值与文案同 Java ErrorCodeConstants（yudao-module-system），只列出已用到的项。
 */
import type { ErrorCode } from '../../framework/common/exception/service-exception.js';

export const ErrorCodes = {
  // ========== AUTH 模块 1-002-000-000 ==========
  AUTH_LOGIN_BAD_CREDENTIALS: { code: 1_002_000_000, msg: '登录失败，账号密码不正确' },
  AUTH_LOGIN_USER_DISABLED: { code: 1_002_000_001, msg: '登录失败，账号被禁用' },
  AUTH_LOGIN_CAPTCHA_CODE_ERROR: { code: 1_002_000_004, msg: '验证码不正确，原因：{}' },
  AUTH_THIRD_LOGIN_NOT_BIND: { code: 1_002_000_005, msg: '未绑定账号，需要进行绑定' },
  AUTH_MOBILE_NOT_EXISTS: { code: 1_002_000_007, msg: '手机号不存在' },
  AUTH_REGISTER_CAPTCHA_CODE_ERROR: { code: 1_002_000_008, msg: '验证码不正确，原因：{}' },
  AUTH_QRCODE_INVALID: { code: 1_002_000_009, msg: '二维码已失效或领取凭证不正确，请重新扫码' },
  AUTH_QRCODE_ALREADY_CONFIRMED: { code: 1_002_000_010, msg: '二维码已被其他用户确认，请重新扫码' },

  // ========== 菜单模块 1-002-001-000 ==========
  MENU_NAME_DUPLICATE: { code: 1_002_001_000, msg: '已经存在该名字的菜单' },
  MENU_PARENT_NOT_EXISTS: { code: 1_002_001_001, msg: '父菜单不存在' },
  MENU_PARENT_ERROR: { code: 1_002_001_002, msg: '不能设置自己为父菜单' },
  MENU_NOT_EXISTS: { code: 1_002_001_003, msg: '菜单不存在' },
  MENU_EXISTS_CHILDREN: { code: 1_002_001_004, msg: '存在子菜单，无法删除' },
  MENU_PARENT_NOT_DIR_OR_MENU: { code: 1_002_001_005, msg: '父菜单的类型必须是目录或者菜单' },
  MENU_COMPONENT_NAME_DUPLICATE: { code: 1_002_001_006, msg: '已经存在该组件名的菜单' },

  // ========== 角色模块 1-002-002-000 ==========
  ROLE_NOT_EXISTS: { code: 1_002_002_000, msg: '角色不存在' },
  ROLE_NAME_DUPLICATE: { code: 1_002_002_001, msg: '已经存在名为【{}】的角色' },
  ROLE_CODE_DUPLICATE: { code: 1_002_002_002, msg: '已经存在标识为【{}】的角色' },
  ROLE_CAN_NOT_UPDATE_SYSTEM_TYPE_ROLE: { code: 1_002_002_003, msg: '不能操作类型为系统内置的角色' },
  ROLE_IS_DISABLE: { code: 1_002_002_004, msg: '名字为【{}】的角色已被禁用' },
  ROLE_ADMIN_CODE_ERROR: { code: 1_002_002_005, msg: '标识【{}】不能使用' },

  // ========== 用户模块 1-002-003-000 ==========
  USER_USERNAME_EXISTS: { code: 1_002_003_000, msg: '用户账号已经存在' },
  USER_MOBILE_EXISTS: { code: 1_002_003_001, msg: '手机号已经存在' },
  USER_EMAIL_EXISTS: { code: 1_002_003_002, msg: '邮箱已经存在' },
  USER_NOT_EXISTS: { code: 1_002_003_003, msg: '用户不存在' },
  USER_PASSWORD_FAILED: { code: 1_002_003_005, msg: '用户密码校验失败' },
  USER_IS_DISABLE: { code: 1_002_003_006, msg: '名字为【{}】的用户已被禁用' },
  USER_COUNT_MAX: { code: 1_002_003_008, msg: '创建用户失败，原因：超过租户最大租户配额({})！' },
  USER_MOBILE_NOT_EXISTS: { code: 1_002_003_010, msg: '该手机号尚未注册' },
  USER_REGISTER_DISABLED: { code: 1_002_003_011, msg: '注册功能已关闭' },
  USER_ADMIN_NOT_ALLOW_DISABLE: { code: 1_002_003_012, msg: '超级管理员或租户管理员账号不能禁用' },
  USER_ADMIN_NOT_ALLOW_DELETE: { code: 1_002_003_013, msg: '超级管理员或租户管理员账号不能删除' },

  // ========== 部门模块 1-002-004-000 ==========
  DEPT_NAME_DUPLICATE: { code: 1_002_004_000, msg: '已经存在该名字的部门' },
  DEPT_PARENT_NOT_EXITS: { code: 1_002_004_001, msg: '父级部门不存在' },
  DEPT_NOT_FOUND: { code: 1_002_004_002, msg: '当前部门不存在' },
  DEPT_EXITS_CHILDREN: { code: 1_002_004_003, msg: '存在子部门，无法删除' },
  DEPT_PARENT_ERROR: { code: 1_002_004_004, msg: '不能设置自己为父部门' },
  DEPT_NOT_ENABLE: { code: 1_002_004_006, msg: '部门({})不处于开启状态，不允许选择' },
  DEPT_PARENT_IS_CHILD: { code: 1_002_004_007, msg: '不能设置自己的子部门为父部门' },
  DEPT_NOT_IN_SCOPE: { code: 1_002_004_008, msg: '部门({})不在数据权限范围内，禁止操作' },

  // ========== 岗位模块 1-002-005-000 ==========
  POST_NOT_FOUND: { code: 1_002_005_000, msg: '当前岗位不存在' },
  POST_NOT_ENABLE: { code: 1_002_005_001, msg: '岗位({}) 不处于开启状态，不允许选择' },
  POST_NAME_DUPLICATE: { code: 1_002_005_002, msg: '已经存在该名字的岗位' },
  POST_CODE_DUPLICATE: { code: 1_002_005_003, msg: '已经存在该标识的岗位' },

  // ========== 字典类型 1-002-006-000 ==========
  DICT_TYPE_NOT_EXISTS: { code: 1_002_006_001, msg: '当前字典类型不存在' },
  DICT_TYPE_NOT_ENABLE: { code: 1_002_006_002, msg: '字典类型不处于开启状态，不允许选择' },
  DICT_TYPE_NAME_DUPLICATE: { code: 1_002_006_003, msg: '已经存在该名字的字典类型' },
  DICT_TYPE_TYPE_DUPLICATE: { code: 1_002_006_004, msg: '已经存在该类型的字典类型' },
  DICT_TYPE_HAS_CHILDREN: { code: 1_002_006_005, msg: '无法删除，该字典类型还有字典数据' },

  // ========== 字典数据 1-002-007-000 ==========
  DICT_DATA_NOT_EXISTS: { code: 1_002_007_001, msg: '当前字典数据不存在' },
  DICT_DATA_NOT_ENABLE: { code: 1_002_007_002, msg: '字典数据({})不处于开启状态，不允许选择' },
  DICT_DATA_VALUE_DUPLICATE: { code: 1_002_007_003, msg: '已经存在该值的字典数据' },

  // ========== 通知公告 1-002-008-000 ==========
  NOTICE_NOT_FOUND: { code: 1_002_008_001, msg: '当前通知公告不存在' },

  // ========== 短信渠道 1-002-011-000 ==========
  SMS_CHANNEL_NOT_EXISTS: { code: 1_002_011_000, msg: '短信渠道不存在' },
  SMS_CHANNEL_DISABLE: { code: 1_002_011_001, msg: '短信渠道不处于开启状态，不允许选择' },
  SMS_CHANNEL_HAS_CHILDREN: { code: 1_002_011_002, msg: '无法删除，该短信渠道还有短信模板' },

  // ========== 短信模板 1-002-012-000 ==========
  SMS_TEMPLATE_NOT_EXISTS: { code: 1_002_012_000, msg: '短信模板不存在' },
  SMS_TEMPLATE_CODE_DUPLICATE: { code: 1_002_012_001, msg: '已经存在编码为【{}】的短信模板' },
  SMS_TEMPLATE_API_ERROR: { code: 1_002_012_002, msg: '短信 API 模板调用失败，原因是：{}' },
  SMS_TEMPLATE_API_AUDIT_CHECKING: { code: 1_002_012_003, msg: '短信 API 模版无法使用，原因：审批中' },
  SMS_TEMPLATE_API_AUDIT_FAIL: { code: 1_002_012_004, msg: '短信 API 模版无法使用，原因：审批不通过，{}' },
  SMS_TEMPLATE_API_NOT_FOUND: { code: 1_002_012_005, msg: '短信 API 模版无法使用，原因：模版不存在' },

  // ========== 短信发送 1-002-013-000 ==========
  SMS_SEND_MOBILE_NOT_EXISTS: { code: 1_002_013_000, msg: '手机号不存在' },
  SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS: { code: 1_002_013_001, msg: '模板参数({})缺失' },
  SMS_SEND_TEMPLATE_NOT_EXISTS: { code: 1_002_013_002, msg: '短信模板不存在' },

  // ========== 短信验证码 1-002-014-000 ==========
  SMS_CODE_NOT_FOUND: { code: 1_002_014_000, msg: '验证码不存在' },
  SMS_CODE_EXPIRED: { code: 1_002_014_001, msg: '验证码已过期' },
  SMS_CODE_USED: { code: 1_002_014_002, msg: '验证码已使用' },
  SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_DAY: { code: 1_002_014_004, msg: '超过每日短信发送数量' },
  SMS_CODE_SEND_TOO_FAST: { code: 1_002_014_005, msg: '短信发送过于频繁' },
  SMS_CODE_EXCEED_VALIDATE_MAXIMUM_QUANTITY: { code: 1_002_014_006, msg: '验证码错误次数过多，请重新获取' },
  SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_DAY: { code: 1_002_014_007, msg: '超过当前 IP 每日短信发送数量' },
  SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_HOUR: { code: 1_002_014_008, msg: '超过当前 IP 每小时短信发送数量' },

  // ========== 租户信息 1-002-015-000 ==========
  TENANT_NOT_EXISTS: { code: 1_002_015_000, msg: '租户不存在' },
  TENANT_DISABLE: { code: 1_002_015_001, msg: '名字为【{}】的租户已被禁用' },
  TENANT_EXPIRE: { code: 1_002_015_002, msg: '名字为【{}】的租户已过期' },
  TENANT_CAN_NOT_UPDATE_SYSTEM: { code: 1_002_015_003, msg: '系统租户不能进行修改、删除等操作！' },
  TENANT_NAME_DUPLICATE: { code: 1_002_015_004, msg: '名字为【{}】的租户已存在' },
  TENANT_WEBSITE_DUPLICATE: { code: 1_002_015_005, msg: '域名为【{}】的租户已存在' },

  // ========== 租户套餐 1-002-016-000 ==========
  TENANT_PACKAGE_NOT_EXISTS: { code: 1_002_016_000, msg: '租户套餐不存在' },
  TENANT_PACKAGE_USED: { code: 1_002_016_001, msg: '租户正在使用该套餐，请给租户重新设置套餐后再尝试删除' },
  TENANT_PACKAGE_DISABLE: { code: 1_002_016_002, msg: '名字为【{}】的租户套餐已被禁用' },
  TENANT_PACKAGE_NAME_DUPLICATE: { code: 1_002_016_003, msg: '已经存在该名字的租户套餐' },

  // ========== 社交用户 1-002-018-000 ==========
  SOCIAL_USER_AUTH_FAILURE: { code: 1_002_018_000, msg: '社交授权失败，原因是：{}' },
  SOCIAL_USER_NOT_FOUND: { code: 1_002_018_001, msg: '社交授权失败，找不到对应的用户' },
  SOCIAL_CLIENT_NOT_EXISTS: { code: 1_002_018_210, msg: '社交客户端不存在' },
  SOCIAL_CLIENT_UNIQUE: { code: 1_002_018_211, msg: '社交客户端已存在配置' },

  // ========== OAuth2 客户端 1-002-020-000 ==========
  OAUTH2_CLIENT_NOT_EXISTS: { code: 1_002_020_000, msg: 'OAuth2 客户端不存在' },
  OAUTH2_CLIENT_EXISTS: { code: 1_002_020_001, msg: 'OAuth2 客户端编号已存在' },
  OAUTH2_CLIENT_DISABLE: { code: 1_002_020_002, msg: 'OAuth2 客户端已禁用' },

  // ========== 邮箱账号 1-002-023-000 ==========
  MAIL_ACCOUNT_NOT_EXISTS: { code: 1_002_023_000, msg: '邮箱账号不存在' },
  MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS: { code: 1_002_023_001, msg: '无法删除，该邮箱账号还有邮件模板' },

  // ========== 邮件模版 1-002-024-000 ==========
  MAIL_TEMPLATE_NOT_EXISTS: { code: 1_002_024_000, msg: '邮件模版不存在' },
  MAIL_TEMPLATE_CODE_EXISTS: { code: 1_002_024_001, msg: '邮件模版 code({}) 已存在' },

  // ========== 邮件发送 1-002-025-000 ==========
  MAIL_SEND_TEMPLATE_PARAM_MISS: { code: 1_002_025_000, msg: '模板参数({})缺失' },
  MAIL_SEND_MAIL_NOT_EXISTS: { code: 1_002_025_001, msg: '邮箱不存在' },

  // ========== 站内信模版 1-002-026-000 ==========
  NOTIFY_TEMPLATE_NOT_EXISTS: { code: 1_002_026_000, msg: '站内信模版不存在' },
  NOTIFY_TEMPLATE_CODE_DUPLICATE: { code: 1_002_026_001, msg: '已经存在编码为【{}】的站内信模板' },

  // ========== 站内信发送 1-002-028-000 ==========
  NOTIFY_SEND_TEMPLATE_PARAM_MISS: { code: 1_002_028_000, msg: '模板参数({})缺失' },
} as const satisfies Record<string, ErrorCode>;
