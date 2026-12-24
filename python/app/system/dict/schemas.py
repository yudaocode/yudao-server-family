from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.web.request import Int32, Int64, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import InEnum, NotBlank, NotNull, Size


class DictTypeSaveReqVO(ReqModel):
    """管理后台 - 字典类型创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    name: Annotated[str | None, NotBlank("字典名称不能为空"), Size(100, "字典类型名称长度不能超过100个字符")] = None
    type: Annotated[str | None, NotNull("字典类型不能为空"), Size(100, "字典类型类型长度不能超过 100 个字符")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空")] = None
    remark: str | None = None


class DictTypeRespVO(RespModel):
    id: int
    name: str | None
    type: str | None
    status: int
    remark: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> DictTypeRespVO:
        return cls(
            id=row["id"],
            name=row["name"],
            type=row["type"],
            status=row["status"],
            remark=row["remark"],
            create_time=row["create_time"],
        )


class DictTypeSimpleRespVO(RespModel):
    id: int
    name: str | None
    type: str | None

    @classmethod
    def of(cls, row: RowMapping) -> DictTypeSimpleRespVO:
        return cls(id=row["id"], name=row["name"], type=row["type"])


class DictDataSaveReqVO(ReqModel):
    """管理后台 - 字典数据创建/修改 Request VO。"""

    id: Annotated[int | None, Int64] = None
    sort: Annotated[int | None, Int32, NotNull("显示顺序不能为空")] = None
    label: Annotated[str | None, NotBlank("字典标签不能为空"), Size(100, "字典标签长度不能超过100个字符")] = None
    value: Annotated[str | None, NotBlank("字典键值不能为空"), Size(100, "字典键值长度不能超过100个字符")] = None
    dict_type: Annotated[str | None, NotBlank("字典类型不能为空"), Size(100, "字典类型长度不能超过100个字符")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空"), InEnum(STATUS_VALUES, "修改状态必须是 {value}")] = (
        None
    )
    color_type: str | None = None
    css_class: str | None = None
    remark: str | None = None


class DictDataRespVO(RespModel):
    id: int
    sort: int
    label: str | None
    value: str | None
    dict_type: str | None
    status: int
    color_type: str | None
    css_class: str | None
    remark: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> DictDataRespVO:
        return cls(
            id=row["id"],
            sort=row["sort"],
            label=row["label"],
            value=row["value"],
            dict_type=row["dict_type"],
            status=row["status"],
            color_type=row["color_type"],
            css_class=row["css_class"],
            remark=row["remark"],
            create_time=row["create_time"],
        )


class DictDataSimpleRespVO(RespModel):
    dict_type: str | None
    value: str | None
    label: str | None
    color_type: str | None
    css_class: str | None

    @classmethod
    def of(cls, row: RowMapping) -> DictDataSimpleRespVO:
        return cls(
            dict_type=row["dict_type"],
            value=row["value"],
            label=row["label"],
            color_type=row["color_type"],
            css_class=row["css_class"],
        )


class AppDictDataRespVO(RespModel):
    id: int
    label: str | None
    value: str | None
    dict_type: str | None

    @classmethod
    def of(cls, row: RowMapping) -> AppDictDataRespVO:
        return cls(id=row["id"], label=row["label"], value=row["value"], dict_type=row["dict_type"])
