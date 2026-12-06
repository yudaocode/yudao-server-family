from __future__ import annotations

from datetime import datetime

from app.framework.web.result import RespModel

# TenantController#getTenantByWebsite 的 @Pattern
WEBSITE_PATTERN = r"^[a-zA-Z0-9.-]+(:\d{1,5})?$"


class TenantRespVO(RespModel):
    """管理后台 - 租户 Response VO，字段顺序与 Java 一致；登录前接口只填 id、name，其余为 null。"""

    id: int
    name: str
    contact_name: str | None = None
    contact_mobile: str | None = None
    status: int | None = None
    websites: list[str] | None = None
    package_id: int | None = None
    expire_time: datetime | None = None
    account_count: int | None = None
    create_time: datetime | None = None
