from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.web.request import Int32, Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import NotBlank, NotNull, Size


class NoticeSaveReqVO(ReqModel):
    """管理后台 - 通知公告创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    title: Annotated[str | None, NotBlank("公告标题不能为空"), Size(50, "公告标题不能超过50个字符")] = None
    type: Annotated[int | None, Int32, NotNull("公告类型不能为空")] = None
    content: str | None = None
    status: Annotated[int | None, Int32] = None


class NoticeRespVO(RespModel):
    id: int
    title: str | None
    type: int
    content: str | None
    status: int | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> NoticeRespVO:
        return cls(
            id=row["id"],
            title=row["title"],
            type=row["type"],
            content=row["content"],
            status=row["status"],
            create_time=row["create_time"],
        )
