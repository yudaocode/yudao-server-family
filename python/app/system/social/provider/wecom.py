"""企业微信扫码（WECHAT_ENTERPRISE）的授权地址与换码登录。"""

from __future__ import annotations

from typing import Any

from app.system.social.provider.codec import dumps
from app.system.social.provider.http import Send, build_url, form_encode, get_int, get_string, platform_error, query
from app.system.social.provider.types import (
    STATUS_UNIDENTIFIED_PLATFORM,
    AuthToken,
    AuthUser,
    Credentials,
    Source,
    failure,
    status_error,
)

_HOST = "qyapi.weixin.qq.com"


def authorize_url(client_id: str, agent_id: str, redirect: str, state: str) -> str:
    return build_url(
        "https://open.work.weixin.qq.com/wwopen/sso/qrConnect",
        [
            ("appid", client_id),
            ("agentid", form_encode(agent_id)),
            ("redirect_uri", redirect),
            ("state", state),
            ("lang", "zh"),
        ],
    )


async def _get(send: Send, source: Source, path: str, params: list[tuple[str, str]]) -> dict[str, Any]:
    obj = await send(source, "GET", _HOST, query(path, params), {})
    _check(obj, source)
    return obj


async def login(send: Send, source: Source, credentials: Credentials, code: str) -> AuthUser:
    obj = await _get(
        send,
        source,
        "/cgi-bin/gettoken",
        [("corpid", credentials.client_id), ("corpsecret", credentials.client_secret)],
    )
    token = AuthToken(access_token=get_string(obj, "access_token"), expire_in=get_int(obj, "expires_in"), code=code)
    access_token = token.access_token or ""
    info = await _get(send, source, "/cgi-bin/user/getuserinfo", [("access_token", access_token), ("code", code)])
    if "UserId" not in info:
        raise status_error(STATUS_UNIDENTIFIED_PLATFORM, "Unidentified platform", source)
    user_id = get_string(info, "UserId") or ""
    user_ticket = get_string(info, "user_ticket") or ""
    detail = await _get(send, source, "/cgi-bin/user/get", [("access_token", access_token), ("userid", user_id)])
    if user_ticket:
        sensitive = await send(
            source,
            "POST",
            _HOST,
            query("/cgi-bin/auth/getuserdetail", [("access_token", access_token)]),
            {},
            dumps({"user_ticket": user_ticket}),
        )
        _check(sensitive, source)
        detail.update(sensitive)
    return AuthUser(
        uuid=user_id,
        nickname=get_string(detail, "alias"),
        avatar=get_string(detail, "avatar"),
        token=token,
        raw_user_info=detail,
    )


def _check(obj: dict[str, Any], source: Source) -> None:
    """AbstractAuthWeChatEnterpriseRequest#checkResponse：errcode 非 0 时失败。"""
    errcode = get_int(obj, "errcode")
    if "errcode" in obj and errcode != 0:
        raise failure(platform_error(str(errcode)), source)
