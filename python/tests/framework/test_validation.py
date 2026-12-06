"""登录 VO 的校验文案（Java AuthLoginReqVO 注解）：单字段违规与 @AssertTrue。"""

import pytest

from app.framework.exception import ServiceException
from app.framework.web.validation import first_violation, java_length, java_matches, validate
from app.system.auth.schemas import AuthLoginReqVO


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"username": "", "password": "admin123"}, "登录账号不能为空"),
        ({"password": "admin123"}, "登录账号不能为空"),
        ({"username": "ab", "password": "admin123"}, "账号长度为 4-30 位"),
        ({"username": "ab_cd", "password": "admin123"}, "账号格式为数字以及字母"),
        ({"username": "admin\n", "password": "admin123"}, "账号格式为数字以及字母"),
        ({"username": "admin", "password": "123"}, "密码长度为 4-16 位"),
        (
            {"username": "admin", "password": "admin123", "socialType": 11},
            "必须在指定范围 [10, 20, 30, 31, 32, 34, 40, 50, 60]",
        ),
        ({"username": "admin", "password": "admin123", "socialType": 10}, "授权码不能为空"),
        ({"username": "admin", "password": "admin123", "socialType": 10, "socialCode": "c"}, "授权 state 不能为空"),
    ],
)
def test_single_violation(body: dict[str, object], message: str) -> None:
    assert first_violation(AuthLoginReqVO.model_validate(body)) == message


def test_valid_request_and_wrapped_message() -> None:
    validate(AuthLoginReqVO.model_validate({"username": "admin", "password": "admin123"}))
    with pytest.raises(ServiceException) as caught:
        validate(AuthLoginReqVO.model_validate({"username": "admin", "password": "1"}))
    assert (caught.value.code, caught.value.msg) == (400, "请求参数不正确:密码长度为 4-16 位")


def test_java_regex_digits_are_ascii() -> None:
    """java.util.regex 的 \\d 只匹配 ASCII 数字（未开 UNICODE_CHARACTER_CLASS）。"""
    assert java_matches(r"\d+", "12")
    assert not java_matches(r"\d+", chr(0xFF11) + chr(0xFF12))
    assert not java_matches(r"\w+", "账号")
    assert not java_matches(r"\d+", "12\n")  # 整串匹配


def test_length_counts_utf16_units() -> None:
    assert java_length("ab😀") == 4
    # 16 个码元以内的密码：8 个增补平面字符正好 16
    validate(AuthLoginReqVO.model_validate({"username": "admin", "password": "😀" * 8}))
    assert first_violation(AuthLoginReqVO.model_validate({"username": "admin", "password": "😀" * 9})) == (
        "密码长度为 4-16 位"
    )
