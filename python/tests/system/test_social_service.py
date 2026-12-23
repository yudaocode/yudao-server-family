"""社交客户端与社交用户的纯函数部分（期望值同 Go 参照 `internal/system/social/social_test.go`）：凭据指纹、
接续记录的键、state 绑定、授权码与 state 的长度、@AssertTrue、响应不返回授权材料。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, cast

import pytest
from sqlalchemy.dialects import mysql

from app.framework.common.exception import ServiceException
from app.framework.tenant import TenantScope
from app.framework.web.validation import first_violation
from app.system.auth.schemas import AuthLoginReqVO
from app.system.social import repository
from app.system.social.provider import Credentials, SocialPlatform, Source
from app.system.social.schemas import (
    AUTH_CODE_TOO_LONG,
    AUTH_STATE_TOO_LONG,
    AuthSocialLoginReqVO,
    SocialClientSaveReqVO,
    SocialUserBindReqVO,
    SocialUserRespVO,
    within_auth_param_len,
)
from app.system.social.service import (
    SocialService,
    _BuiltRequest,
    client_fingerprint,
    continuation_key,
    state_binding,
)


def _client(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": 1,
        "name": "a",
        "client_id": "id",
        "client_secret": "secret",
        "agent_id": None,
        "public_key": None,
        "status": 0,
    }
    return {**row, **overrides}


def test_client_fingerprint() -> None:
    """指纹随凭据变化，不随名称、状态变化；字段按长度前缀拼接，挪动边界不会撞上；空串与 null 相同。"""
    base = client_fingerprint(_client())
    assert client_fingerprint(_client(name="b", status=1)) == base
    assert client_fingerprint(_client(agent_id="", public_key="")) == base
    for change in (
        {"id": 2},
        {"client_id": "id2"},
        {"client_secret": "secret2"},
        {"agent_id": "1"},
        {"public_key": "k"},
        {"client_id": "ids", "client_secret": "ecret"},
    ):
        assert client_fingerprint(_client(**change)) != base, change
    assert len(base) == 64 and "secret" not in base


def test_continuation_key() -> None:
    """按租户、用户类型、平台区分，授权码与 state 只以摘要出现；拼接边界不同的两组得到不同的键。"""
    key = continuation_key(1, 2, 20, "code-x", "state-y")
    assert key.startswith("social_auth_continuation:1:2:20:") and "code-x" not in key and "state-y" not in key
    for other in (
        continuation_key(2, 2, 20, "code-x", "state-y"),
        continuation_key(1, 1, 20, "code-x", "state-y"),
        continuation_key(1, 2, 30, "code-x", "state-y"),
        continuation_key(1, 2, 20, "code-xs", "tate-y"),
    ):
        assert other != key


def test_state_binding() -> None:
    assert state_binding(TenantScope.of(7), 2, 20, 9) == "7:2:20:9"


def test_auth_param_len() -> None:
    """长度上限按字符 256（null 通过）。"""
    assert within_auth_param_len(None) and within_auth_param_len("码" * 256)
    assert not within_auth_param_len("a" * 257)


@pytest.mark.parametrize("model", [SocialUserBindReqVO, AuthSocialLoginReqVO])
def test_code_state_validation(model: type[SocialUserBindReqVO] | type[AuthSocialLoginReqVO]) -> None:
    assert first_violation(model(type=20, code="a" * 257, state="s")) == AUTH_CODE_TOO_LONG
    assert first_violation(model(type=20, code="c", state="a" * 257)) == AUTH_STATE_TOO_LONG
    assert first_violation(model(type=20, code="码" * 256, state="s" * 256)) is None
    # 字段规则先于长度
    assert first_violation(model(type=None, code="a" * 257, state="s")) == "社交平台的类型不能为空"
    assert first_violation(model(type=99, code="c", state="s")) == (
        "必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]"
    )
    assert first_violation(model(type=20, code="", state="s")) == "授权码不能为空"
    assert first_violation(model(type=20, code="c", state="")) == "state 不能为空"


def test_login_req_social_validation() -> None:
    """AuthLoginReqVO：带 socialType 时授权码、state 不能为空（Java @AssertTrue），且不超过 256 个字符。"""
    base: dict[str, Any] = {"username": "admin", "password": "admin123"}
    assert first_violation(AuthLoginReqVO(**base)) is None
    assert first_violation(AuthLoginReqVO(**base, social_type=20, social_state="s")) == "授权码不能为空"
    assert first_violation(AuthLoginReqVO(**base, social_type=20, social_code="c")) == "授权 state 不能为空"
    assert first_violation(AuthLoginReqVO(**base, social_type=20, social_code="c" * 257, social_state="s")) == (
        AUTH_CODE_TOO_LONG
    )
    assert first_violation(AuthLoginReqVO(**base, social_type=20, social_code="c", social_state="s" * 257)) == (
        AUTH_STATE_TOO_LONG
    )
    # 没有 socialType 时也限制长度（与 Go 一样）
    assert first_violation(AuthLoginReqVO(**base, social_code="c" * 257)) == AUTH_CODE_TOO_LONG


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"social_type": 30}, "agentId 不能为空"),
        ({"social_type": 30, "agent_id": ""}, "agentId 不能为空"),
        ({"social_type": 30, "agent_id": "1"}, None),
        ({"social_type": 40}, "publicKey 不能为空"),
        ({"social_type": 40, "public_key": "k"}, None),
        ({"social_type": 20}, None),
    ],
)
def test_social_client_save_check(overrides: dict[str, Any], expected: str | None) -> None:
    """@AssertTrue：企业微信要 agentId，支付宝小程序要 publicKey，空串同 null。"""
    base: dict[str, Any] = {"name": "n", "user_type": 2, "client_id": "c", "client_secret": "s", "status": 0}
    assert first_violation(SocialClientSaveReqVO(**base, **overrides)) == expected


def test_social_client_save_field_rules() -> None:
    assert first_violation(SocialClientSaveReqVO()) == "应用名不能为空"
    base: dict[str, Any] = {"name": "n", "social_type": 20, "client_id": "c", "client_secret": "s", "status": 0}
    assert first_violation(SocialClientSaveReqVO(**base, user_type=3)) == "必须在指定范围 [1, 2]"


async def test_get_auth_user_failure_logs_at_info(caplog: pytest.LogCaptureFixture) -> None:
    """授权失败按 1_002_018_000 返回，INFO 日志能正常写出（extra 不与 LogRecord 的属性同名），不含授权码与 state。"""
    caplog.set_level(logging.INFO, logger="app.system.social.service")
    platform = SocialPlatform(_EmptyStore())
    service = SocialService(None, None, platform)  # type: ignore[arg-type]
    built = _BuiltRequest(Source.DINGTALK_V2, Credentials("cid", "sec"), "", 7, "fp")
    with pytest.raises(ServiceException) as caught:
        await service._get_auth_user(TenantScope.of(1), 2, 20, built, "CODE-X", "STATE-Y")
    assert (caught.value.code, caught.value.msg) == (1_002_018_000, "社交授权失败，原因是：Illegal state [DINGTALK_V2]")
    record = next(item for item in caplog.records if item.name == "app.system.social.service")
    assert record.levelno == logging.INFO and record.__dict__["authCode"] == 5009
    assert "CODE-X" not in caplog.text and "STATE-Y" not in caplog.text


class _EmptyStore:
    async def save(self, state: str, binding: str) -> None:
        raise AssertionError("不应写 state")

    async def consume(self, state: str, binding: str) -> bool:
        return False


def test_user_resp_of() -> None:
    """详情与分页不返回令牌、授权码与 state，原始数据去掉凭据字段；绑定列表只有精简字段。"""
    now = datetime(2026, 1, 2, 3, 4, 5)
    row = {
        "id": 1,
        "type": 20,
        "openid": "u1",
        "token": "raw-token",
        "raw_token_info": '{"accessToken":"at","expireIn":7200}',
        "nickname": "n",
        "avatar": None,
        "raw_user_info": '{"unionId":"u1"}',
        "code": "c",
        "state": "s",
        "create_time": now,
        "update_time": now,
    }
    resp = SocialUserRespVO.of(row)  # type: ignore[arg-type]
    assert resp.token is None and resp.code is None and resp.state is None
    assert resp.raw_token_info == '{"expireIn":7200}'
    assert resp.raw_user_info == '{"unionId":"u1"}'
    assert SocialUserRespVO.of({**row, "raw_user_info": "{bad"}).raw_user_info is None  # type: ignore[arg-type]
    brief = SocialUserRespVO.brief(row)  # type: ignore[arg-type]
    assert brief.raw_token_info is None and brief.raw_user_info is None and brief.create_time is None
    assert (brief.id, brief.type, brief.openid, brief.nickname) == (1, 20, "u1", "n")


async def test_user_by_openid_takes_first_row() -> None:
    """SocialUserMapper#selectByTypeAndOpenid 是 selectFirstOne：同一 openid 有多行时按编号取第一行，不报错。"""
    statements: list[str] = []

    class Rows(list[dict[str, int]]):
        def mappings(self) -> Rows:
            return self

        def first(self) -> dict[str, int] | None:
            return self[0] if self else None

    class Session:
        async def execute(self, stmt: Any) -> Rows:
            statements.append(str(stmt.compile(dialect=mysql.dialect())))
            return Rows([{"id": 3}, {"id": 5}])

    found = await repository.select_user_by_type_and_openid(cast(Any, Session()), TenantScope.of(1), 20, "dup")
    assert found == {"id": 3}
    assert statements[0].partition("ORDER BY ")[2].split() == ["system_social_user.id", "LIMIT", "%s"]
