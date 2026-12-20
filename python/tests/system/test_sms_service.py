"""短信服务的纯函数与后台发送（规则同 Go 参照 `system/sms/service_test.go`）。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.util.json import parse_first, write_json
from app.framework.tenant import TenantScope
from app.framework.web.request import java_url_encode
from app.system.sms.code import (
    SmsCodeConfig,
    SmsCodeConfigError,
    SmsCodeTenantError,
    _same_day,
    code_tenant_id,
    generate_code,
)
from app.system.sms.schemas import mask_stored_code
from app.system.sms.service import SmsService, SmsTemplateParamsNullError, build_template_params, root_cause_message
from app.system.sms.types import illegal_argument


def _template(params: str | None) -> dict[str, Any]:
    return {"id": 7, "code": "c", "params": params}


def test_build_template_params() -> None:
    # 按模板的参数名顺序取值，重复的参数名重复出现
    got = build_template_params(_template('["b","a","b"]'), {"a": 1, "b": "x", "c": None})  # type: ignore[arg-type]
    assert [(item.key, item.value) for item in got] == [("b", "x"), ("a", 1), ("b", "x")]
    # 值为 null 或缺键：1_002_013_001
    for params in ({"a": 1}, {"a": 1, "b": None}):
        with pytest.raises(ServiceException) as raised:
            build_template_params(_template('["a","b"]'), params)  # type: ignore[arg-type]
        assert (raised.value.code, raised.value.msg) == (1_002_013_001, "模板参数(b)缺失")
    # 历史数据里的 null 参数名
    with pytest.raises(ServiceException) as raised:
        build_template_params(_template("[null]"), {"a": 1})  # type: ignore[arg-type]
    assert raised.value.msg == "模板参数(null)缺失"
    # templateParams 为 null：模板没有参数时照常，有参数时系统异常（Java 空指针）
    assert build_template_params(_template("[]"), None) == []  # type: ignore[arg-type]
    with pytest.raises(SmsTemplateParamsNullError):
        build_template_params(_template('["a"]'), None)  # type: ignore[arg-type]
    with pytest.raises(SmsTemplateParamsNullError):
        build_template_params(_template(None), {})  # type: ignore[arg-type]


def test_same_day() -> None:
    shanghai = timezone(timedelta(hours=8))
    now = datetime(2026, 12, 5, 0, 30, tzinfo=shanghai)
    assert _same_day(datetime(2026, 12, 4, 16, 0, tzinfo=UTC), now)  # 上海 12-05 00:00
    assert not _same_day(datetime(2026, 12, 4, 15, 59, 59, tzinfo=UTC), now)


def test_root_cause_message() -> None:
    try:
        try:
            raise illegal_argument("格式不正确")
        except Exception as inner:
            raise RuntimeError("外层") from inner
    except RuntimeError as error:
        assert root_cause_message(error.__cause__ or error) == "IllegalArgumentException: 格式不正确"
    assert root_cause_message(RuntimeError("连接失败")) == "连接失败"
    assert root_cause_message(TimeoutError()) == "TimeoutError"


def _json(text: str) -> Any:
    return parse_first(text)


def test_mask_stored_code() -> None:
    """认证验证码模板的日志读出时遮蔽：参数与正文里的验证码都换成 ******；其它模板原样；没有 code 参数时不变。"""
    params = _json('{"code":"123456","x":1}')
    got_params, got_content = mask_stored_code("admin-sms-login", params, "您的验证码是123456，123456 十分钟内有效")
    assert write_json(got_params) == '{"code":"******","x":1}'
    assert got_content == "您的验证码是******，****** 十分钟内有效"
    assert write_json(params) == '{"code":"123456","x":1}'  # 不修改入参
    # 历史数据里的数字验证码
    got_params, got_content = mask_stored_code("user-reset-password", _json('{"code":9999}'), "验证码9999")
    assert (write_json(got_params), got_content) == ('{"code":"******"}', "验证码******")
    for template, text in (
        ("e2e-notice", '{"code":"123456"}'),
        ("admin-sms-login", '{"name":"a"}'),
        ("admin-sms-login", "null"),
    ):
        value = _json(text)
        got_params, got_content = mask_stored_code(template, value, "正文123456")
        assert (write_json(got_params), got_content) == (write_json(value), "正文123456")


@pytest.mark.parametrize(
    ("begin", "end", "ok"),
    [
        (100000, 999999, True),
        (0, 0, True),
        (9999, 9999, True),
        (0, 999999, True),
        (5, 4, False),
        (-1, 5, False),
        (0, 1000000, False),
    ],
)
def test_code_config_validate(begin: int, end: int, ok: bool) -> None:
    """验证码范围：0 ≤ begin ≤ end ≤ 999999（code 列宽 6）。"""
    config = SmsCodeConfig(begin_code=begin, end_code=end)
    if ok:
        config.validate()
    else:
        with pytest.raises(SmsCodeConfigError):
            config.validate()


def test_generate_code_pads_to_end_width() -> None:
    """按结束值的位数补零（Java String.format("%0Nd")）。"""
    assert generate_code(SmsCodeConfig(begin_code=9999, end_code=9999)) == "9999"
    assert generate_code(SmsCodeConfig(begin_code=7, end_code=7)) == "7"
    assert generate_code(SmsCodeConfig(begin_code=0, end_code=0)) == "0"
    assert generate_code(SmsCodeConfig(begin_code=42, end_code=42)) == "42"
    codes = {generate_code(SmsCodeConfig(begin_code=0, end_code=99)) for _ in range(300)}
    assert all(len(code) == 2 and 0 <= int(code) <= 99 for code in codes)


def test_code_tenant_id() -> None:
    """验证码须绑定真实租户（编号大于 0），忽略租户的上下文按系统异常拒绝。"""
    assert code_tenant_id(TenantScope.of(1)) == 1
    for scope in (TenantScope.of(0), TenantScope.ignore("测试")):
        with pytest.raises(SmsCodeTenantError):
            code_tenant_id(scope)


def test_java_url_encode() -> None:
    """java.net.URLEncoder#encode(s, UTF_8)。"""
    assert java_url_encode("aZ09.-*_") == "aZ09.-*_"
    assert java_url_encode("a b+c~'!") == "a+b%2Bc%7E%27%21"
    assert java_url_encode("芋") == "%E8%8A%8B"
    assert java_url_encode('{"items":[]}') == "%7B%22items%22%3A%5B%5D%7D"
    assert java_url_encode("\ud800") == "%3F"


class _FakeDatabase:
    time_zone = UTC


async def test_background_failures_are_isolated_and_drained() -> None:
    """后台发送出错时只记日志、不影响之后的发送；停止服务时有界地等待，超时的取消。"""
    service = SmsService(_FakeDatabase())  # type: ignore[arg-type]

    async def boom() -> None:
        raise RuntimeError("模拟渠道客户端故障")

    done: list[int] = []

    async def ok() -> None:
        done.append(3)

    service._background(1, boom())
    service._background(2, ok())
    assert await service.drain(1.0)
    assert done == [3] and service.sending_count == 0

    started = asyncio.Event()

    async def hang() -> None:
        started.set()
        await asyncio.sleep(60)

    service._background(4, hang())
    await started.wait()
    assert not await service.drain(0.05)
    await asyncio.sleep(0)
    assert service.sending_count == 0
