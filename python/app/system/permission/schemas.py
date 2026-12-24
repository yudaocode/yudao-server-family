from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import Field
from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.common.util.collection import parse_long_set_keep_null
from app.framework.web.request import Int32, Int64, Int64List, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import InEnum, NotBlank, NotNull, Size
from app.system.enums import DATA_SCOPE_VALUES


class RoleSaveReqVO(ReqModel):
    """管理后台 - 角色创建/更新 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotBlank("角色名称不能为空"), Size(30, "角色名称长度不能超过 30 个字符")] = None
    code: Annotated[str | None, NotBlank("角色标志不能为空"), Size(100, "角色标志长度不能超过 100 个字符")] = None
    sort: Annotated[int | None, Int32, NotNull("显示顺序不能为空")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空"), InEnum(STATUS_VALUES, "状态必须是 {value}")] = None
    remark: Annotated[str | None, Size(500, "备注长度不能超过 500 个字符")] = None


class RoleRespVO(RespModel):
    id: int
    name: str | None
    code: str | None
    sort: int
    status: int
    type: int
    remark: str | None
    data_scope: int
    data_scope_dept_ids: list[int | None] | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> RoleRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            code=row["code"],
            sort=row["sort"],
            status=row["status"],
            type=row["type"],
            remark=row["remark"],
            data_scope=row["data_scope"],
            # Java HashSet 原样返回 null 成员（在 0 号桶）
            data_scope_dept_ids=parse_long_set_keep_null(row["data_scope_dept_ids"]),
            create_time=row["create_time"],
        )


class RoleSimpleRespVO(RespModel):
    id: int
    name: str | None

    @classmethod
    def of(cls, row: RowMapping) -> RoleSimpleRespVO:
        parse_long_set_keep_null(row["data_scope_dept_ids"])  # Java 查询整行时就解析 JSON 列，内容不合法时报错
        return cls(id=row["id"], name=row["name"])


class MenuSaveVO(ReqModel):
    """管理后台 - 菜单创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotBlank("菜单名称不能为空"), Size(50, "菜单名称长度不能超过50个字符")] = None
    permission: Annotated[str | None, Size(100, "个数必须在0和100之间")] = None
    type: Annotated[int | None, Int32, NotNull("菜单类型不能为空")] = None
    sort: Annotated[int | None, Int32, NotNull("显示顺序不能为空")] = None
    parent_id: Annotated[int | None, Int64, NotNull("父菜单 ID 不能为空")] = None
    path: Annotated[str | None, Size(200, "路由地址不能超过200个字符")] = None
    icon: str | None = None
    component: Annotated[str | None, Size(200, "组件路径不能超过255个字符")] = None
    component_name: str | None = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空")] = None
    visible: bool | None = None
    keep_alive: bool | None = None
    always_show: bool | None = None


class MenuRespVO(RespModel):
    id: int
    name: str | None
    permission: str | None
    type: int
    sort: int
    parent_id: int
    path: str | None
    icon: str | None
    component: str | None
    component_name: str | None
    status: int
    visible: bool
    keep_alive: bool
    always_show: bool
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> MenuRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            permission=row["permission"],
            type=row["type"],
            sort=row["sort"],
            parent_id=row["parent_id"],
            path=row["path"],
            icon=row["icon"],
            component=row["component"],
            component_name=row["component_name"],
            status=row["status"],
            visible=row["visible"],
            keep_alive=row["keep_alive"],
            always_show=row["always_show"],
            create_time=row["create_time"],
        )


class MenuSimpleRespVO(RespModel):
    id: int
    name: str | None
    parent_id: int
    type: int

    @classmethod
    def of(cls, row: RowMapping) -> MenuSimpleRespVO:
        return cls(id=row["id"], name=row["name"], parent_id=row["parent_id"], type=row["type"])


class PermissionAssignRoleMenuReqVO(ReqModel):
    """管理后台 - 赋予角色菜单 Request VO：menuIds 缺省为空集合，显式 null 为 None。"""

    role_id: Annotated[int | None, Int64, NotNull("角色编号不能为空")] = None
    menu_ids: Annotated[list[int | None] | None, Int64List] = Field(default_factory=list)


class PermissionAssignRoleDataScopeReqVO(ReqModel):
    """管理后台 - 赋予角色数据权限 Request VO：dataScopeDeptIds 缺省为空集合，显式 null 为 None。"""

    role_id: Annotated[int | None, Int64, NotNull("角色编号不能为空")] = None
    data_scope: Annotated[
        int | None, Int32, NotNull("数据范围不能为空"), InEnum(DATA_SCOPE_VALUES, "数据范围必须是 {value}")
    ] = None
    data_scope_dept_ids: Annotated[list[int | None] | None, Int64List] = Field(default_factory=list)


class PermissionAssignUserRoleReqVO(ReqModel):
    """管理后台 - 赋予用户角色 Request VO：roleIds 缺省为空集合，显式 null 为 None。"""

    user_id: Annotated[int | None, Int64, NotNull("用户编号不能为空")] = None
    role_ids: Annotated[list[int | None] | None, Int64List] = Field(default_factory=list)
