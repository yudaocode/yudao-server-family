from __future__ import annotations

from datetime import datetime
from typing import Annotated

from app.framework.web.request import JavaInteger, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import InEnum, Length, NotEmpty, Pattern, assert_true
from app.system.error_code import SOCIAL_TYPES


class AuthLoginReqVO(ReqModel):
    """管理后台 - 账号密码登录 Request VO。校验与文案取自 Java AuthLoginReqVO（含父类 CaptchaVerificationReqVO，
    captchaVerification 只在开启验证码时按 CodeEnableGroup 校验，由 service 判断）。"""

    captcha_verification: str | None = None
    username: Annotated[
        str | None,
        NotEmpty("登录账号不能为空"),
        Length(4, 30, "账号长度为 4-30 位"),
        Pattern(r"^[a-zA-Z0-9]{4,30}$", "账号格式为数字以及字母"),
    ] = None
    password: Annotated[str | None, NotEmpty("密码不能为空"), Length(4, 16, "密码长度为 4-16 位")] = None
    social_type: Annotated[int | None, JavaInteger, InEnum(SOCIAL_TYPES)] = None
    social_code: str | None = None
    social_state: str | None = None

    @assert_true("授权码不能为空")
    def is_social_code_valid(self) -> bool:
        return self.social_type is None or bool(self.social_code)

    @assert_true("授权 state 不能为空")
    def is_social_state(self) -> bool:
        return self.social_type is None or bool(self.social_state)


class AuthLoginRespVO(RespModel):
    user_id: int
    access_token: str
    refresh_token: str
    expires_time: datetime


class UserVO(RespModel):
    id: int
    nickname: str
    avatar: str | None
    dept_id: int | None
    username: str
    email: str | None


class MenuVO(RespModel):
    """登录用户的菜单信息；没有子菜单时 children 为 null。"""

    id: int
    parent_id: int
    name: str
    path: str | None
    component: str | None
    component_name: str | None
    icon: str | None
    visible: bool
    keep_alive: bool
    always_show: bool
    children: list[MenuVO] | None = None


class AuthPermissionInfoRespVO(RespModel):
    user: UserVO
    roles: list[str]
    permissions: list[str]
    menus: list[MenuVO]
