use sea_orm::EntityTrait;
use sea_orm::sea_query::{Alias, Expr, ExprTrait};

/// 逻辑删除列，对应 Java `BaseDO#deleted` 与 MyBatis-Plus `logic-delete-field`。
///
/// entity 不映射这一列；MySQL 为 `bit(1)`，未删除为 0。
pub(super) const DELETED_COLUMN: &str = "deleted";
const NOT_DELETED: i32 = 0;

/// 未删除条件 `<table>.deleted = 0`，对应 MyBatis-Plus 查询时自动追加的逻辑删除条件。
pub fn not_deleted<E: EntityTrait>(entity: E) -> Expr {
    Expr::col((entity, Alias::new(DELETED_COLUMN))).eq(NOT_DELETED)
}
