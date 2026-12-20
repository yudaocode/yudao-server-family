"""社交平台授权，对应 JustAuth 1.16 的 AuthRequest 各平台实现与 Redis 版 AuthStateCache（规则同 Go 参照
`internal/system/social/provider`，与 Rust 一致）。本文件是共用流程：构造检查、授权地址、登录与平台请求；钉钉、
企业微信、公众号、小程序的分支在同包的 dingtalk、wecom、wechat_mp、wechat_mini_program。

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
import logging
from typing import Any

import httpx

from app.system.social.provider import dingtalk, wechat_mini_program, wechat_mp, wecom
from app.system.social.provider.codec import loads
from app.system.social.provider.http import (
    TOTAL_TIMEOUT,
    ResponseTooLargeError,
    build_url,
    describe,
    fetch,
    form_encode,
)
from app.system.social.provider.state import MAX_STATE_BYTES, StateStore
from app.system.social.provider.types import (
    STATUS_FAILURE,
    STATUS_ILLEGAL_CODE,
    STATUS_ILLEGAL_REDIRECT_URI,
    STATUS_ILLEGAL_STATE,
    STATUS_PARAMETER_INCOMPLETE,
    AuthError,
    AuthorizeUnsupportedError,
    AuthUser,
    Credentials,
    Source,
    failure,
    source_of,
    status_error,
)

logger = logging.getLogger(__name__)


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
        raise status_error(STATUS_PARAMETER_INCOMPLETE, "Parameter incomplete", source)
    if not source.ignore_check_redirect_uri and not redirect_uri.startswith(
        ("http://", "https://", "http%3A%2F%2F", "https%3A%2F%2F")
    ):
        raise status_error(STATUS_ILLEGAL_REDIRECT_URI, "Illegal redirect uri", source)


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
            url = dingtalk.authorize_url(client_id, redirect, state)
        elif source is Source.WECHAT_ENTERPRISE:
            url = wecom.authorize_url(client_id, credentials.agent_id, redirect, state)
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
            url = wechat_mp.authorize_url(client_id, redirect, state)
        await self._state_store().save(state, binding)
        return url

    async def login(
        self, source: Source, credentials: Credentials, redirect_uri: str, code: str, state: str, binding: str
    ) -> AuthUser:
        """JustAuth login：构造检查 → 校验 code → 校验 state（未忽略时）→ 换取令牌 → 获取用户。授权失败抛 AuthError；
        Redis 故障等其它错误按系统异常。state 的值等于 binding 时原子删除并通过，不等时不删除、不通过。"""
        check(source, credentials, redirect_uri)
        if code == "":
            raise status_error(STATUS_ILLEGAL_CODE, "Illegal code", source)
        if not source.ignore_check_state:
            # 服务端签发的 state 为 32 位十六进制，空值或超长的输入直接判非法，不查缓存
            ok = False
            if state != "" and len(state.encode("utf-8")) <= MAX_STATE_BYTES:
                ok = await self._state_store().consume(state, binding)
            if not ok:
                raise status_error(STATUS_ILLEGAL_STATE, "Illegal state", source)
        if source is Source.DINGTALK_V2:
            return await dingtalk.login(self._send, source, credentials, code)
        if source is Source.WECHAT_ENTERPRISE:
            return await wecom.login(self._send, source, credentials, code)
        if source is Source.WECHAT_MP:
            return await wechat_mp.login(self._send, source, credentials, code)
        if source is Source.WECHAT_MINI_PROGRAM:
            return await wechat_mini_program.login(self._send, source, credentials, code)
        # 构造时已因回调地址为空失败；回调地址非空时（仅授权地址接口）不会走到这里
        raise failure("暂不支持该平台的授权码登录", source)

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
            async with asyncio.timeout(TOTAL_TIMEOUT):
                status, data = await fetch(self._transport, method, target, request_headers, body)
        except ResponseTooLargeError as error:
            logger.warning(
                "[social] 请求社交平台失败", extra={"source": source.name, "status": status, "error": describe(error)}
            )
            raise failure("社交平台响应过大", source) from None
        except (httpx.HTTPError, OSError, TimeoutError) as error:
            logger.warning(
                "[social] 请求社交平台失败", extra={"source": source.name, "status": status, "error": describe(error)}
            )
            raise failure("请求社交平台失败", source) from None
        try:
            value = loads(data.decode("utf-8", "replace"))
        except ValueError:
            value = None
        if not isinstance(value, dict):
            logger.warning(
                "[social] 社交平台的响应不是 JSON 对象",
                extra={"source": source.name, "status": status, "length": len(data)},
            )
            raise failure("社交平台响应不是合法的 JSON", source)
        if not 200 <= status <= 299:
            logger.warning("[social] 社交平台返回非 2xx 状态", extra={"source": source.name, "status": status})
        return value
