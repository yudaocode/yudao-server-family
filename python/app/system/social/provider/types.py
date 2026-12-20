"""社交平台、凭据、授权错误与 JustAuth 的令牌、用户模型。"""

from __future__ import annotations

import dataclasses
import enum
import json
from dataclasses import dataclass, field
from typing import Any

from app.system.social.provider.codec import dumps, fit_column

# JustAuth AuthResponseStatus 中用到的项
STATUS_FAILURE = 5000
STATUS_PARAMETER_INCOMPLETE = 5002
STATUS_UNIDENTIFIED_PLATFORM = 5005
STATUS_ILLEGAL_REDIRECT_URI = 5006
STATUS_ILLEGAL_CODE = 5008
STATUS_ILLEGAL_STATE = 5009


class Source(enum.Enum):
    """社交平台（JustAuth AuthDefaultSource），值为 Java SocialTypeEnum 的类型，名字为错误文案的后缀。"""

    GITEE = 10
    DINGTALK_V2 = 20
    WECHAT_ENTERPRISE = 30
    WECHAT_MP = 31
    WECHAT_OPEN = 32
    WECHAT_MINI_PROGRAM = 34
    ALIPAY = 40
    QQ = 50
    WEIBO = 60

    @property
    def ignore_check_redirect_uri(self) -> bool:
        """yaml 的 ignore-check-redirect-uri（小程序另由 Java AuthRequestFactory 强制打开）。"""
        return self in _IGNORE_REDIRECT

    @property
    def ignore_check_state(self) -> bool:
        return self in (Source.WECHAT_MINI_PROGRAM, Source.ALIPAY)


_IGNORE_REDIRECT = frozenset(
    (Source.DINGTALK_V2, Source.WECHAT_ENTERPRISE, Source.WECHAT_MP, Source.WECHAT_MINI_PROGRAM, Source.ALIPAY)
)


def source_of(social_type: int) -> Source | None:
    try:
        return Source(social_type)
    except ValueError:
        return None


@dataclass(frozen=True)
class Credentials:
    """社交客户端的凭据（system_social_client 的 client_id、client_secret、agent_id、public_key），repr 不含密钥。"""

    client_id: str
    client_secret: str = field(repr=False)
    agent_id: str = ""
    public_key: str = field(default="", repr=False)

    def complete(self, source: Source) -> bool:
        """Java buildAuthRequest：客户端编号、密钥非空白；企业微信还要 agentId，支付宝还要公钥。"""
        ok = bool(self.client_id.strip()) and bool(self.client_secret.strip())
        if source is Source.WECHAT_ENTERPRISE:
            ok = ok and bool(self.agent_id.strip())
        if source is Source.ALIPAY:
            ok = ok and bool(self.public_key.strip())
        return ok


class AuthError(Exception):
    """授权失败，对应 JustAuth 失败的 AuthResponse。msg 已带 ` [SOURCE]` 后缀（JustAuth 带时），service 按
    SOCIAL_USER_AUTH_FAILURE 把它作为原因返回，code 只用于日志。"""

    def __init__(self, code: int, msg: str) -> None:
        super().__init__(msg)
        self.code = code
        self.msg = msg


class AuthorizeUnsupportedError(Exception):
    """小程序、支付宝没有授权地址（JustAuth 抛 UnsupportedOperationException）。"""


def status_error(code: int, msg: str, source: Source) -> AuthError:
    return AuthError(code, f"{msg} [{source.name}]")


def failure(msg: str, source: Source) -> AuthError:
    """new AuthException(errorMsg, source)。"""
    return status_error(STATUS_FAILURE, msg, source)


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


@dataclass
class AuthToken:
    """JustAuth AuthToken，字段按 Jackson 的声明顺序。含令牌，不要写进日志。"""

    access_token: str | None = field(default=None, repr=False)
    expire_in: int = 0
    refresh_token: str | None = field(default=None, repr=False)
    refresh_token_expire_in: int = 0
    uid: str | None = None
    open_id: str | None = None
    access_code: str | None = field(default=None, repr=False)
    union_id: str | None = None
    scope: str | None = None
    token_type: str | None = None
    id_token: str | None = field(default=None, repr=False)
    mac_algorithm: str | None = None
    mac_key: str | None = field(default=None, repr=False)
    code: str | None = field(default=None, repr=False)
    snapshot_user: bool = False
    oauth_token: str | None = field(default=None, repr=False)
    oauth_token_secret: str | None = field(default=None, repr=False)
    user_id: str | None = None
    screen_name: str | None = None
    oauth_callback_confirmed: bool | None = None
    username: str | None = None
    corp_id: str | None = None

    def items(self) -> list[tuple[str, Any]]:
        """（JSON 名, 值）按声明顺序。"""
        return [(_camel(item.name), getattr(self, item.name)) for item in dataclasses.fields(self)]

    def raw_token_json(self) -> str:
        """保存用的令牌 JSON（raw_token_info）：访问令牌、刷新令牌、idToken、accessCode、code、oauthToken(Secret)、
        macKey 置为 null，字段按 Jackson 顺序且输出 null，超过列宽存 {"truncated":true}。不修改自身。"""
        scrubbed = dataclasses.replace(
            self,
            access_token=None,
            refresh_token=None,
            id_token=None,
            access_code=None,
            code=None,
            oauth_token=None,
            oauth_token_secret=None,
            mac_key=None,
        )
        text = "{" + ",".join(json.dumps(key) + ":" + dumps(value) for key, value in scrubbed.items()) + "}"
        return fit_column(text)


@dataclass
class AuthUser:
    """JustAuth AuthUser 中保存到社交用户的项。含令牌，不要写进日志。

    uuid 为平台用户标识（openid），平台没给时为空串，service 按 Java 报「未获取到用户标识」；nickname、avatar 为 None
    表示平台没给（保存时不更新），小程序为空串；raw_user_info 为平台返回的用户数据（数字保留原文），小程序为 None。"""

    uuid: str
    nickname: str | None
    avatar: str | None
    token: AuthToken = field(repr=False)
    raw_user_info: Any = field(default=None, repr=False)
