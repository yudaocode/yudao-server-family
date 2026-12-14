"""表、字段定义的默认值，对应 Java CodegenBuilder（规则同 Go 参照 `internal/infra/codegen/builder.go`）。结果是
infra_codegen_table、infra_codegen_column 的列值。"""

from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Any

from app.infra.codegen.meta import DbField, DbTableInfo
from app.infra.codegen.naming import (
    ends_with_ignore_case,
    remove_suffix_ignore_case,
    sanitize_comment,
    sub_after,
    sub_before,
    to_camel_case,
    upper_first,
)

# 模板类型 CodegenTemplateTypeEnum
TEMPLATE_ONE = 1
TEMPLATE_TREE = 2
TEMPLATE_MASTER_NORMAL = 10
TEMPLATE_MASTER_ERP = 11
TEMPLATE_MASTER_INNER = 12
TEMPLATE_SUB = 15

# 生成场景 CodegenSceneEnum
SCENE_ADMIN = 1
SCENE_APP = 2

# CodegenBuilder.BASE_DO_FIELDS：BaseDO 与租户的字段
BASE_DO_FIELDS = frozenset({"createTime", "updateTime", "creator", "updater", "deleted", "tenantId"})

# CodegenBuilder.COLUMN_HTML_TYPE_MAPPINGS：按属性名后缀（忽略大小写，后缀互不重叠）
_HTML_TYPE_MAPPINGS = (
    ("status", "radio"),
    ("sex", "radio"),
    ("type", "select"),
    ("image", "imageUpload"),
    ("file", "fileUpload"),
    ("content", "editor"),
    ("description", "editor"),
    ("demo", "editor"),
    ("time", "datetime"),
    ("date", "datetime"),
)


def is_master_template(template_type: int) -> bool:
    return template_type in (TEMPLATE_MASTER_NORMAL, TEMPLATE_MASTER_ERP, TEMPLATE_MASTER_INNER)


def build_table(info: DbTableInfo) -> dict[str, Any]:
    """CodegenBuilder#buildTable + initTableDefault：以 system_dict_type 为例，模块 system、业务 dicttype、类名
    DictType；类描述去掉英文引号与末尾的「表」。"""
    name = info.name.lower()
    after = sub_after(name, "_")
    return {
        "table_name": info.name,
        "table_comment": info.comment,
        "module_name": sub_before(name, "_"),
        "business_name": to_camel_case(after).lower(),
        "class_name": upper_first(to_camel_case(after)),
        "class_comment": remove_suffix_ignore_case(sanitize_comment(info.comment), "表"),
        "template_type": TEMPLATE_ONE,
    }


def build_columns(table_id: int, fields: Sequence[DbField]) -> list[dict[str, Any]]:
    """CodegenBuilder#buildColumns：排序从 1 开始，Byte 改为 Integer，dictType 从不推导（取列默认值 ''）。

    CREATE_EXCLUDE = {id} ∪ BASE；UPDATE_EXCLUDE = BASE；LIST_EXCLUDE = {id} ∪ BASE − {createTime}；
    LIST_RESULT_EXCLUDE = BASE − {createTime}。
    """
    columns = []
    for index, field in enumerate(fields):
        java_type = "Integer" if field.java_type == "Byte" else field.java_type
        java_field = field.property_name
        primary_key = field.key_flag
        in_base = java_field in BASE_DO_FIELDS
        in_list_exclude = java_field == "id" or (in_base and java_field != "createTime")
        condition = "="
        if ends_with_ignore_case(java_field, "name"):
            condition = "LIKE"
        elif ends_with_ignore_case(java_field, "time") or ends_with_ignore_case(java_field, "date"):
            condition = "BETWEEN"
        columns.append(
            {
                "table_id": table_id,
                "column_name": field.name,
                "data_type": field.jdbc_type,
                "column_comment": sanitize_comment(field.comment),
                "nullable": field.nullable,
                "primary_key": primary_key,
                "ordinal_position": index + 1,
                "java_type": java_type,
                "java_field": java_field,
                "example": example(java_field, field.name),
                "create_operation": not (java_field == "id" or in_base) and not primary_key,
                "update_operation": not in_base or primary_key,
                "list_operation": not in_list_exclude and not primary_key,
                "list_operation_condition": condition,
                "list_operation_result": not (in_base and java_field != "createTime"),
                "html_type": html_type_of(java_field, java_type),
            }
        )
    return columns


def html_type_of(java_field: str, java_type: str) -> str:
    """CodegenBuilder#processColumnUI：先按属性名后缀，Boolean 改为 radio，LocalDateTime 改为 datetime，兜底 input。"""
    if java_type == "Boolean":
        return "radio"
    if java_type == "LocalDateTime":
        return "datetime"
    for suffix, html_type in _HTML_TYPE_MAPPINGS:
        if ends_with_ignore_case(java_field, suffix):
            return html_type
    return "input"


def _ends_with(text: str, *suffixes: str) -> bool:
    return any(ends_with_ignore_case(text, suffix) for suffix in suffixes)


def example(java_field: str, column_name: str) -> str | None:
    """CodegenBuilder#processColumnExample：按属性名、列名后缀给出随机示例值，都不满足时为 None（示例值不涉及安全）。"""
    if _ends_with(java_field, "id", "price", "count"):
        # hutool randomInt(1, Short.MAX_VALUE)：[1, 32767)
        return str(random.randrange(1, 32767))
    if _ends_with(java_field, "name"):
        return random.choice(("张三", "李四", "王五", "赵六", "芋艿"))
    if _ends_with(java_field, "status", "type"):
        return random.choice(("1", "2"))
    if _ends_with(column_name, "url"):
        return "https://www.iocoder.cn"
    if _ends_with(column_name, "reason"):
        return random.choice(("不喜欢", "不对", "不好", "不香"))
    if _ends_with(column_name, "description", "memo", "remark"):
        return random.choice(("你猜", "随便", "你说的对"))
    return None
