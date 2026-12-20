"""登录结果，对应 Java LoginResultEnum。"""

from __future__ import annotations

LOGIN_RESULT_SUCCESS = 0  # 成功
LOGIN_RESULT_BAD_CREDENTIALS = 10  # 账号或密码不正确
LOGIN_RESULT_USER_DISABLED = 20  # 用户被禁用
LOGIN_RESULT_CAPTCHA_NOT_FOUND = 30  # 图片验证码不存在
LOGIN_RESULT_CAPTCHA_CODE_ERROR = 31  # 图片验证码不正确
