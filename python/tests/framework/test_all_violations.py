"""all_violations：ValidationUtils#validate 的 ConstraintViolationException 各条违规（用户导入的失败原因）。"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel

from app.framework.web.validation import NotBlank, NotNull, Size, all_violations, assert_true, first_violation


class _Base(BaseModel):
    user_name: Annotated[str | None, NotBlank("账号不能为空"), Size(4, "账号长度为 1-4 个字符")] = None

    @assert_true("密码不能为空")
    def is_password_valid(self) -> bool:
        return self.user_name != "nopw"


class _Vo(_Base):
    dept_id: Annotated[int | None, NotNull("部门不能为空")] = None
    remark: Annotated[str | None, Size(2, "备注过长")] = None


def test_lists_every_rule_in_field_order_then_assertions() -> None:
    vo = _Vo(user_name="   ", remark="abc")
    assert all_violations(vo) == ["userName: 账号不能为空", "deptId: 部门不能为空", "remark: 备注过长"]
    assert first_violation(vo) == "账号不能为空"


def test_same_field_reports_all_failed_rules_and_assertion_name() -> None:
    vo = _Vo(user_name="nopw" + " " * 3, dept_id=1)
    assert all_violations(vo) == ["userName: 账号长度为 1-4 个字符"]
    vo = _Vo(user_name="nopw", dept_id=1)
    assert all_violations(vo) == ["passwordValid: 密码不能为空"]


def test_valid_model_has_no_violation() -> None:
    assert all_violations(_Vo(user_name="ab", dept_id=1)) == []
