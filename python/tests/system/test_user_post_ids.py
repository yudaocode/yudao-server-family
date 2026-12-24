"""用户 post_ids 含 null 成员：接口写不进来，只会是直接改库的数据。Java 由 JacksonTypeHandler 读成含 null 的 HashSet，
预期值是固定 Java 9be291b8 用真实 DO、Mapper、UserConvert、PostServiceImpl 在 H2 上的实跑结果。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.tenant import TenantScope
from app.framework.web.result import success
from app.system.user import repository
from app.system.user.admin import UserAdminService
from app.system.user.schemas import UserRespVO
from tests.system.test_user_admin import Store

SCOPE = TenantScope.of(1)
COLUMNS = ("username", "nickname", "remark", "dept_id", "email", "mobile", "sex", "avatar", "login_ip", "login_date")


def _row(post_ids: str | None) -> RowMapping:
    return cast(RowMapping, dict.fromkeys(COLUMNS) | {"id": 5, "status": 0, "create_time": None, "post_ids": post_ids})


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (None, None),
        ("null", None),
        ("[]", []),
        ("[1,2]", [1, 2]),
        ("[null]", [None]),
        ("[1,null,2]", [None, 1, 2]),
        ('["",1]', [None, 1]),
        ("[null,9]", [None, 9]),
    ],
)
def test_response_keeps_null_member(stored: str | None, expected: list[int | None] | None) -> None:
    body = json.loads(bytes(success(UserRespVO.of(_row(stored), {})).body))
    assert body["data"]["postIds"] == expected


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (None, None),
        ("null", None),
        ("[]", None),
        ("[1,2]", [1, 2]),
        # 只有 null 成员、或只剩不存在的岗位时是空列表，不是 null
        ("[null]", []),
        ("[null,9]", []),
        ("[1,null,2]", [1, 2]),
        ('["",1]', [1]),
    ],
)
async def test_profile_posts_ignore_null_member(
    monkeypatch: pytest.MonkeyPatch, stored: str | None, expected: list[int] | None
) -> None:
    async def scoped_first(*_: Any) -> RowMapping:
        return _row(stored)

    async def user_roles_in(*_: Any) -> list[Any]:
        return []

    async def get_post_list(_: TenantScope, ids: Sequence[int], session: AsyncSession) -> list[dict[str, int]]:
        assert None not in ids
        return [{"id": item} for item in ids if item in (1, 2, 3)]

    monkeypatch.setattr(repository, "scoped_first", scoped_first)
    service = object.__new__(UserAdminService)
    service.__dict__.update(
        _db=Store(),
        _permissions=SimpleNamespace(user_roles_in=user_roles_in),
        _posts=SimpleNamespace(get_post_list=get_post_list),
    )
    *_, posts = await service.get_user_profile(SCOPE, 5)
    assert (None if posts is None else [row["id"] for row in posts]) == expected
