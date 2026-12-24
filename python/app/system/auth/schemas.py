from __future__ import annotations

from datetime import datetime
from typing import Annotated

from app.framework.web.request import Int32, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import (
    InEnum,
    Length,
    Mobile,
    NotBlank,
    NotEmpty,
    NotNull,
    Pattern,
    Size,
    assert_true,
)
from app.system.enums import SMS_SCENES, SOCIAL_TYPES
from app.system.social.schemas import AUTH_CODE_TOO_LONG, AUTH_STATE_TOO_LONG, within_auth_param_len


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
    social_type: Annotated[int | None, Int32, InEnum(SOCIAL_TYPES)] = None
    social_code: str | None = None
    social_state: str | None = None

    @assert_true("授权码不能为空")
    def is_social_code_valid(self) -> bool:
        return self.social_type is None or bool(self.social_code)

    @assert_true("授权 state 不能为空")
    def is_social_state(self) -> bool:
        return self.social_type is None or bool(self.social_state)

    @assert_true(AUTH_CODE_TOO_LONG)
    def is_social_code_within_limit(self) -> bool:
        """授权码与 state 的长度（Python 与 Go、Rust 一样额外限制，见 python/AGENTS.md 第 13 节）。"""
        return within_auth_param_len(self.social_code)

    @assert_true(AUTH_STATE_TOO_LONG)
    def is_social_state_within_limit(self) -> bool:
        return within_auth_param_len(self.social_state)


class AuthSmsSendReqVO(ReqModel):
    """管理后台 - 发送手机验证码 Request VO（含父类 CaptchaVerificationReqVO，captchaVerification 只在找回密码场景且
    开启验证码时校验，由 service 判断）。"""

    captcha_verification: str | None = None
    mobile: Annotated[str | None, NotEmpty("手机号不能为空"), Mobile("手机号格式不正确")] = None
    scene: Annotated[int | None, Int32, NotNull("发送场景不能为空"), InEnum(SMS_SCENES)] = None


class AuthSmsLoginReqVO(ReqModel):
    """管理后台 - 短信验证码的登录 Request VO。"""

    mobile: Annotated[str | None, NotEmpty("手机号不能为空"), Mobile("手机号格式不正确")] = None
    code: Annotated[str | None, NotEmpty("验证码不能为空")] = None


class AuthResetPasswordReqVO(ReqModel):
    """管理后台 - 短信重置账号密码 Request VO。"""

    password: Annotated[str | None, NotEmpty("密码不能为空"), Length(4, 16, "密码长度为 4-16 位")] = None
    mobile: Annotated[str | None, NotEmpty("手机号不能为空"), Mobile("手机号格式不正确")] = None
    code: Annotated[str | None, NotEmpty("手机手机短信验证码不能为空")] = None


class AuthRegisterReqVO(ReqModel):
    """管理后台 - Register Request VO（含父类 CaptchaVerificationReqVO，captchaVerification 只在开启验证码时按
    CodeEnableGroup 校验，由 service 判断）。"""

    captcha_verification: str | None = None
    username: Annotated[
        str | None,
        NotBlank("用户账号不能为空"),
        Length(4, 30, "用户账号长度为 4-30 个字符"),
        Pattern(r"^[a-zA-Z0-9]{4,30}$", "用户账号由 数字、字母 组成"),
    ] = None
    nickname: Annotated[str | None, NotBlank("用户昵称不能为空"), Size(30, "用户昵称长度不能超过 30 个字符")] = None
    password: Annotated[str | None, NotEmpty("密码不能为空"), Length(4, 16, "密码长度为 4-16 位")] = None


# AuthQrcodeConfirmReqVO、AuthQrcodePollReqVO 的 @Pattern
QRCODE_PATTERN = r"[a-f0-9]{32}"


class AuthQrcodeConfirmReqVO(ReqModel):
    """管理后台 - 手机确认扫码登录 Request VO。"""

    qrcode_id: Annotated[
        str | None, NotEmpty("二维码编号不能为空"), Pattern(QRCODE_PATTERN, "二维码编号格式不正确")
    ] = None


class AuthQrcodePollReqVO(AuthQrcodeConfirmReqVO):
    """管理后台 - 电脑轮询领取扫码登录结果 Request VO（继承 AuthQrcodeConfirmReqVO）。"""

    secret: Annotated[str | None, NotEmpty("领取凭证不能为空"), Pattern(QRCODE_PATTERN, "领取凭证格式不正确")] = None


class AuthLoginRespVO(RespModel):
    user_id: int
    access_token: str
    refresh_token: str
    expires_time: datetime


class AuthQrcodeCreateRespVO(RespModel):
    qrcode_id: str
    secret: str
    qr_content: str
    expires_in: int


class AuthQrcodePollRespVO(RespModel):
    """login 只在确认成功时返回，等待时为 null。"""

    status: int
    login: AuthLoginRespVO | None = None


class UserVO(RespModel):
    id: int
    nickname: str | None
    avatar: str | None
    dept_id: int | None
    username: str | None
    email: str | None


class MenuVO(RespModel):
    """登录用户的菜单信息；没有子菜单时 children 为 null。"""

    id: int
    parent_id: int
    name: str | None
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
