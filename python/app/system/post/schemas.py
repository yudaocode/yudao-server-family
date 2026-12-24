from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.web.request import Int32, Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import InEnum, NotBlank, NotNull, Size


class PostSaveReqVO(ReqModel):
    """管理后台 - 岗位创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotBlank("岗位名称不能为空"), Size(50, "岗位名称长度不能超过 50 个字符")] = None
    code: Annotated[str | None, NotBlank("岗位编码不能为空"), Size(64, "岗位编码长度不能超过64个字符")] = None
    sort: Annotated[int | None, Int32, NotNull("显示顺序不能为空")] = None
    status: Annotated[int | None, Int32, InEnum(STATUS_VALUES)] = None
    remark: str | None = None


class PostRespVO(RespModel):
    id: int
    name: str | None
    code: str | None
    sort: int
    status: int
    remark: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> PostRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            code=row["code"],
            sort=row["sort"],
            status=row["status"],
            remark=row["remark"],
            create_time=row["create_time"],
        )


class PostSimpleRespVO(RespModel):
    id: int
    name: str | None

    @classmethod
    def of(cls, row: RowMapping) -> PostSimpleRespVO:
        return cls(id=row["id"], name=row["name"])
