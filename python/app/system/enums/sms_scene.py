"""短信验证码发送场景，对应 Java SmsSceneEnum。"""

from __future__ import annotations

SMS_SCENE_MEMBER_LOGIN = 1  # 会员用户 - 手机号登陆
SMS_SCENE_MEMBER_UPDATE_MOBILE = 2  # 会员用户 - 修改手机
SMS_SCENE_MEMBER_UPDATE_PASSWORD = 3  # 会员用户 - 修改密码
SMS_SCENE_MEMBER_RESET_PASSWORD = 4  # 会员用户 - 忘记密码
SMS_SCENE_MEMBER_REGISTER = 5  # 会员用户 - 手机号注册
SMS_SCENE_ADMIN_LOGIN = 21  # 后台用户 - 手机号登录
SMS_SCENE_ADMIN_REGISTER = 22  # 后台用户 - 手机号注册
SMS_SCENE_ADMIN_RESET_PASSWORD = 23  # 后台用户 - 忘记密码
# 场景对应的短信模板编码
SMS_SCENE_TEMPLATE_CODES = {
    SMS_SCENE_MEMBER_LOGIN: "user-sms-login",
    SMS_SCENE_MEMBER_UPDATE_MOBILE: "user-update-mobile",
    SMS_SCENE_MEMBER_UPDATE_PASSWORD: "user-update-password",
    SMS_SCENE_MEMBER_RESET_PASSWORD: "user-reset-password",
    SMS_SCENE_MEMBER_REGISTER: "user-sms-register",
    SMS_SCENE_ADMIN_LOGIN: "admin-sms-login",
    SMS_SCENE_ADMIN_REGISTER: "admin-sms-register",
    SMS_SCENE_ADMIN_RESET_PASSWORD: "admin-reset-password",
}
SMS_SCENES = tuple(SMS_SCENE_TEMPLATE_CODES)
