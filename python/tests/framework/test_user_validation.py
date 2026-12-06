"""用户 VO 与 @Mobile、@URL 校验。URL 样例取自 Go 参照 javaurl_test.go（对照 Java new URL 的探针结果）。"""

from __future__ import annotations

from typing import Any

import pytest

from app.framework.web.validation import Mobile, first_violation, is_java_url
from app.system.user.schemas import (
    UserProfileUpdatePasswordReqVO,
    UserProfileUpdateReqVO,
    UserSaveReqVO,
    UserUpdatePasswordReqVO,
    UserUpdateStatusReqVO,
)


@pytest.mark.parametrize(
    ("spec", "valid"),
    [
        ("http://a.com", True),
        ("http://a.com:80/x", True),
        ("http://a.com:x/x", False),
        ("http://a.com:/x", True),
        ("http://a.com:-1/", True),
        ("http://a.com:-2/", False),
        ("http://a.com:+80/", True),
        ("http://a.com:99999999999/", False),
        ("http://a.com:65536/", True),
        ("http://u@a.com:8x/", False),
        ("http://u@v@a.com:8x/", True),
        ("http://[::1]:80/", True),
        ("http://[::1/", False),
        ("http://[::1]:y/", False),
        ("http://a.com:8x?q", False),
        ("http://a.com?x:y", True),
        ("http://a.com/p:8x", True),
        ("http://a.com#:8x", True),
        ("http://a.com:8x#f", False),
        ("  http://a.com:8x ", False),
        ("url:http://a.com", True),
        ("URL:http://a.com:8x", False),
        ("HTTP://a.com", True),
        ("https://a.com:443", True),
        ("ftp://a.com:2x", False),
        ("file:///tmp/a", True),
        ("file://h:9x/a", False),
        ("jar:http://a.com!/x", True),
        ("jar:http://a.com/x", False),
        ("mailto:a@b.com", True),
        ("jrt:/java.base", True),
        ("http:", True),
        ("http:a.com:8x", True),
        ("http:/a.com:8x", True),
        ("http://", True),
        ("http://:80", True),
        ("http://a.com:8 0/", False),
        ("1http://a.com", False),
        ("ht tp://a.com", False),
        ("x-y://a", False),
        ("data:text/plain,1", False),
        ("http://a.com:" + chr(0x668) + chr(0x660) + "/", True),
        ("http://a.com:0x50/", False),
        ("http:\\\\a.com:8x", True),
    ],
)
def test_java_url(spec: str, valid: bool) -> None:
    assert is_java_url(spec) is valid


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        (None, True),
        ("", True),
        ("15601691300", True),
        ("+8615601691300", True),
        ("008615601691300", True),
        ("12345678901", False),
        ("1560169130", False),
        ("15601691300\n", False),
        (" ", False),
        ("1560169130" + chr(0x661), False),
    ],
)
def test_mobile(value: str | None, valid: bool) -> None:
    assert (Mobile("手机号格式不正确").check(value) is None) is valid


def _save(**values: Any) -> UserSaveReqVO:
    return UserSaveReqVO.model_validate({"username": "tester", "nickname": "测试", "password": "123456", **values})


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"username": None}, "用户账号不能为空"),
        ({"username": " "}, "用户账号不能为空"),
        ({"username": "ab_cd"}, "用户账号由 数字、字母 组成"),
        ({"username": "abc"}, "用户账号由 数字、字母 组成"),
        ({"nickname": "n" * 31}, "用户昵称长度不能超过30个字符"),
        ({"email": "bad"}, "邮箱格式不正确"),
        ({"mobile": "123"}, "手机号格式不正确"),
        ({"password": "123"}, "密码长度为 4-16 位"),
        ({"password": None}, "密码不能为空"),
        ({"password": ""}, "密码长度为 4-16 位"),
    ],
)
def test_user_save_violations(values: dict[str, Any], message: str) -> None:
    assert first_violation(_save(**values)) == message


def test_user_save_update_skips_password() -> None:
    assert first_violation(_save(id=1, password=None)) is None
    assert first_violation(_save()) is None


def test_user_save_post_ids() -> None:
    req = _save(postIds=[3, None, 1])
    assert req.post_id_values() == [3, 1]
    assert req.post_ids_has_null()
    assert _save().post_id_values() is None
    assert not _save(postIds=[]).post_ids_has_null()


def test_password_and_status_vos() -> None:
    assert first_violation(UserUpdatePasswordReqVO.model_validate({"password": "1234"})) == "用户编号不能为空"
    assert first_violation(UserUpdatePasswordReqVO.model_validate({"id": 1, "password": ""})) == "密码不能为空"
    assert first_violation(UserUpdatePasswordReqVO.model_validate({"id": 1, "password": "123"})) == "密码长度为 4-16 位"
    assert first_violation(UserUpdateStatusReqVO.model_validate({"status": 0})) == "角色编号不能为空"
    assert first_violation(UserUpdateStatusReqVO.model_validate({"id": 1})) == "状态不能为空"
    assert first_violation(UserUpdateStatusReqVO.model_validate({"id": 1, "status": 2})) == "修改状态必须是 [0, 1]"


def test_profile_vos() -> None:
    assert first_violation(UserProfileUpdateReqVO.model_validate({"mobile": "1"})) == "手机号长度必须 11 位"
    assert first_violation(UserProfileUpdateReqVO.model_validate({"avatar": "x"})) == "头像地址格式不正确"
    assert first_violation(UserProfileUpdateReqVO.model_validate({"avatar": ""})) is None
    assert first_violation(UserProfileUpdateReqVO.model_validate({"avatar": "https://a.com/x.png"})) is None
    body = {"oldPassword": "", "newPassword": "1234"}
    assert first_violation(UserProfileUpdatePasswordReqVO.model_validate(body)) == "旧密码不能为空"
    body = {"oldPassword": "1234", "newPassword": None}
    assert first_violation(UserProfileUpdatePasswordReqVO.model_validate(body)) == "新密码不能为空"
