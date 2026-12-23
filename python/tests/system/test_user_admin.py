"""UserAdminService#update_user 不带编号的请求，对照 Java AdminUserServiceImpl#updateUser（9be291b8）。"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Sequence
from typing import Any, cast

import pytest

from app.framework.common.exception import ServiceException
from app.framework.datapermission import DataScope
from app.framework.operatelog import OperateRequest
from app.framework.tenant import TenantScope
from app.system.user import repository
from app.system.user.admin import NullValueError, UserAdminService
from app.system.user.schemas import UserSaveReqVO

SCOPE = TenantScope.of(1)
REQUEST = OperateRequest(user_id=9, user_type=2, method="PUT", url="/", user_ip="127.0.0.1", user_agent="")


class Store:
    """替身数据库与岗位服务：事务正常结束才把插入的岗位并入 rows，出错时丢弃。"""

    def __init__(self) -> None:
        self.rows: list[tuple[int, int]] = []
        self.pending: list[tuple[int, int]] = []

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[Store]:
        yield self

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        self.pending = []
        yield
        self.rows += self.pending

    async def validate_post_list(self, *_: Any) -> None:
        return None

    async def insert_user_posts(
        self, _: Any, scope: TenantScope, operator: int | None, user_id: int, post_ids: Sequence[int]
    ) -> None:
        assert (scope, operator) == (SCOPE, 9)
        self.pending += [(user_id, post_id) for post_id in post_ids]


def _service(monkeypatch: pytest.MonkeyPatch, store: Store, taken: bool = False) -> UserAdminService:
    async def scoped_first(*_: Any) -> dict[str, Any] | None:
        return {"id": 5} if taken else None

    async def scoped_update(*_: Any) -> None:
        raise AssertionError("没有编号时不更新用户")

    monkeypatch.setattr(repository, "scoped_first", scoped_first)
    monkeypatch.setattr(repository, "scoped_update", scoped_update)
    unused = cast(Any, None)
    # logs 为 None：写操作日志时不会报错，日志由真库用例核对
    return UserAdminService(cast(Any, store), unused, unused, cast(Any, store), unused, unused, unused, None)


async def _update(service: UserAdminService, **fields: Any) -> None:
    req = UserSaveReqVO(username="nobody", password="123456", **fields)
    await service.update_user(SCOPE, DataScope.ignore("单测"), REQUEST, req)


async def test_update_without_id_inserts_posts_for_user_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """只带岗位：成功，写入 user_id 为 0 的行；查不到已有行，再来一次会再插入一遍。"""
    store = Store()
    service = _service(monkeypatch, store)
    await _update(service, post_ids=[2, 1, 2])
    assert store.rows == [(0, 1), (0, 2)]
    await _update(service, post_ids=[2, 1])
    assert store.rows == [(0, 1), (0, 2)] * 2


@pytest.mark.parametrize("fields", [{"nickname": "a"}, {"nickname": ""}, {"avatar": "b"}])
@pytest.mark.parametrize("post_ids", [None, [2, 1]])
async def test_update_without_id_rolls_back_when_profile_given(
    monkeypatch: pytest.MonkeyPatch, fields: dict[str, str], post_ids: list[int] | None
) -> None:
    """带昵称或头像（含空串）：岗位插入之后才报错，一起回滚。"""
    store = Store()
    with pytest.raises(NullValueError, match="旧用户为 null"):
        await _update(_service(monkeypatch, store), post_ids=post_ids, **fields)
    assert store.rows == []
    assert store.pending == ([] if post_ids is None else [(0, 1), (0, 2)])


@pytest.mark.parametrize("post_ids", [None, []])
async def test_update_without_id_and_posts_does_nothing(
    monkeypatch: pytest.MonkeyPatch, post_ids: list[int] | None
) -> None:
    store = Store()
    await _update(_service(monkeypatch, store), post_ids=post_ids)
    assert store.rows == []


async def test_update_without_id_checks_username_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """账号已被占用：先报「用户账号已经存在」，不写岗位。"""
    store = Store()
    with pytest.raises(ServiceException, match="用户账号已经存在"):
        await _update(_service(monkeypatch, store, taken=True), post_ids=[1], nickname="a")
    assert store.pending == []
