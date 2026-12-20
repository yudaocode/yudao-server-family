"""钉钉（新版 DINGTALK_V2）的授权地址与换码登录。"""

from __future__ import annotations

from app.system.social.provider.codec import dumps
from app.system.social.provider.http import Send, build_url, get_int, get_string, platform_error
from app.system.social.provider.types import AuthToken, AuthUser, Credentials, Source, failure


def authorize_url(client_id: str, redirect: str, state: str) -> str:
    return build_url(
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


async def login(send: Send, source: Source, credentials: Credentials, code: str) -> AuthUser:
    host = "api.dingtalk.com"
    body = dumps(
        {
            "grantType": "authorization_code",
            "clientId": credentials.client_id,
            "clientSecret": credentials.client_secret,
            "code": code,
        }
    )
    obj = await send(source, "POST", host, "/v1.0/oauth2/userAccessToken", {}, body)
    if "accessToken" not in obj:
        raise failure(platform_error(get_string(obj, "code")), source)
    token = AuthToken(
        access_token=get_string(obj, "accessToken"),
        refresh_token=get_string(obj, "refreshToken"),
        expire_in=get_int(obj, "expireIn"),
        corp_id=get_string(obj, "corpId"),
    )
    user = await send(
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
