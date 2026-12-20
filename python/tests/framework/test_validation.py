"""请求 VO 的校验文案（Java VO 注解）：单字段违规与 @AssertTrue。"""

import json
from pathlib import Path

import pytest

from app.framework.common.exception import ServiceException
from app.framework.common.util.text import has_text, is_blank, utf16_length
from app.framework.web.validation import NotBlank, Size, first_violation, full_match_ascii, is_email, validate
from app.system.auth.schemas import AuthLoginReqVO
from app.system.dept.schemas import DeptSaveReqVO
from app.system.permission.schemas import (
    MenuSaveVO,
    PermissionAssignRoleDataScopeReqVO,
    PermissionAssignRoleMenuReqVO,
    PermissionAssignUserRoleReqVO,
    RoleSaveReqVO,
)
from app.system.post.schemas import PostSaveReqVO

EMAIL_PROBE = Path(__file__).parent / "fixtures" / "email_hibernate_probe.tsv"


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
    assert full_match_ascii(r"\d+", "12")
    assert not full_match_ascii(r"\d+", chr(0xFF11) + chr(0xFF12))
    assert not full_match_ascii(r"\w+", "账号")
    assert not full_match_ascii(r"\d+", "12\n")  # 整串匹配


def test_length_counts_utf16_units() -> None:
    assert utf16_length("ab😀") == 4
    # 16 个码元以内的密码：8 个增补平面字符正好 16
    validate(AuthLoginReqVO.model_validate({"username": "admin", "password": "😀" * 8}))
    assert first_violation(AuthLoginReqVO.model_validate({"username": "admin", "password": "😀" * 9})) == (
        "密码长度为 4-16 位"
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"sort": 1, "status": 0}, "部门名称不能为空"),
        ({"name": " \t", "sort": 1, "status": 0}, "部门名称不能为空"),
        ({"name": "x" * 31, "sort": 1, "status": 0}, "部门名称长度不能超过 30 个字符"),
        ({"name": "d", "status": 0}, "显示顺序不能为空"),
        ({"name": "d", "sort": 1, "phone": "1" * 12, "status": 0}, "联系电话长度不能超过11个字符"),
        ({"name": "d", "sort": 1, "email": "bad", "status": 0}, "邮箱格式不正确"),
        ({"name": "d", "sort": 1, "email": "a@" + "b" * 47 + ".c", "status": 0}, "邮箱长度不能超过 50 个字符"),
        ({"name": "d", "sort": 1}, "状态不能为空"),
        ({"name": "d", "sort": 1, "status": 2}, "修改状态必须是 [0, 1]"),
    ],
)
def test_dept_save_single_violation(body: dict[str, object], message: str) -> None:
    assert first_violation(DeptSaveReqVO.model_validate(body)) == message


def test_post_status_uses_default_in_enum_message() -> None:
    body = {"name": "p", "code": "c", "sort": 1, "status": 3}
    assert first_violation(PostSaveReqVO.model_validate(body)) == "必须在指定范围 [0, 1]"


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("", True),
        ("a@b.com", True),
        ("a.b+c@sub.example.cn", True),
        ('"a b"@example.com', True),
        ("用户@例子.中国", True),
        ("a@[127.0.0.1]", True),
        ("a@b", True),
        ("plain", False),
        ("a@", False),
        ("a@b.", False),
        ("a..b@c.com", False),
        ("a@-b.com", False),
        ("x" * 65 + "@b.com", False),
        ("a@" + "b" * 64 + ".com", False),
    ],
)
def test_is_email(value: str, valid: bool) -> None:
    assert is_email(value) is valid


def _probe_rows() -> list[tuple[str, bool]]:
    rows = []
    for line in EMAIL_PROBE.read_text(encoding="utf-8").splitlines():
        escaped, valid = line.rsplit("\t", 1)
        # 探针按 JSON 字符串转义输出 UTF-16 码元，代理对经 json 合成一个码位
        rows.append((json.loads('"' + escaped + '"'), valid == "true"))
    return rows


def test_is_email_matches_hibernate_validator_probe() -> None:
    """`fixtures/email_hibernate_probe.tsv` 是 `fixtures/EmailProbe.java` 在 JDK 17.0.17 上调用 Hibernate Validator
    8.0.3.Final 的 AbstractEmailValidator 实跑的结果（IPv4/IPv6 域字面量、标签与总长、IDN.toASCII 的 nameprep、
    未分配码位与根标签、本地部分）。复跑：
    `javac -cp hibernate-validator-8.0.3.Final.jar:jakarta.validation-api-3.0.2.jar -d out EmailProbe.java`，
    再用同一 classpath 加 `out` 运行 `EmailProbe`，输出与该文件逐行相同。"""
    rows = _probe_rows()
    assert len(rows) == 101
    mismatched = [(value, valid) for value, valid in rows if is_email(value) is not valid]
    assert mismatched == []


def test_not_blank_and_size() -> None:
    assert NotBlank("m").check(None) == "m"
    assert NotBlank("m").check("　") is None  # String#trim 不去全角空格
    assert Size(2, "m").check("😀") is None
    assert Size(2, "m").check("😀a") == "m"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"code": "c", "sort": 1, "status": 0}, "角色名称不能为空"),
        ({"name": "n", "code": " ", "sort": 1, "status": 0}, "角色标志不能为空"),
        ({"name": "n", "code": "c" * 101, "sort": 1, "status": 0}, "角色标志长度不能超过 100 个字符"),
        ({"name": "n", "code": "c", "status": 0}, "显示顺序不能为空"),
        ({"name": "n", "code": "c", "sort": 1, "status": 5}, "状态必须是 [0, 1]"),
        ({"name": "n", "code": "c", "sort": 1, "status": 0, "remark": "r" * 501}, "备注长度不能超过 500 个字符"),
    ],
)
def test_role_save_single_violation(body: dict[str, object], message: str) -> None:
    assert first_violation(RoleSaveReqVO.model_validate(body)) == message


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"type": 1, "sort": 1, "parentId": 0, "status": 0}, "菜单名称不能为空"),
        (
            {"name": "m", "permission": "p" * 101, "type": 1, "sort": 1, "parentId": 0, "status": 0},
            "个数必须在0和100之间",
        ),
        ({"name": "m", "sort": 1, "parentId": 0, "status": 0}, "菜单类型不能为空"),
        ({"name": "m", "type": 1, "sort": 1, "status": 0}, "父菜单 ID 不能为空"),
        (
            {"name": "m", "type": 1, "sort": 1, "parentId": 0, "path": "/" * 201, "status": 0},
            "路由地址不能超过200个字符",
        ),
        (
            {"name": "m", "type": 1, "sort": 1, "parentId": 0, "component": "c" * 201, "status": 0},
            "组件路径不能超过255个字符",
        ),
        ({"name": "m", "type": 1, "sort": 1, "parentId": 0}, "状态不能为空"),
    ],
)
def test_menu_save_single_violation(body: dict[str, object], message: str) -> None:
    assert first_violation(MenuSaveVO.model_validate(body)) == message


def test_permission_assign_requests() -> None:
    assert first_violation(PermissionAssignRoleMenuReqVO.model_validate({})) == "角色编号不能为空"
    assert PermissionAssignRoleMenuReqVO.model_validate({"roleId": 1}).menu_ids == []
    assert PermissionAssignRoleMenuReqVO.model_validate({"roleId": 1, "menuIds": None}).menu_ids is None
    scope = PermissionAssignRoleDataScopeReqVO.model_validate({"roleId": 1, "dataScope": 6})
    assert first_violation(scope) == "数据范围必须是 [1, 2, 3, 4, 5]"
    assert first_violation(PermissionAssignRoleDataScopeReqVO.model_validate({"roleId": 1})) == "数据范围不能为空"
    assert first_violation(PermissionAssignUserRoleReqVO.model_validate({"roleIds": [1]})) == "用户编号不能为空"


def test_hutool_is_blank() -> None:
    assert is_blank(None)
    assert is_blank("")
    # 不换行空格、BOM、韩文填充符：Spring hasText 认为有文字，Hutool isBlank 认为是空白
    assert is_blank(" \t" + chr(0xA0) + chr(0xFEFF) + chr(0x3164))
    assert has_text(chr(0xA0))
    assert not is_blank(" a ")
