from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.web.request import Int32, Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import Email, InEnum, NotBlank, NotNull, Size
from app.system.models.tables import DEPT_PARENT_ID_ROOT


class DeptSaveReqVO(ReqModel):
    """管理后台 - 部门创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotBlank("部门名称不能为空"), Size(30, "部门名称长度不能超过 30 个字符")] = None
    parent_id: Annotated[int | None, Int64] = None
    sort: Annotated[int | None, Int32, NotNull("显示顺序不能为空")] = None
    leader_user_id: Annotated[int | None, Int64] = None
    phone: Annotated[str | None, Size(11, "联系电话长度不能超过11个字符")] = None
    email: Annotated[str | None, Email("邮箱格式不正确"), Size(50, "邮箱长度不能超过 50 个字符")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空"), InEnum(STATUS_VALUES, "修改状态必须是 {value}")] = (
        None
    )

    def parent_or_root(self) -> int:
        """DeptServiceImpl：parentId 为 null 时按根部门处理。"""
        return DEPT_PARENT_ID_ROOT if self.parent_id is None else self.parent_id


class DeptRespVO(RespModel):
    id: int
    name: str | None
    parent_id: int
    sort: int
    leader_user_id: int | None
    phone: str | None
    email: str | None
    status: int
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> DeptRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            parent_id=row["parent_id"],
            sort=row["sort"],
            leader_user_id=row["leader_user_id"],
            phone=row["phone"],
            email=row["email"],
            status=row["status"],
            create_time=row["create_time"],
        )


class DeptSimpleRespVO(RespModel):
    id: int
    name: str | None
    parent_id: int

    @classmethod
    def of(cls, row: RowMapping) -> DeptSimpleRespVO:
        return cls(id=row["id"], name=row["name"], parent_id=row["parent_id"])
