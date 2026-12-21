"""OAuth2 客户端管理与令牌管理的纯函数部分（期望值同 Go 参照 `internal/system/oauth2/client/admin_test.go`）：列表列的
写法与读取、请求体的 null 成员、校验文案与顺序、hutool isTypeJSON、`List<String>` 请求参数的拆分。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.util.text import is_type_json
from app.framework.web.body import decode_object
from app.framework.web.request import Params, field_types
from app.framework.web.validation import first_violation
from app.system.notify.params import ParamsColumnError
from app.system.oauth2.client_service import encode_list
from app.system.oauth2.schemas import OAuth2ClientRespVO, OAuth2ClientSaveReqVO


def test_encode_list() -> None:
    """JacksonTypeHandler 写 List<String>：null 为 NULL，null 成员写 null，字符串按 Jackson 转义。"""
    assert encode_list(None) is None
    assert encode_list([]) == "[]"
    assert encode_list(["a", None, "b"]) == '["a",null,"b"]'
    assert encode_list(['引号"与\\反斜杠\n<>& ' + chr(0x2028) + chr(1)]) == (
        '["引号\\"与\\\\反斜杠\\n<>& ' + chr(0x2028) + '\\u0001"]'
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("{}", True),
        (" [1] ", True),
        ("{not json}", True),
        (chr(0xA0) + "{x}" + chr(0x3000), True),
        ("", False),
        ("   ", False),
        ("abc", False),
        ("{", False),
        ("}", False),
        ("[}", False),
        (" {x ", False),
    ],
)
def test_is_type_json(value: str, expected: bool) -> None:
    """JSONUtil#isTypeJSON：StrUtil#trim（含不换行空格、全角空格）后只看首尾字符。"""
    assert is_type_json(value) is expected


def _save(**overrides: Any) -> OAuth2ClientSaveReqVO:
    values: dict[str, Any] = {
        "client_id": "c",
        "secret": "s",
        "name": "n",
        "logo": "https://a.example.com/l.png",
        "status": 0,
        "access_token_validity_seconds": 1,
        "refresh_token_validity_seconds": 1,
        "redirect_uris": ["https://a.example.com/cb"],
        "authorized_grant_types": ["password"],
    }
    values.update(overrides)
    return OAuth2ClientSaveReqVO(**values)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, None),
        ({"client_id": None}, "客户端编号不能为空"),
        ({"logo": None}, "应用图标不能为空"),
        ({"logo": "not a url"}, "应用图标的地址不正确"),
        ({"logo": ""}, None),
        ({"redirect_uris": None}, "可重定向的 URI 地址不能为空"),
        ({"redirect_uris": []}, None),
        ({"redirect_uris": ["https://a.example.com/cb", ""]}, "重定向的 URI 不能为空"),
        ({"redirect_uris": [None]}, "重定向的 URI 不能为空"),
        ({"redirect_uris": ["x"]}, "重定向的 URI 格式不正确"),
        ({"authorized_grant_types": None}, "授权类型不能为空"),
        ({"access_token_validity_seconds": None}, "访问令牌的有效期不能为空"),
        ({"additional_information": ""}, None),
        ({"additional_information": " [x] "}, None),
        ({"additional_information": "abc"}, "附加信息必须是 JSON 格式"),
        ({"additional_information": "{"}, "附加信息必须是 JSON 格式"),
        # 字段约束先于 @AssertTrue
        ({"name": None, "additional_information": "abc"}, "应用名不能为空"),
    ],
)
def test_save_req_validation(overrides: dict[str, Any], expected: str | None) -> None:
    assert first_violation(_save(**overrides)) == expected


def test_save_req_lists_keep_number_literals() -> None:
    """OAuth2ClientSaveReqVO 经 Jackson 2.21.4 绑定，List<String> 的数字成员保留指数写法、小数位和负零。"""
    fields = field_types(OAuth2ClientSaveReqVO)
    decoded = decode_object(b'{"scopes":[1e2,2.50E-3,-0,1.20,null,true],"status":1}', fields)
    assert decoded == {"scopes": ["1e2", "2.50E-3", "-0", "1.20", None, "true"], "status": 1}


def test_save_req_lists_keep_null_members() -> None:
    """列表字段按 Jackson 读取：null 成员原位保留，数字取原文、布尔取文本；不是数组报类型错误。"""
    fields = field_types(OAuth2ClientSaveReqVO)
    decoded = decode_object(b'{"scopes":["a",null,1,true],"authorities":[],"resourceIds":null}', fields)
    assert decoded == {"scopes": ["a", None, "1", "true"], "authorities": [], "resourceIds": None}
    with pytest.raises(ServiceException) as caught:
        decode_object(b'{"redirectUris":"https://a"}', fields)
    assert caught.value.msg == "请求参数类型错误:redirectUris"


def _row(**columns: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": 1,
        "client_id": "c",
        "secret": "s",
        "name": "n",
        "logo": "l",
        "description": None,
        "status": 0,
        "access_token_validity_seconds": 1,
        "refresh_token_validity_seconds": 2,
        "redirect_uris": None,
        "authorized_grant_types": None,
        "scopes": None,
        "auto_approve_scopes": None,
        "authorities": None,
        "resource_ids": None,
        "additional_information": None,
        "create_time": datetime(2026, 1, 1, tzinfo=UTC),
    }
    row.update(columns)
    return row


def test_resp_lists() -> None:
    """列表列按 JacksonTypeHandler 读取：NULL 与空白为 null，历史数据里的数字、布尔转成字符串，不是数组按系统异常。"""
    resp = OAuth2ClientRespVO.of(_row(redirect_uris='["https://a"]', scopes='[1,true,null,"x"]', authorities=" "))
    assert resp.redirect_uris == ["https://a"]
    assert resp.scopes == ["1", "true", None, "x"]
    assert resp.authorities is None
    assert resp.authorized_grant_types is None
    with pytest.raises(ParamsColumnError):
        OAuth2ClientRespVO.of(_row(scopes='{"a":1}'))


def test_required_string_list() -> None:
    """`@RequestParam List<String>`：单个值按 `,` 拆分并 String#trim，空串为空集合；多个值原样；缺参报缺失。"""
    assert Params([("t", "a, b ,,c")]).required_string_list("t") == ["a", "b", "", "c"]
    assert Params([("t", "")]).required_string_list("t") == []
    assert Params([("t", " a,b "), ("t", " c ")]).required_string_list("t") == [" a,b ", " c "]
    assert Params([("t[]", "x")]).required_string_list("t") == ["x"]
    with pytest.raises(ServiceException) as caught:
        Params([]).required_string_list("t")
    assert caught.value.msg == "请求参数缺失:t"
