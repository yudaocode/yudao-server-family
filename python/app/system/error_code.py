"""System 错误码，数值和文案与 Java ErrorCodeConstants 一致（本阶段用到的部分），以及登录相关的枚举取值。"""

from __future__ import annotations

from app.framework.exception import ErrorCode

# ========== AUTH 模块 1-002-000-000 ==========
AUTH_LOGIN_BAD_CREDENTIALS = ErrorCode(1_002_000_000, "登录失败，账号密码不正确")
AUTH_LOGIN_USER_DISABLED = ErrorCode(1_002_000_001, "登录失败，账号被禁用")
AUTH_LOGIN_CAPTCHA_CODE_ERROR = ErrorCode(1_002_000_004, "验证码不正确，原因：{}")

# ========== 租户信息 1-002-015-000 ==========
TENANT_NOT_EXISTS = ErrorCode(1_002_015_000, "租户不存在")
TENANT_DISABLE = ErrorCode(1_002_015_001, "名字为【{}】的租户已被禁用")
TENANT_EXPIRE = ErrorCode(1_002_015_002, "名字为【{}】的租户已过期")

# ========== OAuth2 客户端 1-002-020-000 ==========
OAUTH2_CLIENT_NOT_EXISTS = ErrorCode(1_002_020_000, "OAuth2 客户端不存在")
OAUTH2_CLIENT_DISABLE = ErrorCode(1_002_020_002, "OAuth2 客户端已禁用")

# CommonStatusEnum
STATUS_ENABLE = 0
STATUS_DISABLE = 1

# LoginLogTypeEnum
LOGIN_LOG_TYPE_USERNAME = 100
LOGIN_LOG_TYPE_LOGOUT = 200

# LoginResultEnum
LOGIN_RESULT_SUCCESS = 0
LOGIN_RESULT_BAD_CREDENTIALS = 10
LOGIN_RESULT_USER_DISABLED = 20
LOGIN_RESULT_CAPTCHA_CODE_ERROR = 31

# MenuTypeEnum 与菜单根节点
MENU_TYPE_BUTTON = 3
MENU_ID_ROOT = 0

# RoleCodeEnum
ROLE_CODE_SUPER_ADMIN = "super_admin"

# OAuth2ClientConstants.CLIENT_ID_DEFAULT
OAUTH2_CLIENT_ID_DEFAULT = "default"

# SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）
SOCIAL_TYPES = (10, 20, 30, 31, 32, 34, 40, 50, 60)
