"""社交平台授权，对应 JustAuth 1.16 的 AuthRequest 各平台实现与 Redis 版 AuthStateCache（规则同 Go 参照
`internal/system/social/provider`，与 Rust 一致）。

- 支持钉钉（新版 DINGTALK_V2）、企业微信扫码、微信公众号、微信小程序的授权码登录，以及 Gitee、微信开放平台、QQ、微博的
  授权地址生成（这四个平台没有 yaml 的 ignore-check-redirect-uri，登录、绑定时回调地址为空，与 Java 一样在构造请求时
  报 Illegal redirect uri）。支付宝小程序不支持，由 service 拒绝。
- 授权 state 写入 Redis `social_auth_state:{state}`，24 小时过期，值为租户、用户类型、平台与社交客户端；登录、绑定时
  值与本次请求一致才原子删除（Lua 比较并删除），一个 state 只能用一次，上下文不符的请求不通过也不消耗它。
- 服务端请求的查询参数都做 URL 编码（JustAuth 原样拼接）；授权地址中的 client_id、agentid 编码，回调地址按 JustAuth
  原样（公众号编码）。
- 平台返回的错误只给本地文案与平台错误码，平台的 message/errmsg 原文不进入返回与日志；网络错误与非 JSON 响应给本地
  文案，运行日志只记固定分类、状态码与长度。平台请求不跟随重定向、不读代理环境变量。
"""

from __future__ import annotations

import asyncio
import dataclasses
import enum
import json
import logging
import re
import socket
import ssl
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from redis.asyncio import Redis

logger = logging.getLogger(__name__)

# 授权 state 的缓存键前缀与有效期（yaml justauth.cache.prefix、timeout: 24h）
STATE_KEY_PREFIX = "social_auth_state:"
STATE_TTL_SECONDS = 24 * 60 * 60
# 登录回传 state 的长度上限（字节）。超过时不查缓存，按 Illegal state 处理
MAX_STATE_BYTES = 128
# 单个响应体读取上限
MAX_RESPONSE_BYTES = 8 << 20
# 原始数据列（raw_token_info、raw_user_info）保存的最大字符数
RAW_INFO_MAX_CHARS = 1024
TRUNCATED_JSON = '{"truncated":true}'
_PLATFORM_CODE_MAX_CHARS = 64
_CONNECT_TIMEOUT = 10.0
_TOTAL_TIMEOUT = 30.0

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


def _status_error(code: int, msg: str, source: Source) -> AuthError:
    return AuthError(code, f"{msg} [{source.name}]")


def _failure(msg: str, source: Source) -> AuthError:
    """new AuthException(errorMsg, source)。"""
    return _status_error(STATUS_FAILURE, msg, source)


# ---------- JSON ----------


class _Number(str):
    """JSON 数字的原文（同 Go json.Number），写回时照原文输出。"""

    __slots__ = ()


def _reject_constant(name: str) -> Any:
    raise ValueError(f"不支持的 JSON 常量 {name}")


_DECODER = json.JSONDecoder(parse_int=_Number, parse_float=_Number, parse_constant=_reject_constant)
_JSON_SPACES = " \t\n\r"


def loads(text: str) -> Any:
    """解析一个 JSON 值，数字保留原文；前后只允许空白（Go Decoder 后接 Token 为 EOF）。失败抛 ValueError。"""
    start = len(text) - len(text.lstrip(_JSON_SPACES))
    value, end = _DECODER.raw_decode(text, start)
    if text[end:].strip(_JSON_SPACES):
        raise ValueError("JSON 值之后有多余内容")
    return value


def dumps(value: Any) -> str:
    """紧凑 JSON，不转义 <、>、&（同 Jackson）；对象的键按字典序（同 Go 的 map），数字原文照写。"""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, _Number):
        return str.__str__(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(dumps(item) for item in value) + "]"
    if isinstance(value, dict):
        items = sorted(value.items())
        return "{" + ",".join(json.dumps(key, ensure_ascii=False) + ":" + dumps(item) for key, item in items) + "}"
    raise TypeError(f"不支持的 JSON 值 {type(value).__name__}")


# ---------- 令牌与用户 ----------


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


# 令牌与原始数据里不保存、不返回的凭据字段（比较时忽略大小写与下划线）
_CREDENTIAL_KEYS = frozenset(
    (
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "accesscode",
        "code",
        "oauthtoken",
        "oauthtokensecret",
        "sessionkey",
        "mackey",
        "userticket",
        "token",
        "secret",
    )
)


def _is_credential_key(key: str) -> bool:
    return key.replace("_", "").lower() in _CREDENTIAL_KEYS


def _scrub(value: Any) -> None:
    """递归删除凭据字段，原地修改。"""
    if isinstance(value, dict):
        for key in [key for key in value if _is_credential_key(key)]:
            del value[key]
        for item in value.values():
            _scrub(item)
    elif isinstance(value, list):
        for item in value:
            _scrub(item)


def fit_column(text: str) -> str:
    """超过列宽（RAW_INFO_MAX_CHARS 个字符）时返回 {"truncated":true}，不存截断后不合法的半个 JSON。"""
    return TRUNCATED_JSON if len(text) > RAW_INFO_MAX_CHARS else text


def raw_user_info_json(value: Any) -> str:
    """保存用的用户数据 JSON（raw_user_info）：递归删除凭据字段，键按字典序，None 为 null，超过列宽存
    {"truncated":true}。不修改入参。"""
    copied = loads(dumps(value))
    _scrub(copied)
    return fit_column(dumps(copied))


def scrub_json(text: str) -> str | None:
    """返回给管理端的原始数据：是合法 JSON 时去掉凭据字段，否则为 None（库里可能有 Java 写入的完整令牌）。"""
    try:
        value = loads(text)
    except ValueError:
        return None
    _scrub(value)
    return dumps(value)


# ---------- state ----------


class StateStore(Protocol):
    """授权 state 的存取。绑定值为「租户:用户类型:平台:社交客户端编号」，consume 只在值与 binding 一致时删除并返回
    True，不一致时既不通过也不消耗。"""

    async def save(self, state: str, binding: str) -> None: ...

    async def consume(self, state: str, binding: str) -> bool: ...


# 原子比较并删除：并发的同一 state 只有一个请求取到
_CONSUME_SCRIPT = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end"


class RedisStateStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save(self, state: str, binding: str) -> None:
        await self._redis.set(STATE_KEY_PREFIX + state, binding, ex=STATE_TTL_SECONDS)

    async def consume(self, state: str, binding: str) -> bool:
        deleted = await self._redis.eval(_CONSUME_SCRIPT, 1, STATE_KEY_PREFIX + state, binding)
        return int(deleted) == 1


# ---------- 编码 ----------

_FORM_SAFE = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789*-._")


def form_encode(value: str) -> str:
    """application/x-www-form-urlencoded（同 Rust form_urlencoded）：字母数字与 `*-._` 保留，空格为 `+`。"""
    parts: list[str] = []
    for byte in value.encode("utf-8"):
        if byte in _FORM_SAFE:
            parts.append(chr(byte))
        elif byte == 0x20:
            parts.append("+")
        else:
            parts.append(f"%{byte:02X}")
    return "".join(parts)


def just_auth_encode(value: str) -> str:
    """JustAuth 1.16.7 GlobalAuthUtils#urlEncode：URLEncoder.encode(UTF-8) 后把 `+` 换成 `%20`、`*` 换成 `%2A`。只有
    公众号授权地址的 redirect_uri 用它。"""
    return form_encode(value).replace("+", "%20").replace("*", "%2A")


def query(path: str, params: list[tuple[str, str]]) -> str:
    """服务端请求的查询串（编码）。"""
    return path + "?" + "&".join(form_encode(key) + "=" + form_encode(value) for key, value in params)


def build_url(base: str, params: list[tuple[str, str]]) -> str:
    """JustAuth UrlBuilder#build()：按添加顺序拼接，空值输出为 `key=`，不编码。"""
    separator = "&" if "?" in base else "?"
    return base + separator + "&".join(f"{key}={value}" for key, value in params)


def _default_authorize(base: str, client_id: str, redirect: str, state: str, scope: str) -> str:
    """AuthDefaultRequest#authorize 加 scope。"""
    url = build_url(
        base, [("response_type", "code"), ("client_id", client_id), ("redirect_uri", redirect), ("state", state)]
    )
    return build_url(url, [("scope", scope)])


def prepare(social_type: int, credentials: Credentials, redirect_uri: str | None) -> Source:
    """Java buildAuthRequest 的平台部分（同 Go provider.NewRequest）：平台 → 凭据完整 → 支付宝不支持 → JustAuth 构造
    检查。失败抛 AuthError，service 按授权失败返回其文案。"""
    source = source_of(social_type)
    if source is None:
        raise AuthError(STATUS_FAILURE, "社交平台未开启")
    if not credentials.complete(source):
        raise AuthError(STATUS_FAILURE, "社交平台未配置")
    if source is Source.ALIPAY:
        raise AuthError(STATUS_FAILURE, "暂不支持支付宝小程序授权")
    check(source, credentials, redirect_uri or "")
    return source


def check(source: Source, credentials: Credentials, redirect_uri: str) -> None:
    """JustAuth 构造器：AuthChecker.isSupportedAuth 与 checkConfig，失败抛 AuthError。"""
    supported = credentials.client_id != "" and credentials.client_secret != ""
    if supported and source is Source.WECHAT_ENTERPRISE:
        supported = credentials.agent_id != ""
    if not supported:
        raise _status_error(STATUS_PARAMETER_INCOMPLETE, "Parameter incomplete", source)
    if not source.ignore_check_redirect_uri and not redirect_uri.startswith(
        ("http://", "https://", "http%3A%2F%2F", "https%3A%2F%2F")
    ):
        raise _status_error(STATUS_ILLEGAL_REDIRECT_URI, "Illegal redirect uri", source)


# ---------- 平台响应的取值 ----------

_INT_TEXT = re.compile(r"[+-]?[0-9]+", re.ASCII)
_INT64 = (-(2**63), 2**63 - 1)


def _int32(value: int) -> int:
    """截断成 int32（Rust/Go 的 as i32）。"""
    return (value + 2**31) % 2**32 - 2**31


def get_string(obj: dict[str, Any], key: str) -> str | None:
    """fastjson getString：字符串原样，其它标量转文本，对象与数组写成 JSON，null、缺失为 None。"""
    value = obj.get(key)
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return str.__str__(value)
    return dumps(value)


def get_int(obj: dict[str, Any], key: str) -> int:
    """fastjson getIntValue：数字取整数部分（超出 int64 饱和后截断成 int32），数字文本解析，其它为 0。"""
    value = obj.get(key)
    if isinstance(value, _Number):
        text = str.__str__(value)
        if _INT_TEXT.fullmatch(text) and _INT64[0] <= int(text) <= _INT64[1]:
            return _int32(int(text))
        number = float(text)
        if number != number or number in (float("inf"), float("-inf")):
            return 0
        wide = _INT64[1] if number >= 2**63 else _INT64[0] if number <= -(2**63) else int(number)
        return _int32(wide)
    if isinstance(value, str):
        text = value.strip()
        if _INT_TEXT.fullmatch(text) and -(2**31) <= int(text) <= 2**31 - 1:
            return int(text)
    return 0


def platform_error(code: str | None) -> str:
    """平台返回的错误：只给本地文案与平台错误码，不带平台的 message/errmsg 原文。错误码只保留由字母、数字与 `._-`
    组成且不超过 64 个字符的。"""
    if code is not None and _PLATFORM_CODE.fullmatch(code):
        return f"社交平台返回错误（错误码 {code}）"
    return "社交平台返回错误"


_PLATFORM_CODE = re.compile(rf"[A-Za-z0-9._-]{{1,{_PLATFORM_CODE_MAX_CHARS}}}", re.ASCII)


class _ResponseTooLargeError(Exception):
    pass


def describe(error: BaseException) -> str:
    """网络错误的固定分类，只用于运行日志。不输出底层错误文本：其中可能有请求地址（查询串含密钥、令牌与授权码）、
    本端与远端地址，或平台可控的内容。"""
    if isinstance(error, _ResponseTooLargeError):
        return "响应体超过上限"
    if isinstance(error, TimeoutError | httpx.TimeoutException):
        return "超时"
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return "证书校验失败"
        if isinstance(current, ssl.SSLError):
            return "TLS 握手失败"
        if isinstance(current, socket.gaierror):
            return "域名解析失败"
        if isinstance(current, ConnectionRefusedError):
            return "连接被拒绝"
        if isinstance(current, ConnectionResetError | httpx.RemoteProtocolError | httpx.ReadError):
            return "连接被关闭"
        current = current.__cause__ or current.__context__
    if isinstance(error, httpx.ConnectError):
        return "连接失败"
    return "请求失败"


# ---------- 客户端 ----------


class SocialPlatform:
    """社交平台客户端。state 为 None 时登录、生成授权地址按系统异常（state 存储未配置）。

    base_override 为测试开关：所有请求改发到该地址（如 `http://127.0.0.1:8080`），路径与查询串不变，Host 头保留平台
    域名。transport 供单元测试替换 HTTP 传输层。"""

    def __init__(
        self,
        state: StateStore | None,
        base_override: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._state = state
        self._base = base_override.rstrip("/")
        self._transport = transport

    def _state_store(self) -> StateStore:
        if self._state is None:
            raise RuntimeError("社交授权 state 存储未配置")
        return self._state

    async def authorize_url(
        self, source: Source, credentials: Credentials, redirect_uri: str, state: str, binding: str
    ) -> str:
        """生成授权地址并把 state 写入缓存。构造检查失败抛 AuthError；小程序、支付宝抛 AuthorizeUnsupportedError
        （此时不写缓存）；Redis 故障按系统异常。"""
        check(source, credentials, redirect_uri)
        client_id, redirect = form_encode(credentials.client_id), redirect_uri
        if source in (Source.WECHAT_MINI_PROGRAM, Source.ALIPAY):
            raise AuthorizeUnsupportedError(source.name)
        if source is Source.GITEE:
            url = _default_authorize("https://gitee.com/oauth/authorize", client_id, redirect, state, "user_info")
        elif source is Source.QQ:
            url = _default_authorize(
                "https://graph.qq.com/oauth2.0/authorize", client_id, redirect, state, "get_user_info"
            )
        elif source is Source.WEIBO:
            url = _default_authorize("https://api.weibo.com/oauth2/authorize", client_id, redirect, state, "all")
        elif source is Source.DINGTALK_V2:
            url = build_url(
                "https://login.dingtalk.com/oauth2/challenge.htm",
                [
                    ("response_type", "code"),
                    ("client_id", client_id),
                    ("scope", "openid"),
                    ("redirect_uri", redirect),
                    ("prompt", "consent"),
                    ("org_type", ""),
                    ("corpId", ""),
                    ("exclusiveLogin", "false"),
                    ("exclusiveCorpId", ""),
                    ("state", state),
                ],
            )
        elif source is Source.WECHAT_ENTERPRISE:
            url = build_url(
                "https://open.work.weixin.qq.com/wwopen/sso/qrConnect",
                [
                    ("appid", client_id),
                    ("agentid", form_encode(credentials.agent_id)),
                    ("redirect_uri", redirect),
                    ("state", state),
                    ("lang", "zh"),
                ],
            )
        elif source is Source.WECHAT_OPEN:
            url = build_url(
                "https://open.weixin.qq.com/connect/qrconnect",
                [
                    ("response_type", "code"),
                    ("appid", client_id),
                    ("redirect_uri", redirect),
                    ("scope", "snsapi_login"),
                    ("state", state),
                ],
            )
        else:  # WECHAT_MP
            url = build_url(
                "https://open.weixin.qq.com/connect/oauth2/authorize",
                [
                    ("appid", client_id),
                    ("redirect_uri", just_auth_encode(redirect)),
                    ("response_type", "code"),
                    ("scope", "snsapi_userinfo"),
                    ("state", state + "#wechat_redirect"),
                ],
            )
        await self._state_store().save(state, binding)
        return url

    async def login(
        self, source: Source, credentials: Credentials, redirect_uri: str, code: str, state: str, binding: str
    ) -> AuthUser:
        """JustAuth login：构造检查 → 校验 code → 校验 state（未忽略时）→ 换取令牌 → 获取用户。授权失败抛 AuthError；
        Redis 故障等其它错误按系统异常。state 的值等于 binding 时原子删除并通过，不等时不删除、不通过。"""
        check(source, credentials, redirect_uri)
        if code == "":
            raise _status_error(STATUS_ILLEGAL_CODE, "Illegal code", source)
        if not source.ignore_check_state:
            # 服务端签发的 state 为 32 位十六进制，空值或超长的输入直接判非法，不查缓存
            ok = False
            if state != "" and len(state.encode("utf-8")) <= MAX_STATE_BYTES:
                ok = await self._state_store().consume(state, binding)
            if not ok:
                raise _status_error(STATUS_ILLEGAL_STATE, "Illegal state", source)
        if source is Source.DINGTALK_V2:
            return await self._ding_talk_login(source, credentials, code)
        if source is Source.WECHAT_ENTERPRISE:
            return await self._we_com_login(source, credentials, code)
        if source is Source.WECHAT_MP:
            return await self._we_chat_mp_login(source, credentials, code)
        if source is Source.WECHAT_MINI_PROGRAM:
            return await self._we_chat_mini_login(source, credentials, code)
        # 构造时已因回调地址为空失败；回调地址非空时（仅授权地址接口）不会走到这里
        raise _failure("暂不支持该平台的授权码登录", source)

    # ---------- 钉钉（新版） ----------

    async def _ding_talk_login(self, source: Source, credentials: Credentials, code: str) -> AuthUser:
        host = "api.dingtalk.com"
        body = dumps(
            {
                "grantType": "authorization_code",
                "clientId": credentials.client_id,
                "clientSecret": credentials.client_secret,
                "code": code,
            }
        )
        obj = await self._send(source, "POST", host, "/v1.0/oauth2/userAccessToken", {}, body)
        if "accessToken" not in obj:
            raise _failure(platform_error(get_string(obj, "code")), source)
        token = AuthToken(
            access_token=get_string(obj, "accessToken"),
            refresh_token=get_string(obj, "refreshToken"),
            expire_in=get_int(obj, "expireIn"),
            corp_id=get_string(obj, "corpId"),
        )
        user = await self._send(
            source, "GET", host, "/v1.0/contact/users/me", {"x-acs-dingtalk-access-token": token.access_token or ""}
        )
        token.open_id = get_string(user, "openId")
        token.union_id = get_string(user, "unionId")
        return AuthUser(
            uuid=get_string(user, "unionId") or "",
            nickname=get_string(user, "nick"),
            avatar=get_string(user, "avatarUrl"),
            token=token,
            raw_user_info=user,
        )

    # ---------- 企业微信（扫码） ----------

    async def _we_com_get(self, source: Source, path: str, params: list[tuple[str, str]]) -> dict[str, Any]:
        obj = await self._send(source, "GET", "qyapi.weixin.qq.com", query(path, params), {})
        _we_com_check(obj, source)
        return obj

    async def _we_com_login(self, source: Source, credentials: Credentials, code: str) -> AuthUser:
        obj = await self._we_com_get(
            source,
            "/cgi-bin/gettoken",
            [("corpid", credentials.client_id), ("corpsecret", credentials.client_secret)],
        )
        token = AuthToken(access_token=get_string(obj, "access_token"), expire_in=get_int(obj, "expires_in"), code=code)
        access_token = token.access_token or ""
        info = await self._we_com_get(
            source, "/cgi-bin/user/getuserinfo", [("access_token", access_token), ("code", code)]
        )
        if "UserId" not in info:
            raise _status_error(STATUS_UNIDENTIFIED_PLATFORM, "Unidentified platform", source)
        user_id = get_string(info, "UserId") or ""
        user_ticket = get_string(info, "user_ticket") or ""
        detail = await self._we_com_get(
            source, "/cgi-bin/user/get", [("access_token", access_token), ("userid", user_id)]
        )
        if user_ticket:
            sensitive = await self._send(
                source,
                "POST",
                "qyapi.weixin.qq.com",
                query("/cgi-bin/auth/getuserdetail", [("access_token", access_token)]),
                {},
                dumps({"user_ticket": user_ticket}),
            )
            _we_com_check(sensitive, source)
            detail.update(sensitive)
        return AuthUser(
            uuid=user_id,
            nickname=get_string(detail, "alias"),
            avatar=get_string(detail, "avatar"),
            token=token,
            raw_user_info=detail,
        )

    # ---------- 微信公众号 ----------

    async def _we_chat_mp_login(self, source: Source, credentials: Credentials, code: str) -> AuthUser:
        host = "api.weixin.qq.com"
        obj = await self._send(
            source,
            "GET",
            host,
            query(
                "/sns/oauth2/access_token",
                [
                    ("appid", credentials.client_id),
                    ("secret", credentials.client_secret),
                    ("code", code),
                    ("grant_type", "authorization_code"),
                ],
            ),
            {},
        )
        _we_chat_mp_check(obj)
        token = AuthToken(
            access_token=get_string(obj, "access_token"),
            refresh_token=get_string(obj, "refresh_token"),
            expire_in=get_int(obj, "expires_in"),
            open_id=get_string(obj, "openid"),
            scope=get_string(obj, "scope"),
            snapshot_user=get_int(obj, "is_snapshotuser") == 1,
        )
        open_id = token.open_id or ""
        if token.scope and "snsapi_userinfo" not in token.scope:
            # snsapi_base：不取用户信息。fastjson 序列化令牌：不输出 null，键按字母排序（保存前再去掉凭据字段）
            raw = {key: value for key, value in token.items() if value is not None}
            return AuthUser(uuid=open_id, nickname=None, avatar=None, token=token, raw_user_info=raw)
        user = await self._send(
            source,
            "GET",
            host,
            query(
                "/sns/userinfo", [("access_token", token.access_token or ""), ("openid", open_id), ("lang", "zh_CN")]
            ),
            {},
        )
        _we_chat_mp_check(user)
        if "unionid" in user:
            token.union_id = get_string(user, "unionid")
        return AuthUser(
            uuid=open_id,
            nickname=get_string(user, "nickname"),
            avatar=get_string(user, "headimgurl"),
            token=token,
            raw_user_info=user,
        )

    # ---------- 微信小程序 ----------

    async def _we_chat_mini_login(self, source: Source, credentials: Credentials, code: str) -> AuthUser:
        obj = await self._send(
            source,
            "GET",
            "api.weixin.qq.com",
            query(
                "/sns/jscode2session",
                [
                    ("appid", credentials.client_id),
                    ("secret", credentials.client_secret),
                    ("js_code", code),
                    ("grant_type", "authorization_code"),
                ],
            ),
            {},
        )
        errcode = get_int(obj, "errcode")
        if errcode != 0:
            raise AuthError(errcode, platform_error(str(errcode)))
        open_id = get_string(obj, "openid")
        return AuthUser(
            uuid=open_id or "",
            nickname="",
            avatar="",
            token=AuthToken(
                open_id=open_id, union_id=get_string(obj, "unionid"), access_token=get_string(obj, "session_key")
            ),
        )

    # ---------- HTTP ----------

    async def _send(
        self,
        source: Source,
        method: str,
        host: str,
        path_and_query: str,
        headers: dict[str, str],
        body: str | None = None,
    ) -> dict[str, Any]:
        """请求平台并解析为 JSON 对象。与 JustAuth（只取响应体）一样不看 HTTP 状态码：非 2xx 的 JSON 响应照常按平台
        错误码处理，非 JSON（含 3xx、HTML 错误页）为「社交平台响应不是合法的 JSON」。"""
        target = (self._base or "https://" + host) + path_and_query
        request_headers = {"Host": host, **headers}
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        status = 0
        try:
            async with asyncio.timeout(_TOTAL_TIMEOUT):
                status, data = await self._fetch(method, target, request_headers, body)
        except _ResponseTooLargeError as error:
            logger.warning(
                "[social] 请求社交平台失败", extra={"source": source.name, "status": status, "error": describe(error)}
            )
            raise _failure("社交平台响应过大", source) from None
        except (httpx.HTTPError, OSError, TimeoutError) as error:
            logger.warning(
                "[social] 请求社交平台失败", extra={"source": source.name, "status": status, "error": describe(error)}
            )
            raise _failure("请求社交平台失败", source) from None
        try:
            value = loads(data.decode("utf-8", "replace"))
        except ValueError:
            value = None
        if not isinstance(value, dict):
            logger.warning(
                "[social] 社交平台的响应不是 JSON 对象",
                extra={"source": source.name, "status": status, "length": len(data)},
            )
            raise _failure("社交平台响应不是合法的 JSON", source)
        if not 200 <= status <= 299:
            logger.warning("[social] 社交平台返回非 2xx 状态", extra={"source": source.name, "status": status})
        return value

    async def _fetch(self, method: str, target: str, headers: dict[str, str], body: str | None) -> tuple[int, bytes]:
        """发送请求，返回状态码与不超过上限的响应体。不跟随重定向、不读代理与 netrc 环境（trust_env=False）。"""
        timeout = httpx.Timeout(_TOTAL_TIMEOUT, connect=_CONNECT_TIMEOUT)
        inner = self._transport or httpx.AsyncHTTPTransport(trust_env=False)
        async with (
            httpx.AsyncClient(
                transport=_DropLocationTransport(inner), trust_env=False, follow_redirects=False, timeout=timeout
            ) as client,
            client.stream(
                method, target, headers=headers, content=None if body is None else body.encode("utf-8")
            ) as response,
        ):
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise _ResponseTooLargeError
                chunks.append(chunk)
            return response.status_code, b"".join(chunks)


class _DropLocationTransport(httpx.AsyncBaseTransport):
    """在传输层去掉响应的 Location（同 Go）：httpx 不跟随重定向时也会解析它，无法解析时抛出的错误带原文；去掉后 3xx
    按普通响应处理（非 JSON 失败），也就不可能被跟随。"""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self._inner.handle_async_request(request)
        if "location" in response.headers:
            del response.headers["location"]
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


def _we_com_check(obj: dict[str, Any], source: Source) -> None:
    """AbstractAuthWeChatEnterpriseRequest#checkResponse：errcode 非 0 时失败。"""
    errcode = get_int(obj, "errcode")
    if "errcode" in obj and errcode != 0:
        raise _failure(platform_error(str(errcode)), source)


def _we_chat_mp_check(obj: dict[str, Any]) -> None:
    """AuthWeChatMpRequest#checkResponse：只要有 errcode 就失败（包括 0），错误码取平台的，文案无后缀。"""
    if "errcode" in obj:
        errcode = get_int(obj, "errcode")
        raise AuthError(errcode, platform_error(str(errcode)))
