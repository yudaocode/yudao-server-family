"""租户保存请求的校验、域名的写法与查重，对照 Java TenantSaveReqVO、TenantServiceImpl（9be291b8）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.framework.common.exception import ServiceException
from app.framework.web.validation import first_violation
from app.system.enums import TENANT_WEBSITE_DUPLICATE
from app.system.tenant import repository
from app.system.tenant.admin import TenantAdminService
from app.system.tenant.schemas import TenantSaveReqVO, read_websites, write_websites

SESSION = cast(Any, None)


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"username": "admin1", "password": "123456"}, None),
        ({}, "用户账号、密码不能为空"),
        ({"username": "admin1"}, "用户账号、密码不能为空"),
        ({"password": "123456"}, "用户账号、密码不能为空"),
        # 带编号（修改）时不要求账号、密码
        ({"id": 1}, None),
    ],
)
def test_username_and_password_required_without_id(fields: dict[str, Any], expected: str | None) -> None:
    req = TenantSaveReqVO(
        name="n",
        contact_name="c",
        status=0,
        package_id=1,
        expire_time=datetime(2030, 1, 1, tzinfo=UTC),
        account_count=1,
        **fields,
    )
    assert first_violation(req) == expected


def test_websites_text() -> None:
    """StringListTypeHandler：null 成员写成文本 null，读取时去掉首尾空白与空项。"""
    assert write_websites([]) == ""
    assert write_websites(["a.com", None, "b.com:80"]) == "a.com,null,b.com:80"
    assert read_websites(None) is None
    assert read_websites("") == []
    assert read_websites(" a.com ,, null") == ["a.com", "null"]


@pytest.mark.parametrize(
    ("websites", "exclude_id", "duplicate", "queried"),
    [
        (None, None, None, []),
        ([None, "free.com"], None, None, ["free.com"]),
        # 新建时查到任何一条都算重复，报第一个重复的域名
        (["free.com", None, "used.com", "both.com"], None, "used.com", ["free.com", "used.com"]),
        # 修改时排除自己，另有别的租户仍算重复
        (["used.com"], 7, None, ["used.com"]),
        (["used.com", "both.com"], 7, "both.com", ["used.com", "both.com"]),
    ],
)
async def test_website_duplicate(
    monkeypatch: pytest.MonkeyPatch,
    websites: list[str | None] | None,
    exclude_id: int | None,
    duplicate: str | None,
    queried: list[str],
) -> None:
    owners = {"used.com": [7], "both.com": [7, 8]}
    seen: list[str] = []

    async def select_list_by_website(_: Any, website: str) -> list[dict[str, Any]]:
        seen.append(website)
        return [{"id": owner} for owner in owners.get(website, [])]

    monkeypatch.setattr(repository, "select_list_by_website", select_list_by_website)
    if duplicate is None:
        await TenantAdminService._valid_website_duplicate(SESSION, websites, exclude_id)
    else:
        with pytest.raises(ServiceException) as caught:
            await TenantAdminService._valid_website_duplicate(SESSION, websites, exclude_id)
        assert caught.value.code == TENANT_WEBSITE_DUPLICATE.code
        assert duplicate in caught.value.msg
    assert seen == queried
