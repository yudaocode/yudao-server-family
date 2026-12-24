from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from sqlalchemy import RowMapping

from app.framework.web.request import Int32, Int64, NullableStringList, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import NotNull, Pattern, assert_true

_LOWER_NAME = r"^[a-z][a-z0-9]*$"
_CLASS_NAME = r"^[A-Z][A-Za-z0-9]*$"


class DatabaseTableRespVO(RespModel):
    name: str
    comment: str


class CodegenCreateListReqVO(ReqModel):
    """tableNames 的 null 成员同空串：排除系统表后导入排序的第一张表（DatabaseTableServiceImpl#getTableList0）。"""

    data_source_config_id: Annotated[int | None, Int64, NotNull("数据源配置的编号不能为空")] = None
    table_names: Annotated[list[str | None] | None, NullableStringList, NotNull("表名数组不能为空")] = None


class CodegenTableSaveReqVO(ReqModel):
    id: Annotated[int | None, Int64] = None
    scene: Annotated[int | None, Int32, NotNull("导入类型不能为空")] = None
    table_name: Annotated[str | None, NotNull("表名称不能为空")] = None
    table_comment: Annotated[str | None, NotNull("表描述不能为空")] = None
    remark: str | None = None
    module_name: Annotated[
        str | None, NotNull("模块名不能为空"), Pattern(_LOWER_NAME, "模块名只能由小写字母和数字组成，且不能以数字开头")
    ] = None
    business_name: Annotated[
        str | None, NotNull("业务名不能为空"), Pattern(_LOWER_NAME, "业务名只能由小写字母和数字组成，且不能以数字开头")
    ] = None
    class_name: Annotated[
        str | None, NotNull("类名称不能为空"), Pattern(_CLASS_NAME, "类名称必须以大写字母开头，且只能由字母和数字组成")
    ] = None
    class_comment: Annotated[str | None, NotNull("类描述不能为空")] = None
    author: Annotated[str | None, NotNull("作者不能为空")] = None
    template_type: Annotated[int | None, Int32, NotNull("模板类型不能为空")] = None
    front_type: Annotated[int | None, Int32, NotNull("前端类型不能为空")] = None
    parent_menu_id: Annotated[int | None, Int64] = None
    master_table_id: Annotated[int | None, Int64] = None
    sub_join_column_id: Annotated[int | None, Int64] = None
    sub_join_many: bool | None = None
    tree_parent_column_id: Annotated[int | None, Int64] = None
    tree_name_column_id: Annotated[int | None, Int64] = None

    @assert_true("上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段")
    def is_parent_menu_id_valid(self) -> bool:
        """管理后台场景必须选上级菜单。isSubValid、isTreeValid 把 Integer 与枚举对象比较，恒为通过，不校验。"""
        return not (self.scene == 1 and self.parent_menu_id is None)

    def values(self) -> dict[str, Any]:
        """updateById（NOT_NULL 策略）：只更新非 null 的属性；dataSourceConfigId 不在请求里，不修改。"""
        names = (
            "scene",
            "table_name",
            "table_comment",
            "remark",
            "module_name",
            "business_name",
            "class_name",
            "class_comment",
            "author",
            "template_type",
            "front_type",
            "parent_menu_id",
            "master_table_id",
            "sub_join_column_id",
            "sub_join_many",
            "tree_parent_column_id",
            "tree_name_column_id",
        )
        return {name: getattr(self, name) for name in names if getattr(self, name) is not None}


class CodegenColumnSaveReqVO(ReqModel):
    id: Annotated[int | None, Int64] = None
    table_id: Annotated[int | None, Int64, NotNull("表编号不能为空")] = None
    column_name: Annotated[str | None, NotNull("字段名不能为空")] = None
    data_type: Annotated[str | None, NotNull("字段类型不能为空")] = None
    column_comment: Annotated[str | None, NotNull("字段描述不能为空")] = None
    nullable: Annotated[bool | None, NotNull("是否允许为空不能为空")] = None
    primary_key: Annotated[bool | None, NotNull("是否主键不能为空")] = None
    ordinal_position: Annotated[int | None, Int32, NotNull("排序不能为空")] = None
    java_type: Annotated[str | None, NotNull("Java 属性类型不能为空")] = None
    java_field: Annotated[str | None, NotNull("Java 属性名不能为空")] = None
    dict_type: str | None = None
    example: str | None = None
    create_operation: Annotated[bool | None, NotNull("是否为 Create 创建操作的字段不能为空")] = None
    update_operation: Annotated[bool | None, NotNull("是否为 Update 更新操作的字段不能为空")] = None
    list_operation: Annotated[bool | None, NotNull("是否为 List 查询操作的字段不能为空")] = None
    list_operation_condition: Annotated[str | None, NotNull("List 查询操作的条件类型不能为空")] = None
    list_operation_result: Annotated[bool | None, NotNull("是否为 List 查询操作的返回字段不能为空")] = None
    html_type: Annotated[str | None, NotNull("显示类型不能为空")] = None

    def values(self) -> dict[str, Any]:
        """updateById（NOT_NULL 策略）：dictType、example 为 null 时不更新；tableId 照写（不校验字段是否属于该表）。"""
        names = [name for name in type(self).model_fields if name != "id"]
        return {name: getattr(self, name) for name in names if getattr(self, name) is not None}


class CodegenTableRespVO(RespModel):
    id: int
    scene: int
    table_name: str | None
    table_comment: str | None
    remark: str | None
    module_name: str | None
    business_name: str | None
    class_name: str | None
    class_comment: str | None
    author: str | None
    template_type: int
    front_type: int
    parent_menu_id: int | None
    master_table_id: int | None
    sub_join_column_id: int | None
    sub_join_many: bool | None
    tree_parent_column_id: int | None
    tree_name_column_id: int | None
    data_source_config_id: int
    create_time: datetime | None
    update_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> CodegenTableRespVO:
        return cls(**{name: row[name] for name in cls.model_fields})


class CodegenColumnRespVO(RespModel):
    id: int
    table_id: int
    column_name: str | None
    data_type: str | None
    column_comment: str | None
    nullable: bool
    primary_key: bool
    ordinal_position: int
    java_type: str | None
    java_field: str | None
    dict_type: str | None
    example: str | None
    create_operation: bool
    update_operation: bool
    list_operation: bool
    list_operation_condition: str | None
    list_operation_result: bool
    html_type: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> CodegenColumnRespVO:
        return cls(**{name: row[name] for name in cls.model_fields})


class CodegenDetailRespVO(RespModel):
    table: CodegenTableRespVO | None
    columns: list[CodegenColumnRespVO]


class CodegenPreviewRespVO(RespModel):
    file_path: str
    code: str
