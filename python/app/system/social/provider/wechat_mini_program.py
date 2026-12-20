"""微信小程序（WECHAT_MINI_PROGRAM）：只有换码登录（jscode2session），没有授权地址。"""

from __future__ import annotations

from app.system.social.provider.http import Send, get_int, get_string, platform_error, query
from app.system.social.provider.types import AuthError, AuthToken, AuthUser, Credentials, Source


async def login(send: Send, source: Source, credentials: Credentials, code: str) -> AuthUser:
    obj = await send(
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
