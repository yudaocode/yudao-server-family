"""用户 post_ids 含 null 成员：接口写不进来，只会是直接改库的数据。Java 由 JacksonTypeHandler 读成含 null 的 HashSet，
预期值是固定 Java 9be291b8 用真实 DO、Mapper、UserConvert、PostServiceImpl 在 H2 上的实跑结果。"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator, Sequence
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.datapermission import DataScope
from app.framework.operatelog import OperateRequest
from app.framework.tenant import TenantScope
from app.framework.web.result import success
from app.system.user import repository
from app.system.user.admin import UserAdminService, _should_skip_legacy_post_ids_log
from app.system.user.schemas import UserRespVO, UserSaveReqVO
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


@pytest.mark.parametrize(
    ("stored", "requested", "expected"),
    [
        ("[null,1]", None, True),
        ("[null,1]", [1, 2], True),
        ("[null,1]", [1], False),
        ("[1]", None, False),
        ("[null]", [], False),
    ],
)
def test_legacy_null_post_ids_log_boundary(stored: str, requested: list[int] | None, expected: bool) -> None:
    assert _should_skip_legacy_post_ids_log(stored, requested) is expected


class UpdateStore:
    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[UpdateStore]:
        yield self

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield

    def now(self) -> None:
        return None

    async def validate_post_list(self, *_: Any) -> None:
        return None

    async def get_user_post_ids(self, *_: Any) -> list[int]:
        return []

    async def insert_user_posts(self, *_: Any) -> None:
        return None

    async def delete_user_posts(self, *_: Any) -> None:
        return None


@pytest.mark.parametrize(
    ("stored", "requested", "expected_record"),
    [
        ("[null,1]", None, False),
        ("[null,1]", [1, 2], False),
        ("[null,1]", [1], True),
    ],
)
async def test_update_user_skips_only_java_legacy_null_post_log(
    monkeypatch: pytest.MonkeyPatch,
    stored: str,
    requested: list[int] | None,
    expected_record: bool,
) -> None:
    old = dict(_row(stored))
    old["nickname"] = "alice"
    store = UpdateStore()

    async def scoped_first(*_: Any) -> RowMapping:
        return cast(RowMapping, old)

    async def scoped_update(*_: Any) -> None:
        return None

    monkeypatch.setattr(repository, "scoped_first", scoped_first)
    monkeypatch.setattr(repository, "scoped_update", scoped_update)
    service = UserAdminService(
        cast(Any, store),
        cast(Any, None),
        cast(Any, None),
        cast(Any, store),
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
        None,
    )

    async def fake_diff(*_: Any) -> str:
        return "字段差异"

    records: list[Any] = []

    async def capture_dispatch(_: Any, __: Any, record: Any) -> None:
        records.append(record)

    service._user_diff = fake_diff  # type: ignore[method-assign]
    service._dispatch = capture_dispatch  # type: ignore[method-assign]
    req = UserSaveReqVO(id=5, post_ids=requested)
    await service.update_user(
        SCOPE,
        DataScope.ignore("单测"),
        OperateRequest(
            user_id=9,
            user_type=2,
            method="PUT",
            url="/",
            user_ip="127.0.0.1",
            user_agent="",
        ),
        req,
    )
    assert len(records) == 1
    assert (records[0] is not None) is expected_record
