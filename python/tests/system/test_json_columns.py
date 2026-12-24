"""精简列表的 JSON 列：Java 查询整行时由 JacksonTypeHandler 解析，内容不合法时整个查询失败。"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import RowMapping
from starlette.requests import Request

from app.system.mail.schemas import MailTemplateSimpleRespVO
from app.system.notify import router
from app.system.notify.schemas import NotifyTemplateSimpleRespVO
from app.system.permission.schemas import RoleSimpleRespVO
from app.system.sms.schemas import SmsTemplateSimpleRespVO
from app.system.tenant.schemas import TenantPackageSimpleRespVO
from app.system.user.schemas import UserSimpleRespVO

COLUMNS: list[tuple[Callable[[RowMapping], Any], str]] = [
    (NotifyTemplateSimpleRespVO.of, "params"),
    (MailTemplateSimpleRespVO.of, "params"),
    (SmsTemplateSimpleRespVO.of, "params"),
    (TenantPackageSimpleRespVO.of, "menu_ids"),
    (RoleSimpleRespVO.of, "data_scope_dept_ids"),
    (lambda row: UserSimpleRespVO.of(row, {}), "post_ids"),
]


@pytest.mark.parametrize(("convert", "column"), COLUMNS)
def test_simple_list_decodes_json_column(convert: Callable[[RowMapping], Any], column: str) -> None:
    base = {"id": 1, "name": "n", "code": "c", "nickname": "u", "avatar": None, "sex": None, "dept_id": None}
    for text in (None, "", "[]", "[1]"):
        assert convert(cast(RowMapping, {**base, column: text})).id == 1
    for text in ("[{}]", "{}", "not json"):
        with pytest.raises((ValueError, TypeError)):
            convert(cast(RowMapping, {**base, column: text}))


def test_my_message_requires_login_user(monkeypatch: pytest.MonkeyPatch) -> None:
    request = cast(Request, None)
    monkeypatch.setattr(router, "login_user", lambda _: SimpleNamespace(id=7))
    assert router._current_user(request) == 7
    monkeypatch.setattr(router, "login_user", lambda _: None)
    with pytest.raises(RuntimeError):
        router._current_user(request)
