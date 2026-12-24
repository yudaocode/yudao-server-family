from __future__ import annotations

from datetime import datetime
from typing import Annotated

from app.framework.web.request import Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import NotNull


class DataSourceConfigSaveReqVO(ReqModel):
    """管理后台 - 数据源配置创建/修改 Request VO：各字段只要求非 null。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotNull("数据源名称不能为空")] = None
    url: Annotated[str | None, NotNull("数据源连接不能为空")] = None
    username: Annotated[str | None, NotNull("用户名不能为空")] = None
    password: Annotated[str | None, NotNull("密码不能为空")] = None


class DataSourceConfigRespVO(RespModel):
    """不含密码；主库的 createTime 为 null。"""

    id: int
    name: str | None
    url: str | None
    username: str | None
    create_time: datetime | None
