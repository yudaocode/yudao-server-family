"""社交平台授权（期望值同 Go 参照 `internal/system/social/provider` 的 authorize_test、login_test、request_test、
sanitize_test）。平台请求经 httpx.MockTransport 记录与应答，base_override 指向本机地址、Host 头保留平台域名。

`fixtures/social_authorize_probe.txt` 由 JustAuth 1.16.7 实际生成（见 Go 参照 authorize_test.go 的说明），每行
case|client_id|agent_id|redirect_uri|state|authorize_url；JustAuth 不编码 client_id、agentid，这里（同 Go、Rust）编码，
期望里的原文替换为编码值，其它部分逐字符一致。
"""

from __future__ import annotations

import logging
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.system.social.provider import (
    MAX_RESPONSE_BYTES,
    MAX_STATE_BYTES,
    RAW_INFO_MAX_CHARS,
    STATUS_FAILURE,
    STATUS_ILLEGAL_CODE,
    STATUS_ILLEGAL_REDIRECT_URI,
    STATUS_ILLEGAL_STATE,
    STATUS_PARAMETER_INCOMPLETE,
    STATUS_UNIDENTIFIED_PLATFORM,
    AuthError,
    AuthorizeUnsupportedError,
    AuthToken,
    AuthUser,
    Credentials,
    SocialPlatform,
    Source,
    build_url,
    check,
    describe,
    fit_column,
    form_encode,
    get_int,
    get_string,
    just_auth_encode,
    loads,
    platform_error,
    prepare,
    query,
    raw_user_info_json,
    scrub_json,
    source_of,
)

PROBE = Path(__file__).parent / "fixtures" / "social_authorize_probe.txt"
BINDING = "1:2:20:7"
LOCAL_BASE = "http://127.0.0.1:9/"
PROBE_SOURCES = {
    "GITEE": Source.GITEE,
    "DINGTALK": Source.DINGTALK_V2,
    "WECHAT_ENTERPRISE": Source.WECHAT_ENTERPRISE,
    "WECHAT_MP": Source.WECHAT_MP,
    "WECHAT_OPEN": Source.WECHAT_OPEN,
    "QQ": Source.QQ,
    "WEIBO": Source.WEIBO,
}


class MemStore:
    """内存版 state 存储，语义同 RedisStateStore：值一致才删除并通过，不一致不消耗。"""

    def __init__(self, **data: str) -> None:
        self.data: dict[str, str] = dict(data)

    async def save(self, state: str, binding: str) -> None:
        self.data[state] = binding

    async def consume(self, state: str, binding: str) -> bool:
        if self.data.get(state) == binding:
            del self.data[state]
            return True
        return False


def state_store(state: str = "st") -> MemStore:
    """预置一个与 BINDING 对应的 state。"""
    return MemStore(**{state: BINDING})


Handler = Callable[[httpx.Request], httpx.Response]


class Fake:
    """代替各平台：记录每次请求的方法、路径与 Host 头，由 handler 应答。"""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.calls: list[str] = []
        self.hosts: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        self.hosts.append(request.headers["host"])
        return self.handler(request)

    def platform(self, store: MemStore | None = None) -> SocialPlatform:
        return SocialPlatform(store, LOCAL_BASE, httpx.MockTransport(self))

    def called(self, path: str) -> bool:
        return any(call.endswith(" " + path) for call in self.calls)


def json_response(body: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=body.encode(), headers={"Content-Type": "application/json"})


def _plain(body: str) -> Handler:
    return lambda _: httpx.Response(200, content=body.encode())


def require_query(request: httpx.Request, want: dict[str, str]) -> None:
    for key, value in want.items():
        assert request.url.params.get(key) == value, (request.url.path, key)


async def login(
    platform: SocialPlatform,
    source: Source,
    cred: Credentials,
    code: str,
    state: str,
    *,
    redirect: str = "",
    binding: str = BINDING,
) -> AuthUser:
    return await platform.login(source, cred, redirect, code, state, binding)


async def assert_auth_error(awaitable: Any, code: int, msg: str) -> None:
    with pytest.raises(AuthError) as caught:
        await awaitable
    assert (caught.value.code, caught.value.msg) == (code, msg)


# ---------- 授权地址 ----------


async def test_authorize_url_matches_just_auth_probe() -> None:
    seen: dict[str, int] = {}
    for line in PROBE.read_text(encoding="utf-8").splitlines():
        fields = line.split("|")
        assert len(fields) == 6, line
        name, client_id, agent_id, redirect, state, want = fields
        seen[name] = seen.get(name, 0) + 1
        want = want.replace("client_id=" + client_id, "client_id=" + form_encode(client_id), 1)
        want = want.replace("appid=" + client_id, "appid=" + form_encode(client_id), 1)
        want = want.replace("agentid=" + agent_id, "agentid=" + form_encode(agent_id), 1)
        store = MemStore()
        cred = Credentials(client_id=client_id, client_secret="secret", agent_id=agent_id)
        got = await SocialPlatform(store).authorize_url(PROBE_SOURCES[name], cred, redirect, state, "1:1:" + name)
        assert got == want, (name, redirect)
        assert store.data[state] == "1:1:" + name
    assert len(seen) == 7
    assert all(count == 4 for count in seen.values()), seen


async def test_authorize_url_unsupported_and_invalid() -> None:
    store = MemStore()
    platform = SocialPlatform(store)
    cred = Credentials(client_id="id", client_secret="s", agent_id="1", public_key="k")
    for source in (Source.WECHAT_MINI_PROGRAM, Source.ALIPAY):
        with pytest.raises(AuthorizeUnsupportedError):
            await platform.authorize_url(source, cred, "", "st", BINDING)
    assert store.data == {}, "不支持授权地址的平台不应写 state"
    await assert_auth_error(
        platform.authorize_url(Source.GITEE, cred, "ftp://x", "st", BINDING),
        STATUS_ILLEGAL_REDIRECT_URI,
        "Illegal redirect uri [GITEE]",
    )
    await assert_auth_error(
        platform.authorize_url(Source.DINGTALK_V2, Credentials(client_id="id", client_secret=""), "", "st", BINDING),
        STATUS_PARAMETER_INCOMPLETE,
        "Parameter incomplete [DINGTALK_V2]",
    )
    await assert_auth_error(
        platform.authorize_url(
            Source.WECHAT_ENTERPRISE, Credentials(client_id="id", client_secret="s"), "", "st", BINDING
        ),
        STATUS_PARAMETER_INCOMPLETE,
        "Parameter incomplete [WECHAT_ENTERPRISE]",
    )
    assert store.data == {}, "失败时不应写 state"


def test_check_redirect_uri_prefixes() -> None:
    cred = Credentials(client_id="id", client_secret="s")
    for uri in ("http://x", "https://x", "http%3A%2F%2Fx", "https%3A%2F%2Fx"):
        check(Source.GITEE, cred, uri)
    for uri in ("", "ftp://x", "HTTP://x"):
        with pytest.raises(AuthError) as caught:
            check(Source.GITEE, cred, uri)
        assert (caught.value.code, caught.value.msg) == (STATUS_ILLEGAL_REDIRECT_URI, "Illegal redirect uri [GITEE]")
    # 钉钉、企业微信、公众号、小程序、支付宝忽略回调地址
    for source in (Source.DINGTALK_V2, Source.WECHAT_MP, Source.WECHAT_MINI_PROGRAM, Source.ALIPAY):
        check(source, cred, "")


def test_social_type_mapping() -> None:
    names = {
        10: "GITEE",
        20: "DINGTALK_V2",
        30: "WECHAT_ENTERPRISE",
        31: "WECHAT_MP",
        32: "WECHAT_OPEN",
        34: "WECHAT_MINI_PROGRAM",
        40: "ALIPAY",
        50: "QQ",
        60: "WEIBO",
    }
    for social_type, name in names.items():
        source = source_of(social_type)
        assert source is not None and source.name == name and source.value == social_type
    assert source_of(99) is None


@pytest.mark.parametrize(
    ("source", "cred", "expected"),
    [
        (Source.GITEE, Credentials("a", "b"), True),
        (Source.GITEE, Credentials(" ", "b"), False),
        (Source.WECHAT_ENTERPRISE, Credentials("a", "b"), False),
        (Source.WECHAT_ENTERPRISE, Credentials("a", "b", agent_id="1"), True),
        (Source.ALIPAY, Credentials("a", "b"), False),
        (Source.ALIPAY, Credentials("a", "b", public_key="k"), True),
    ],
)
def test_credentials_complete(source: Source, cred: Credentials, expected: bool) -> None:
    assert cred.complete(source) is expected
    shown = repr(Credentials("a", "secret-b", public_key="key-pk"))
    assert "secret-b" not in shown and "key-pk" not in shown


def test_form_encode() -> None:
    assert form_encode("a b&c/中*~-._") == "a+b%26c%2F%E4%B8%AD*%7E-._"
    assert query("/p", [("code", "a b&c"), ("k", "中")]) == "/p?code=a+b%26c&k=%E4%B8%AD"
    assert build_url("https://a/b", [("x", "1"), ("y", "")]) == "https://a/b?x=1&y="
    assert build_url("https://a/b?x=1", [("scope", "all")]) == "https://a/b?x=1&scope=all"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("a b+c", "a%20b%2Bc"),
        ("https://x/?a=1&b=中", "https%3A%2F%2Fx%2F%3Fa%3D1%26b%3D%E4%B8%AD"),
        ("", ""),
        ("*-._~", "%2A-._%7E"),
    ],
)
def test_just_auth_encode_uses_percent20(value: str, expected: str) -> None:
    assert just_auth_encode(value) == expected


# ---------- 构造请求（Java buildAuthRequest 的平台部分） ----------

GOOD = Credentials(client_id="id", client_secret="s", agent_id="1", public_key="k")


@pytest.mark.parametrize(
    ("social_type", "cred", "redirect", "code", "msg"),
    [
        (99, GOOD, "https://example.com/cb", STATUS_FAILURE, "社交平台未开启"),
        (20, Credentials("id", " "), None, STATUS_FAILURE, "社交平台未配置"),
        (30, Credentials("id", "s"), None, STATUS_FAILURE, "社交平台未配置"),
        (40, Credentials("id", "s"), None, STATUS_FAILURE, "社交平台未配置"),
        (40, GOOD, None, STATUS_FAILURE, "暂不支持支付宝小程序授权"),
        (10, GOOD, None, STATUS_ILLEGAL_REDIRECT_URI, "Illegal redirect uri [GITEE]"),
        (50, GOOD, "ftp://x", STATUS_ILLEGAL_REDIRECT_URI, "Illegal redirect uri [QQ]"),
    ],
)
def test_prepare_errors(social_type: int, cred: Credentials, redirect: str | None, code: int, msg: str) -> None:
    with pytest.raises(AuthError) as caught:
        prepare(social_type, cred, redirect)
    assert (caught.value.code, caught.value.msg) == (code, msg)


def test_prepare_ignores_redirect_for_some_sources() -> None:
    for social_type in (20, 30, 31, 34):
        assert prepare(social_type, GOOD, None).value == social_type


async def test_authorize_then_login_gitee_and_mini() -> None:
    store = MemStore()
    platform = SocialPlatform(store)
    cred = Credentials("id", "s")
    got = await platform.authorize_url(Source.GITEE, cred, "https://example.com/cb", "st1", BINDING)
    assert got == (
        "https://gitee.com/oauth/authorize?response_type=code&client_id=id&redirect_uri=https://example.com/cb"
        "&state=st1&scope=user_info"
    )
    assert store.data["st1"] == BINDING
    # Gitee 带回调地址时仍不支持授权码登录
    await assert_auth_error(
        login(platform, Source.GITEE, cred, "code", "st1", redirect="https://example.com/cb"),
        STATUS_FAILURE,
        "暂不支持该平台的授权码登录 [GITEE]",
    )
    with pytest.raises(AuthorizeUnsupportedError):
        await platform.authorize_url(Source.WECHAT_MINI_PROGRAM, cred, "", "st2", BINDING)
    assert "st2" not in store.data


# ---------- 登录 ----------


async def test_ding_talk_login() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1.0/oauth2/userAccessToken":
            assert request.method == "POST" and request.headers["content-type"] == "application/json"
            assert request.content == (
                b'{"clientId":"cid","clientSecret":"sec","code":"the-code","grantType":"authorization_code"}'
            )
            return json_response('{"accessToken":"AT","refreshToken":"RT","expireIn":7200,"corpId":"corp"}')
        if request.url.path == "/v1.0/contact/users/me":
            assert request.headers["x-acs-dingtalk-access-token"] == "AT"
            return json_response(
                '{"openId":"oid","unionId":"uid","nick":"昵称","avatarUrl":"http://a/b.png","mobile":"1","code":"x"}'
            )
        return httpx.Response(404)

    fake = Fake(handle)
    user = await login(fake.platform(state_store()), Source.DINGTALK_V2, Credentials("cid", "sec"), "the-code", "st")
    assert (user.uuid, user.nickname, user.avatar) == ("uid", "昵称", "http://a/b.png")
    assert fake.hosts and all(host == "api.dingtalk.com" for host in fake.hosts), "应保留平台域名"
    assert user.token.raw_token_json() == (
        '{"accessToken":null,"expireIn":7200,"refreshToken":null,"refreshTokenExpireIn":0,"uid":null,"openId":"oid",'
        '"accessCode":null,"unionId":"uid","scope":null,"tokenType":null,"idToken":null,"macAlgorithm":null,'
        '"macKey":null,"code":null,"snapshotUser":false,"oauthToken":null,"oauthTokenSecret":null,"userId":null,'
        '"screenName":null,"oauthCallbackConfirmed":null,"username":null,"corpId":"corp"}'
    )
    assert user.token.access_token == "AT", "raw_token_json 不应修改原令牌"
    assert raw_user_info_json(user.raw_user_info) == (
        '{"avatarUrl":"http://a/b.png","mobile":"1","nick":"昵称","openId":"oid","unionId":"uid"}'
    )


async def test_ding_talk_errors_do_not_leak_platform_text() -> None:
    cred = Credentials("cid", "sec")
    fake = Fake(lambda _: json_response('{"code":"InvalidAuthenticationCode","message":"secret detail 1.2.3.4"}'))
    await assert_auth_error(
        login(fake.platform(state_store()), Source.DINGTALK_V2, cred, "c", "st"),
        STATUS_FAILURE,
        "社交平台返回错误（错误码 InvalidAuthenticationCode） [DINGTALK_V2]",
    )
    # 错误码含自由文本时省略
    fake = Fake(lambda _: json_response('{"code":"bad code, hint: [x]"}'))
    await assert_auth_error(
        login(fake.platform(state_store()), Source.DINGTALK_V2, cred, "c", "st"),
        STATUS_FAILURE,
        "社交平台返回错误 [DINGTALK_V2]",
    )


async def test_ding_talk_missing_user_id() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1.0/oauth2/userAccessToken":
            return json_response('{"accessToken":"AT"}')
        return json_response('{"nick":"n"}')

    user = await login(Fake(handle).platform(state_store()), Source.DINGTALK_V2, Credentials("cid", "sec"), "c", "st")
    # 由 service 报「未获取到用户标识」
    assert user.uuid == ""


@pytest.mark.parametrize("with_ticket", [False, True])
async def test_we_com_login(with_ticket: bool) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/cgi-bin/gettoken":
            require_query(request, {"corpid": "ww id", "corpsecret": "sec&1"})
            assert "corpid=ww+id&corpsecret=sec%261" in request.url.query.decode()
            return json_response('{"errcode":0,"errmsg":"ok","access_token":"AT","expires_in":7200}')
        if path == "/cgi-bin/user/getuserinfo":
            require_query(request, {"access_token": "AT", "code": "c&d"})
            if with_ticket:
                return json_response('{"errcode":0,"UserId":"zhang","user_ticket":"TICKET"}')
            return json_response('{"errcode":0,"UserId":"zhang"}')
        if path == "/cgi-bin/user/get":
            require_query(request, {"access_token": "AT", "userid": "zhang"})
            return json_response('{"errcode":0,"userid":"zhang","alias":"张","avatar":"http://a/1"}')
        if path == "/cgi-bin/auth/getuserdetail":
            require_query(request, {"access_token": "AT"})
            assert request.content == b'{"user_ticket":"TICKET"}'
            return json_response('{"errcode":0,"mobile":"13800000000","avatar":"http://a/2"}')
        return httpx.Response(404)

    fake = Fake(handle)
    cred = Credentials("ww id", "sec&1", agent_id="1000")
    user = await login(fake.platform(state_store()), Source.WECHAT_ENTERPRISE, cred, "c&d", "st")
    assert (user.uuid, user.nickname) == ("zhang", "张")
    assert (user.token.code, user.token.expire_in) == ("c&d", 7200)
    assert all(host == "qyapi.weixin.qq.com" for host in fake.hosts)
    assert fake.called("/cgi-bin/auth/getuserdetail") is with_ticket
    # 敏感信息覆盖同名键；头像在合并之后取（同 Go、Rust），与原始数据一致
    want_avatar = "http://a/2" if with_ticket else "http://a/1"
    assert user.avatar == want_avatar and user.raw_user_info["avatar"] == want_avatar


async def test_we_com_errors() -> None:
    cred = Credentials("ww", "sec", agent_id="1")
    fake = Fake(
        lambda _: json_response('{"errcode":40001,"errmsg":"invalid credential, hint: [abc], from ip: 1.2.3.4"}')
    )
    await assert_auth_error(
        login(fake.platform(state_store()), Source.WECHAT_ENTERPRISE, cred, "c", "st"),
        STATUS_FAILURE,
        "社交平台返回错误（错误码 40001） [WECHAT_ENTERPRISE]",
    )

    # 没有 UserId（如非企业成员）
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cgi-bin/gettoken":
            return json_response('{"errcode":0,"access_token":"AT"}')
        return json_response('{"errcode":0,"OpenId":"o","DeviceId":"d"}')

    fake = Fake(handle)
    await assert_auth_error(
        login(fake.platform(state_store()), Source.WECHAT_ENTERPRISE, cred, "c", "st"),
        STATUS_UNIDENTIFIED_PLATFORM,
        "Unidentified platform [WECHAT_ENTERPRISE]",
    )
    assert not fake.called("/cgi-bin/user/get"), "没有 UserId 时不应继续请求"


async def test_we_chat_mp_login() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sns/oauth2/access_token":
            require_query(request, {"appid": "wx1", "secret": "sec", "code": "c", "grant_type": "authorization_code"})
            return json_response(
                '{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID",'
                '"scope":"snsapi_userinfo","is_snapshotuser":1}'
            )
        require_query(request, {"access_token": "AT", "openid": "OID", "lang": "zh_CN"})
        return json_response('{"openid":"OID","nickname":"昵","headimgurl":"http://h","unionid":"UNION"}')

    fake = Fake(handle)
    user = await login(fake.platform(state_store()), Source.WECHAT_MP, Credentials("wx1", "sec"), "c", "st")
    assert (user.uuid, user.nickname, user.avatar) == ("OID", "昵", "http://h")
    assert user.token.union_id == "UNION" and user.token.snapshot_user
    assert fake.called("/sns/userinfo") and all(host == "api.weixin.qq.com" for host in fake.hosts)


async def test_we_chat_mp_snsapi_base_skips_user_info() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/sns/oauth2/access_token", "不应请求用户信息"
        return json_response(
            '{"access_token":"AT","expires_in":7200,"refresh_token":"RT","openid":"OID","scope":"snsapi_base"}'
        )

    user = await login(Fake(handle).platform(state_store()), Source.WECHAT_MP, Credentials("wx1", "sec"), "c", "st")
    assert (user.uuid, user.nickname, user.avatar) == ("OID", None, None)
    assert "uid" not in user.raw_user_info, "原始数据不输出 null"
    assert user.raw_user_info["accessToken"] == "AT"
    # 保存前脱敏：令牌本身不入库，键按字典序
    assert raw_user_info_json(user.raw_user_info) == (
        '{"expireIn":7200,"openId":"OID","refreshTokenExpireIn":0,"scope":"snsapi_base","snapshotUser":false}'
    )


@pytest.mark.parametrize(
    ("body", "code"),
    [('{"errcode":40029,"errmsg":"invalid code, rid: 6123"}', 40029), ('{"errcode":0,"errmsg":"ok"}', 0)],
)
async def test_we_chat_mp_errcode_always_fails(body: str, code: int) -> None:
    fake = Fake(lambda _: json_response(body))
    await assert_auth_error(
        login(fake.platform(state_store()), Source.WECHAT_MP, Credentials("wx1", "sec"), "c", "st"),
        code,
        f"社交平台返回错误（错误码 {code}）",
    )


async def test_we_chat_mini_program_login_ignores_state() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/sns/jscode2session"
        require_query(request, {"appid": "wxm", "secret": "sec", "js_code": "c", "grant_type": "authorization_code"})
        return json_response('{"openid":"OID","session_key":"SK","unionid":"UN"}')

    # 无 state、无存储也通过
    user = await login(
        Fake(handle).platform(None), Source.WECHAT_MINI_PROGRAM, Credentials("wxm", "sec"), "c", "", binding=""
    )
    assert (user.uuid, user.nickname, user.avatar, user.raw_user_info) == ("OID", "", "", None)
    assert (user.token.access_token, user.token.union_id) == ("SK", "UN")
    raw_token = user.token.raw_token_json()
    assert "SK" not in raw_token and '"accessToken":null' in raw_token and '"openId":"OID"' in raw_token
    assert raw_user_info_json(user.raw_user_info) == "null"

    fake = Fake(lambda _: json_response('{"errcode":40029,"errmsg":"invalid code"}'))
    await assert_auth_error(
        login(fake.platform(None), Source.WECHAT_MINI_PROGRAM, Credentials("wxm", "sec"), "c", "", binding=""),
        40029,
        "社交平台返回错误（错误码 40029）",
    )


async def test_login_pre_checks() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"不应请求平台: {request.url.path}")

    cred = Credentials("cid", "sec")
    store = state_store()
    platform = Fake(handle).platform(store)
    await assert_auth_error(
        login(platform, Source.DINGTALK_V2, cred, "", "st"), STATUS_ILLEGAL_CODE, "Illegal code [DINGTALK_V2]"
    )
    for state in ("", "other"):
        await assert_auth_error(
            login(platform, Source.DINGTALK_V2, cred, "c", state), STATUS_ILLEGAL_STATE, "Illegal state [DINGTALK_V2]"
        )
    # 上下文不符不消耗 state
    await assert_auth_error(
        login(platform, Source.DINGTALK_V2, cred, "c", "st", binding="9:2:20:7"),
        STATUS_ILLEGAL_STATE,
        "Illegal state [DINGTALK_V2]",
    )
    assert "st" in store.data, "上下文不符的请求不应消耗 state"
    # 超长 state 不查缓存：即使缓存里恰有该键也判非法且不消耗；恰好上限的仍正常消费
    long, edge = "s" * (MAX_STATE_BYTES + 1), "s" * MAX_STATE_BYTES
    store.data[long] = store.data[edge] = BINDING
    await assert_auth_error(
        login(platform, Source.DINGTALK_V2, cred, "c", long), STATUS_ILLEGAL_STATE, "Illegal state [DINGTALK_V2]"
    )
    assert long in store.data, "超长 state 不应查询或消耗缓存"
    await assert_auth_error(
        login(platform, Source.GITEE, cred, "c", edge, redirect="https://x/cb"),
        STATUS_FAILURE,
        "暂不支持该平台的授权码登录 [GITEE]",
    )
    assert edge not in store.data, "恰好上限的 state 应正常校验并消费"
    del store.data[long]
    # 没有回调地址的平台：Illegal redirect uri
    for source in (Source.GITEE, Source.WECHAT_OPEN, Source.QQ, Source.WEIBO):
        await assert_auth_error(
            login(platform, source, cred, "c", "st"),
            STATUS_ILLEGAL_REDIRECT_URI,
            f"Illegal redirect uri [{source.name}]",
        )
    # 凭据不全
    await assert_auth_error(
        login(platform, Source.DINGTALK_V2, Credentials("x", ""), "c", "st"),
        STATUS_PARAMETER_INCOMPLETE,
        "Parameter incomplete [DINGTALK_V2]",
    )
    # 支付宝：忽略回调地址与 state，仍不支持
    await assert_auth_error(
        login(platform, Source.ALIPAY, cred, "c", ""), STATUS_FAILURE, "暂不支持该平台的授权码登录 [ALIPAY]"
    )
    # 回调地址合法时 Gitee 也只能生成授权地址；state 校验通过后被消费
    await assert_auth_error(
        login(platform, Source.GITEE, cred, "c", "st", redirect="https://x/cb"),
        STATUS_FAILURE,
        "暂不支持该平台的授权码登录 [GITEE]",
    )
    assert "st" not in store.data
    # 一个 state 只能用一次
    await assert_auth_error(
        login(platform, Source.DINGTALK_V2, cred, "c", "st"), STATUS_ILLEGAL_STATE, "Illegal state [DINGTALK_V2]"
    )


async def test_login_without_state_store_fails() -> None:
    with pytest.raises(RuntimeError, match="state 存储未配置"):
        await login(SocialPlatform(None), Source.DINGTALK_V2, Credentials("a", "b"), "c", "st")


# ---------- 网络与响应 ----------


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


async def test_network_failure_and_non_json(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.system.social.provider")
    cred = Credentials("ww", "TOPSECRET", agent_id="1")
    # 真实连接一个已关闭的本机端口
    closed = SocialPlatform(state_store(), f"http://127.0.0.1:{_closed_port()}")
    await assert_auth_error(
        login(closed, Source.WECHAT_ENTERPRISE, cred, "CODE123", "st"),
        STATUS_FAILURE,
        "请求社交平台失败 [WECHAT_ENTERPRISE]",
    )
    assert caplog.records, "网络错误应写运行日志"
    logged = _logged(caplog)
    for leak in ("TOPSECRET", "CODE123", "corpsecret", "127.0.0.1:"):
        assert leak not in logged, leak

    # 非 JSON、非对象、尾部多余内容
    for body in ("<html>nope TOPSECRET</html>", "[1]", '"x"', "", '{"a":1} x', "NaN"):
        fake = Fake(_plain(body))
        await assert_auth_error(
            login(fake.platform(state_store()), Source.WECHAT_ENTERPRISE, cred, "c", "st"),
            STATUS_FAILURE,
            "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]",
        )
    assert "nope" not in _logged(caplog), "运行日志不应记录响应原文"


async def test_transport_error_text_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    """底层错误文本（可能含请求地址与密钥）不进日志，只记固定分类。"""
    caplog.set_level(logging.INFO, logger="app.system.social.provider")

    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"boom {request.url}", request=request)

    await assert_auth_error(
        login(Fake(handle).platform(state_store()), Source.WECHAT_ENTERPRISE, Credentials("ww", "S3", "1"), "c", "st"),
        STATUS_FAILURE,
        "请求社交平台失败 [WECHAT_ENTERPRISE]",
    )
    logged = _logged(caplog)
    assert "连接失败" in logged and "S3" not in logged and "boom" not in logged


async def test_redirects_are_not_followed(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.system.social.provider")
    cred = Credentials("ww", "s", agent_id="1")

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/evil":
            return json_response('{"errcode":0}')
        return httpx.Response(302, headers={"Location": "http://[::1%zz-LEAKED-LOCATION/"})

    fake = Fake(handle)
    await assert_auth_error(
        login(fake.platform(state_store()), Source.WECHAT_ENTERPRISE, cred, "c", "st"),
        STATUS_FAILURE,
        "社交平台响应不是合法的 JSON [WECHAT_ENTERPRISE]",
    )
    assert not fake.called("/evil"), "不应跟随重定向"
    logged = _logged(caplog)
    assert "LEAKED" not in logged and "302" in logged


async def test_non_success_status_and_large_body() -> None:
    """与 JustAuth 一样不看状态码：非 2xx 的 JSON 按平台错误码处理；响应体超过 8 MiB 为固定的「社交平台响应过大」。"""
    cred = Credentials("ww", "s", agent_id="1")
    fake = Fake(lambda _: json_response('{"errcode":40029,"errmsg":"invalid code, hint: [x]"}', 500))
    await assert_auth_error(
        login(fake.platform(state_store()), Source.WECHAT_ENTERPRISE, cred, "c", "st"),
        STATUS_FAILURE,
        "社交平台返回错误（错误码 40029） [WECHAT_ENTERPRISE]",
    )
    big = ('{"errcode":0,"pad":"' + "x" * MAX_RESPONSE_BYTES + '"}').encode()
    fake = Fake(lambda _: httpx.Response(200, content=big))
    await assert_auth_error(
        login(fake.platform(state_store()), Source.WECHAT_ENTERPRISE, cred, "c", "st"),
        STATUS_FAILURE,
        "社交平台响应过大 [WECHAT_ENTERPRISE]",
    )


def test_describe_uses_fixed_categories() -> None:
    request = httpx.Request("GET", "https://h/p?secret=TOPSECRET")
    refused = httpx.ConnectError("x 10.1.2.3:8443 TOPSECRET", request=request)
    refused.__cause__ = ConnectionRefusedError("refused 10.1.2.3")
    reset = httpx.ReadError("reset", request=request)
    dns = httpx.ConnectError("dns", request=request)
    dns.__cause__ = socket.gaierror("no such host h")
    cases: list[tuple[BaseException, str]] = [
        (refused, "连接被拒绝"),
        (reset, "连接被关闭"),
        (dns, "域名解析失败"),
        (httpx.ReadTimeout("t", request=request), "超时"),
        (TimeoutError(), "超时"),
        (httpx.ConnectError("x", request=request), "连接失败"),
        (httpx.UnsupportedProtocol("LEAK", request=request), "请求失败"),
    ]
    for error, expected in cases:
        got = describe(error)
        assert got == expected, (error, got)
        assert "TOPSECRET" not in got and "10.1.2.3" not in got


def test_getters() -> None:
    obj = loads('{"a":1,"b":"2","c":3.9,"d":null,"e":true,"f":"x","g":{"k":"<v>"},"h":99999999999}')
    assert get_string(obj, "a") == "1" and get_string(obj, "d") is None and get_string(obj, "missing") is None
    assert get_string(obj, "e") == "true" and get_string(obj, "g") == '{"k":"<v>"}'
    assert (get_int(obj, "b"), get_int(obj, "c"), get_int(obj, "missing"), get_int(obj, "f"), get_int(obj, "a")) == (
        2,
        3,
        0,
        0,
        1,
    )
    # Rust/Go 的 as i32 截断
    assert get_int(obj, "h") == 1215752191


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("40029", "社交平台返回错误（错误码 40029）"),
        ("Forbidden.AccessDenied_x-1", "社交平台返回错误（错误码 Forbidden.AccessDenied_x-1）"),
        ("invalid code, hint: [abc]", "社交平台返回错误"),
        ("错误", "社交平台返回错误"),
        ("a" * 65, "社交平台返回错误"),
        ("", "社交平台返回错误"),
        ("a" * 64, "社交平台返回错误（错误码 " + "a" * 64 + "）"),
        (None, "社交平台返回错误"),
    ],
)
def test_platform_error(code: str | None, expected: str) -> None:
    assert platform_error(code) == expected


# ---------- 原始数据脱敏 ----------


def test_raw_user_info_removes_credentials_recursively() -> None:
    value = loads(
        '{"accessToken":"a","refresh_token":"r","openId":"o","expireIn":7200,'
        '"nested":[{"session_key":"s","nick":"n"}],"code":"c","corpId":"x","User_Ticket":"t","Secret":"z",'
        '"mac_key":"m","idToken":"i"}'
    )
    assert raw_user_info_json(value) == '{"corpId":"x","expireIn":7200,"nested":[{"nick":"n"}],"openId":"o"}'
    assert "accessToken" in value, "不应修改入参"
    assert raw_user_info_json(None) == "null"


def test_raw_user_info_keeps_numbers_and_no_html_escape() -> None:
    value = loads('{"b":1.50,"a":"<x>&","big":12345678901234567890}')
    assert raw_user_info_json(value) == '{"a":"<x>&","b":1.50,"big":12345678901234567890}'


def test_oversized_json_is_replaced() -> None:
    assert raw_user_info_json({"nick": "x" * 2000}) == '{"truncated":true}'
    # 恰好 1024 个字符保留：{"k":"…"} 共 8 个固定字符
    assert "truncated" not in raw_user_info_json({"k": "中" * (RAW_INFO_MAX_CHARS - 8)})
    assert raw_user_info_json({"k": "中" * (RAW_INFO_MAX_CHARS - 7)}) == '{"truncated":true}'
    assert fit_column("ab") == "ab"


def test_scrub_json() -> None:
    assert scrub_json('{"accessToken":"a","unionId":"u"}') == '{"unionId":"u"}'
    assert scrub_json("null") == "null"
    for bad in ('{"accessToken":"a",', "", "{} x"):
        assert scrub_json(bad) is None, bad


def test_raw_token_json_nulls_credentials() -> None:
    token = AuthToken(
        access_token="a",
        refresh_token="r",
        id_token="i",
        access_code="ac",
        code="c",
        oauth_token="o",
        oauth_token_secret="os",
        mac_key="mk",
        open_id="oid",
        scope="sc",
        expire_in=5,
    )
    got = token.raw_token_json()
    for leak in ('"a"', '"r"', '"i"', '"ac"', '"c"', '"o"', '"os"', '"mk"'):
        assert leak not in got, leak
    assert got.startswith('{"accessToken":null,"expireIn":5,"refreshToken":null,')
    assert '"openId":"oid"' in got and '"scope":"sc"' in got
    assert got.endswith('"oauthCallbackConfirmed":null,"username":null,"corpId":null}')
    assert AuthToken(open_id="x" * 2000).raw_token_json() == '{"truncated":true}'
    assert "secret-a" not in repr(AuthToken(access_token="secret-a"))


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    """日志消息与 extra 字段（不含 Python 自带的记录属性）。"""
    builtin = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}
    parts: list[str] = []
    for record in caplog.records:
        parts.append(record.getMessage())
        parts.extend(f"{key}={value}" for key, value in record.__dict__.items() if key not in builtin)
    return "\n".join(parts)
