from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.common.util.collection import parse_long_set_keep_null
from app.framework.common.util.text import split_trim
from app.framework.web.request import DateTime, Int32, Int64, Int64List, ReqModel, StringList
from app.framework.web.result import RespModel
from app.framework.web.validation import InEnum, Length, NotEmpty, NotNull, Pattern, Size, assert_true

# TenantController#getTenantByWebsite 的 @Pattern
WEBSITE_PATTERN = r"^[a-zA-Z0-9.-]+(:\d{1,5})?$"


def read_websites(text: str | None) -> list[str] | None:
    """websites 列（yudao StringListTypeHandler）：NULL 读成 null，否则按 `,` splitTrim。"""
    return None if text is None else split_trim(text, ",")


def write_websites(values: list[str]) -> str:
    """StringListTypeHandler 写入：用 `,` 连接。"""
    return ",".join(values)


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

    @classmethod
    def of(cls, row: RowMapping) -> TenantRespVO:
        """TenantDO 转 TenantRespVO（管理接口填全部字段）。"""
        return cls(
            id=row["id"],
            name=row["name"],
            contact_name=row["contact_name"],
            contact_mobile=row["contact_mobile"],
            status=row["status"],
            websites=read_websites(row["websites"]),
            package_id=row["package_id"],
            expire_time=row["expire_time"],
            account_count=row["account_count"],
            create_time=row["create_time"],
        )


class TenantSaveReqVO(ReqModel):
    """管理后台 - 租户创建/修改 Request VO。websites 的 null 成员在绑定时按系统异常拒绝。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotNull("租户名不能为空")] = None
    contact_name: Annotated[str | None, NotNull("联系人不能为空")] = None
    contact_mobile: str | None = None
    status: Annotated[int | None, Int32, NotNull("租户状态")] = None
    websites: Annotated[list[str] | None, StringList] = None
    package_id: Annotated[int | None, Int64, NotNull("租户套餐编号不能为空")] = None
    expire_time: Annotated[datetime | None, DateTime, NotNull("过期时间不能为空")] = None
    account_count: Annotated[int | None, Int32, NotNull("账号数量不能为空")] = None
    # 仅创建时需要传递
    username: Annotated[
        str | None,
        Pattern(r"^[a-zA-Z0-9]{4,30}$", "用户账号由 数字、字母 组成"),
        Size(30, "用户账号长度为 4-30 个字符", min=4),
    ] = None
    password: Annotated[str | None, Length(4, 16, "密码长度为 4-16 位")] = None

    @assert_true("用户账号、密码不能为空")
    def is_username_valid(self) -> bool:
        """修改时不需要传递；新增时 username、password 都必须非空（ObjectUtil.isAllNotEmpty）。"""
        return self.id is not None or (bool(self.username) and bool(self.password))


class TenantPackageSaveReqVO(ReqModel):
    """管理后台 - 租户套餐创建/修改 Request VO。menuIds 的 null 成员原样保留，由接口按系统异常拒绝。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotEmpty("套餐名不能为空")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空"), InEnum(STATUS_VALUES, "状态必须是 {value}")] = None
    remark: str | None = None
    menu_ids: Annotated[list[int | None] | None, Int64List, NotNull("关联的菜单编号不能为空")] = None

    def menu_id_values(self) -> list[int]:
        return [item for item in self.menu_ids or [] if item is not None]


class TenantPackageRespVO(RespModel):
    """管理后台 - 租户套餐 Response VO；menuIds 按 Java HashSet 的顺序，历史数据里的 null 成员原样返回（在最前）。"""

    id: int
    name: str
    status: int
    remark: str | None
    menu_ids: list[int | None] | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> TenantPackageRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            status=row["status"],
            remark=row["remark"],
            menu_ids=parse_long_set_keep_null(row["menu_ids"]),
            create_time=row["create_time"],
        )


class TenantPackageSimpleRespVO(RespModel):
    id: int
    name: str

    @classmethod
    def of(cls, row: RowMapping) -> TenantPackageSimpleRespVO:
        return cls(id=row["id"], name=row["name"])
