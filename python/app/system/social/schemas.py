from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.web.request import Int32, Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import InEnum, NotEmpty, NotNull, assert_true
from app.system.enums import SOCIAL_TYPES
from app.system.social.provider import Source, scrub_json

# UserTypeEnum 的取值
USER_TYPES = (1, 2)
# 授权码与 state 在提交给平台前限制长度（Java 不限制；表里这两列是 varchar(256)）
AUTH_PARAM_MAX_CHARS = 256
AUTH_CODE_TOO_LONG = "授权码长度不能超过 256 个字符"
AUTH_STATE_TOO_LONG = "state 长度不能超过 256 个字符"


def within_auth_param_len(value: str | None) -> bool:
    """授权码、state 不超过 256 个字符（null 通过）。"""
    return value is None or len(value) <= AUTH_PARAM_MAX_CHARS


class SocialClientSaveReqVO(ReqModel):
    """管理后台 - 社交客户端创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotNull("应用名不能为空")] = None
    social_type: Annotated[int | None, Int32, NotNull("社交平台的类型不能为空"), InEnum(SOCIAL_TYPES)] = None
    user_type: Annotated[int | None, Int32, NotNull("用户类型不能为空"), InEnum(USER_TYPES)] = None
    client_id: Annotated[str | None, NotNull("客户端编号不能为空")] = None
    client_secret: Annotated[str | None, NotNull("客户端密钥不能为空")] = None
    agent_id: str | None = None
    public_key: str | None = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空"), InEnum(STATUS_VALUES)] = None

    @assert_true("agentId 不能为空")
    def is_agent_id_valid(self) -> bool:
        """企业微信要 agentId（StrUtil.isNotEmpty）。"""
        return self.social_type != Source.WECHAT_ENTERPRISE.value or bool(self.agent_id)

    @assert_true("publicKey 不能为空")
    def is_public_key_valid(self) -> bool:
        """支付宝小程序要 publicKey（StrUtil.isNotEmpty）。"""
        return self.social_type != Source.ALIPAY.value or bool(self.public_key)


class SocialClientRespVO(RespModel):
    """与 Java 一样返回密钥（编辑表单回显）。"""

    id: int
    name: str | None
    social_type: int
    user_type: int
    client_id: str | None
    client_secret: str | None
    agent_id: str | None
    public_key: str | None
    status: int
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> SocialClientRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            social_type=row["social_type"],
            user_type=row["user_type"],
            client_id=row["client_id"],
            client_secret=row["client_secret"],
            agent_id=row["agent_id"],
            public_key=row["public_key"],
            status=row["status"],
            create_time=row["create_time"],
        )


class _AuthCodeState(ReqModel):
    """社交授权码与 state 的长度（Python 与 Go、Rust 一样额外限制，见 python/AGENTS.md 第 13 节）。"""

    @assert_true(AUTH_CODE_TOO_LONG)
    def is_code_within_limit(self) -> bool:
        return within_auth_param_len(getattr(self, "code", None))

    @assert_true(AUTH_STATE_TOO_LONG)
    def is_state_within_limit(self) -> bool:
        return within_auth_param_len(getattr(self, "state", None))


class SocialUserBindReqVO(_AuthCodeState):
    """管理后台 - 社交绑定 Request VO。"""

    type: Annotated[int | None, Int32, NotNull("社交平台的类型不能为空"), InEnum(SOCIAL_TYPES)] = None
    code: Annotated[str | None, NotEmpty("授权码不能为空")] = None
    state: Annotated[str | None, NotEmpty("state 不能为空")] = None


class AuthSocialLoginReqVO(_AuthCodeState):
    """管理后台 - 社交绑定登录 Request VO（规则同 SocialUserBindReqVO）。"""

    type: Annotated[int | None, Int32, NotNull("社交平台的类型不能为空"), InEnum(SOCIAL_TYPES)] = None
    code: Annotated[str | None, NotEmpty("授权码不能为空")] = None
    state: Annotated[str | None, NotEmpty("state 不能为空")] = None


class SocialUserUnbindReqVO(ReqModel):
    """接口参数没有 @Valid，不校验。"""

    type: Annotated[int | None, Int32] = None
    openid: str | None = None


class SocialUserRespVO(RespModel):
    """绑定列表只填编号、类型、openid、昵称、头像，其余为 null（同 Java）。详情与分页不返回可复用的授权材料：token、
    code、state 为 null，原始数据去掉凭据字段、不是合法 JSON 时为 null（库里可能有 Java 写入的完整令牌）。"""

    id: int
    type: int
    openid: str | None
    token: str | None = None
    raw_token_info: str | None = None
    nickname: str | None
    avatar: str | None
    raw_user_info: str | None = None
    code: str | None = None
    state: str | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None

    @classmethod
    def of(cls, row: RowMapping) -> SocialUserRespVO:
        return cls(
            id=row["id"],
            type=row["type"],
            openid=row["openid"],
            raw_token_info=_scrubbed(row["raw_token_info"]),
            nickname=row["nickname"],
            avatar=row["avatar"],
            raw_user_info=_scrubbed(row["raw_user_info"]),
            create_time=row["create_time"],
            update_time=row["update_time"],
        )

    @classmethod
    def brief(cls, row: RowMapping) -> SocialUserRespVO:
        """get-bind-list 的精简信息。"""
        return cls(id=row["id"], type=row["type"], openid=row["openid"], nickname=row["nickname"], avatar=row["avatar"])


def _scrubbed(text: str | None) -> str | None:
    return None if text is None else scrub_json(text)
