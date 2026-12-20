"""微信公众号（WECHAT_MP）的授权地址与换码登录。"""

from __future__ import annotations

from typing import Any

from app.system.social.provider.http import (
    Send,
    build_url,
    get_int,
    get_string,
    just_auth_encode,
    platform_error,
    query,
)
from app.system.social.provider.types import AuthError, AuthToken, AuthUser, Credentials, Source

_HOST = "api.weixin.qq.com"


def authorize_url(client_id: str, redirect: str, state: str) -> str:
    return build_url(
        "https://open.weixin.qq.com/connect/oauth2/authorize",
        [
            ("appid", client_id),
            ("redirect_uri", just_auth_encode(redirect)),
            ("response_type", "code"),
            ("scope", "snsapi_userinfo"),
            ("state", state + "#wechat_redirect"),
        ],
    )


async def login(send: Send, source: Source, credentials: Credentials, code: str) -> AuthUser:
    obj = await send(
        source,
        "GET",
        _HOST,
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
    _check(obj)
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
    user = await send(
        source,
        "GET",
        _HOST,
        query("/sns/userinfo", [("access_token", token.access_token or ""), ("openid", open_id), ("lang", "zh_CN")]),
        {},
    )
    _check(user)
    if "unionid" in user:
        token.union_id = get_string(user, "unionid")
    return AuthUser(
        uuid=open_id,
        nickname=get_string(user, "nickname"),
        avatar=get_string(user, "headimgurl"),
        token=token,
        raw_user_info=user,
    )


def _check(obj: dict[str, Any]) -> None:
    """AuthWeChatMpRequest#checkResponse：只要有 errcode 就失败（包括 0），错误码取平台的，文案无后缀。"""
    if "errcode" in obj:
        errcode = get_int(obj, "errcode")
        raise AuthError(errcode, platform_error(str(errcode)))
