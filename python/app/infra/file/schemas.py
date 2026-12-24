from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from sqlalchemy import RowMapping

from app.framework.web.request import Int32, Int64, JavaMap, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import NotNull
from app.infra.file.client import parse_stored_config


class FileConfigSaveReqVO(ReqModel):
    """管理后台 - 文件配置创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotNull("配置名不能为空")] = None
    storage: Annotated[int | None, Int32, NotNull("存储器不能为空")] = None
    config: Annotated[dict[str, Any] | None, JavaMap, NotNull("存储配置不能为空")] = None
    remark: str | None = None


class FileConfigRespVO(RespModel):
    id: int
    name: str | None
    storage: int
    master: bool
    config: dict[str, Any] | None
    remark: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> FileConfigRespVO:
        """config 按 `@class` 解析后写出（Java 读出该行时由 FileClientConfigTypeHandler 解析，失败按系统异常；
        NULL 与空白读成 null）。"""
        config = parse_stored_config(row["config"])
        return cls(
            id=row["id"],
            name=row["name"],
            storage=row["storage"],
            master=bool(row["master"]),
            config=None if config is None else config.to_wire(),
            remark=row["remark"],
            create_time=row["create_time"],
        )


class FileCreateReqVO(ReqModel):
    """管理后台 - 文件创建 Request VO（前端直传后登记）。type 由服务端按文件名识别后覆盖。"""

    config_id: Annotated[int | None, Int64, NotNull("文件配置编号不能为空")] = None
    path: Annotated[str | None, NotNull("文件路径不能为空")] = None
    name: Annotated[str | None, NotNull("原文件名不能为空")] = None
    url: Annotated[str | None, NotNull("文件 URL不能为空")] = None
    type: str | None = None
    size: Annotated[int | None, Int64] = None


class FilePresignedUrlRespVO(RespModel):
    config_id: int
    upload_url: str
    url: str
    path: str


class FileRespVO(RespModel):
    id: int
    config_id: int | None
    path: str | None
    name: str | None
    url: str | None
    type: str | None
    size: int | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> FileRespVO:
        return cls(
            id=row["id"],
            config_id=row["config_id"],
            path=row["path"],
            name=row["name"],
            url=row["url"],
            type=row["type"],
            size=row["size"],
            create_time=row["create_time"],
        )
