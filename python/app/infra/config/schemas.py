from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.web.request import Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import NotBlank, NotEmpty, NotNull, Size


class ConfigSaveReqVO(ReqModel):
    """管理后台 - 参数配置创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    category: Annotated[str | None, NotEmpty("参数分组不能为空"), Size(50, "参数名称不能超过 50 个字符")] = None
    name: Annotated[str | None, NotBlank("参数名称不能为空"), Size(100, "参数名称不能超过 100 个字符")] = None
    key: Annotated[str | None, NotBlank("参数键名长度不能为空"), Size(100, "参数键名长度不能超过 100 个字符")] = None
    value: Annotated[str | None, NotBlank("参数键值不能为空"), Size(500, "参数键值长度不能超过 500 个字符")] = None
    visible: Annotated[bool | None, NotNull("是否可见不能为空")] = None
    remark: str | None = None


class ConfigRespVO(RespModel):
    id: int
    category: str | None
    name: str | None
    key: str | None
    value: str | None
    type: int
    visible: bool
    remark: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> ConfigRespVO:
        return cls(
            id=row["id"],
            category=row["category"],
            name=row["name"],
            key=row["config_key"],
            value=row["value"],
            type=row["type"],
            visible=bool(row["visible"]),
            remark=row["remark"],
            create_time=row["create_time"],
        )
