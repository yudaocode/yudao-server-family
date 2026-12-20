"""代码生成的模板类型，对应 Java CodegenTemplateTypeEnum。"""

from __future__ import annotations

TEMPLATE_ONE = 1  # 单表（增删改查）
TEMPLATE_TREE = 2  # 树表（增删改查）
TEMPLATE_MASTER_NORMAL = 10  # 主子表 - 主表 - 普通模式
TEMPLATE_MASTER_ERP = 11  # 主子表 - 主表 - ERP 模式
TEMPLATE_MASTER_INNER = 12  # 主子表 - 主表 - 内嵌模式
TEMPLATE_SUB = 15  # 主子表 - 子表
