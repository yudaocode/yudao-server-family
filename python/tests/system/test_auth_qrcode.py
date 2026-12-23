"""扫码登录二维码的键、摘要、领取结果解析与注册、扫码请求的校验文案（Redis 与 Lua 的实跑见
e2e/python/test_auth_register_qrcode.py）。"""

from __future__ import annotations

import hashlib
import re
from typing import Any, cast

import pytest
from redis.asyncio import Redis

from app.framework.common.exception import ServiceException
from app.framework.tenant import TenantScope
from app.framework.web.validation import first_violation
from app.system.auth.qrcode import AuthQrcodeService, QrcodeResultError, qrcode_key, sha256_hex, simple_uuid
from app.system.auth.schemas import AuthLoginReqVO, AuthQrcodeConfirmReqVO, AuthQrcodePollReqVO, AuthRegisterReqVO
from app.system.enums import QRCODE_CONFIRMED, QRCODE_WAITING


class FakeRedis:
    """按顺序返回预设的 EVAL 结果，记下调用参数。"""

    def __init__(self, *results: Any) -> None:
        self.results = list(results)
        self.calls: list[tuple[Any, ...]] = []

    async def eval(self, script: str, numkeys: int, *args: str) -> Any:
        self.calls.append((numkeys, *args))
        return self.results.pop(0)


def service(fake: FakeRedis) -> AuthQrcodeService:
    return AuthQrcodeService(cast(Redis, fake))


def test_key_digest_and_uuid() -> None:
    assert qrcode_key(TenantScope.of(1), "a" * 32) == "auth_qrcode:" + "a" * 32 + ":1"
    assert qrcode_key(TenantScope.ignore("测试"), "a" * 32) == "auth_qrcode:" + "a" * 32
    assert sha256_hex("中文") == hashlib.sha256("中文".encode()).hexdigest()
    value = simple_uuid()
    assert re.fullmatch("[0-9a-f]{32}", value)


async def test_create_stores_digest_only() -> None:
    fake = FakeRedis(1)
    created = await service(fake).create_auth_qrcode(TenantScope.of(7))
    assert created.qr_content == "YuDaoLogin:" + created.qrcode_id
    assert created.expires_in == 180
    numkeys, key, status, digest, ttl = fake.calls[0]
    assert (numkeys, key, status, ttl) == (1, f"auth_qrcode:{created.qrcode_id}:7", "0", "180")
    assert digest == sha256_hex(created.secret)
    with pytest.raises(ServiceException) as error:
        await service(FakeRedis(0)).create_auth_qrcode(TenantScope.of(7))
    assert error.value.code == 1_002_000_009


async def test_confirm() -> None:
    scope = TenantScope.of(1)
    await service(FakeRedis("5")).confirm_auth_qrcode(scope, "a" * 32, 5)
    for result, code in ((None, 1_002_000_009), ("6", 1_002_000_010)):
        with pytest.raises(ServiceException) as error:
            await service(FakeRedis(result)).confirm_auth_qrcode(scope, "a" * 32, 5)
        assert error.value.code == code


async def test_poll() -> None:
    scope = TenantScope.of(1)
    assert await service(FakeRedis(["0"])).poll_auth_qrcode(scope, "a" * 32, "b" * 32) == (QRCODE_WAITING, None)
    assert await service(FakeRedis(["1", "42"])).poll_auth_qrcode(scope, "a" * 32, "b" * 32) == (QRCODE_CONFIRMED, 42)
    with pytest.raises(ServiceException) as error:
        await service(FakeRedis([])).poll_auth_qrcode(scope, "a" * 32, "b" * 32)
    assert error.value.code == 1_002_000_009
    with pytest.raises(QrcodeResultError):
        await service(FakeRedis(["1"])).poll_auth_qrcode(scope, "a" * 32, "b" * 32)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"nickname": "n", "password": "pass1234"}, "用户账号不能为空"),
        ({"username": "  ", "nickname": "n", "password": "pass1234"}, "用户账号不能为空"),
        ({"username": "ab", "nickname": "n", "password": "pass1234"}, "用户账号长度为 4-30 个字符"),
        ({"username": "ab_cd", "nickname": "n", "password": "pass1234"}, "用户账号由 数字、字母 组成"),
        ({"username": "abcd", "nickname": " ", "password": "pass1234"}, "用户昵称不能为空"),
        ({"username": "abcd", "nickname": "n" * 31, "password": "pass1234"}, "用户昵称长度不能超过 30 个字符"),
        ({"username": "abcd", "nickname": "n"}, "密码不能为空"),
        ({"username": "abcd", "nickname": "n", "password": "123"}, "密码长度为 4-16 位"),
        ({"username": "abcd", "nickname": "n" * 30, "password": "1234"}, None),
    ],
)
def test_register_validation(body: dict[str, str], message: str | None) -> None:
    assert first_violation(AuthRegisterReqVO.model_validate(body)) == message


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"username": ""}, "登录账号不能为空"),
        ({"username": "abc"}, "账号长度为 4-30 位"),
        ({"username": "a" * 30}, None),
        ({"username": "a" * 31}, "账号长度为 4-30 位"),
        ({"username": "ab_cd"}, "账号格式为数字以及字母"),
        ({"password": ""}, "密码不能为空"),
        ({"password": "123"}, "密码长度为 4-16 位"),
        ({"password": "1" * 16}, None),
        ({"password": "1" * 17}, "密码长度为 4-16 位"),
        ({"socialType": 10}, "授权码不能为空"),
        ({"socialType": 10, "socialCode": "", "socialState": "s"}, "授权码不能为空"),
        ({"socialType": 10, "socialCode": "c"}, "授权 state 不能为空"),
        # @AssertTrue 用 StrUtil.isEmpty 判断：空白字符算有值
        ({"socialType": 10, "socialCode": "  ", "socialState": " "}, None),
    ],
)
def test_login_validation(changes: dict[str, object], message: str | None) -> None:
    body = {"username": "admin", "password": "admin123", **changes}
    assert first_violation(AuthLoginReqVO.model_validate(body)) == message


@pytest.mark.parametrize(
    ("model", "body", "message"),
    [
        (AuthQrcodeConfirmReqVO, {}, "二维码编号不能为空"),
        (AuthQrcodeConfirmReqVO, {"qrcodeId": "A" * 32}, "二维码编号格式不正确"),
        (AuthQrcodeConfirmReqVO, {"qrcodeId": "a" * 31}, "二维码编号格式不正确"),
        (AuthQrcodeConfirmReqVO, {"qrcodeId": "a" * 32}, None),
        (AuthQrcodePollReqVO, {"secret": "a" * 32}, "二维码编号不能为空"),
        (AuthQrcodePollReqVO, {"qrcodeId": "a" * 32}, "领取凭证不能为空"),
        (AuthQrcodePollReqVO, {"qrcodeId": "a" * 32, "secret": "a" * 33}, "领取凭证格式不正确"),
        (AuthQrcodePollReqVO, {"qrcodeId": "a" * 32, "secret": "a" * 32}, None),
    ],
)
def test_qrcode_validation(model: type[AuthQrcodeConfirmReqVO], body: dict[str, str], message: str | None) -> None:
    assert first_violation(model.model_validate(body)) == message
