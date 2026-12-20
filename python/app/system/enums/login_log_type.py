"""登录日志类型，对应 Java LoginLogTypeEnum。"""

from __future__ import annotations

LOGIN_LOG_TYPE_USERNAME = 100  # 使用账号登录
LOGIN_LOG_TYPE_SOCIAL = 101  # 使用社交登录
LOGIN_LOG_TYPE_MOBILE = 103  # 使用手机登陆
LOGIN_LOG_TYPE_SMS = 104  # 使用短信登陆
LOGIN_LOG_TYPE_QRCODE = 105  # 使用扫码登录
LOGIN_LOG_TYPE_LOGOUT = 200  # 自己主动登出
LOGIN_LOG_TYPE_LOGOUT_DELETE = 202  # 强制退出（管理后台删除访问令牌）
