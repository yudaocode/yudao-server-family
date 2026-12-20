//! 操作分类，对应 Java `OperateTypeEnum`，取值逐一对齐 Java。

/// 查询。
pub const GET: i16 = 1;
/// 新增。
pub const CREATE: i16 = 2;
/// 修改。
pub const UPDATE: i16 = 3;
/// 删除。
pub const DELETE: i16 = 4;
/// 导出。
pub const EXPORT: i16 = 5;
/// 导入。
pub const IMPORT: i16 = 6;
/// 其它。
pub const OTHER: i16 = 0;
