use sea_orm::sea_query::{Alias, Expr, ExprTrait};
use sea_orm::{EntityTrait, QueryFilter, UpdateMany};

/// 逻辑删除列，对应 Java `BaseDO#deleted` 与 MyBatis-Plus `logic-delete-field`。
///
/// entity 不映射这一列；MySQL 为 `bit(1)`，未删除为 0，已删除为 1。
pub(super) const DELETED_COLUMN: &str = "deleted";
const NOT_DELETED: i32 = 0;
const DELETED: i32 = 1;

/// 未删除条件 `<table>.deleted = 0`，对应 MyBatis-Plus 查询时自动追加的逻辑删除条件。
pub fn not_deleted<E: EntityTrait>(entity: E) -> Expr {
    Expr::col((entity, Alias::new(DELETED_COLUMN))).eq(NOT_DELETED)
}

/// 逻辑删除：`UPDATE ... SET deleted = 1 WHERE <条件> AND deleted = 0`，对应 MyBatis-Plus 的 `deleteById` 等。
pub fn mark_deleted<E: EntityTrait>(update: UpdateMany<E>) -> UpdateMany<E> {
    update
        .col_expr(Alias::new(DELETED_COLUMN), Expr::value(DELETED))
        .filter(not_deleted(E::default()))
}
