//! Java `CodegenTemplateTypeEnum`。

/// 单表（增删改查）。
pub(crate) const ONE: i32 = 1;
/// 树表（增删改查）。
pub(crate) const TREE: i32 = 2;
/// 主子表的主表（标准模式）。
pub(crate) const MASTER_NORMAL: i32 = 10;
/// 主子表的主表（ERP 模式）。
pub(crate) const MASTER_ERP: i32 = 11;
/// 主子表的主表（内嵌模式）。
pub(crate) const MASTER_INNER: i32 = 12;
/// 主子表的子表。
pub(crate) const SUB: i32 = 15;

/// 三种主表，按 `infra_codegen_table.template_type` 的列类型取 `i16`。
pub(crate) const MASTERS: [i16; 3] = [10, 11, 12];
