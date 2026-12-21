use sea_orm::sea_query::{Alias, Expr, ExprTrait};
use sea_orm::{EntityTrait, QueryFilter, UpdateMany};

use crate::common::util::time::now;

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

/// 主键逻辑删除：MyBatis-Plus 3.5.18.1 的 `deleteById`/`deleteByIds` 带更新填充（`DefaultDBFieldHandler`），
/// `SET deleted = 1, update_time = <应用时钟>, updater = <登录用户编号，没有时为 NULL>`。按条件删除
/// （`delete(Wrapper)`，如 `deleteListByRoleId`）不填充，用 [`mark_deleted`]。
pub fn mark_deleted_by<E: EntityTrait>(
    update: UpdateMany<E>,
    operator: Option<String>,
) -> UpdateMany<E> {
    mark_deleted(update)
        .col_expr(Alias::new("update_time"), Expr::value(now()))
        .col_expr(Alias::new("updater"), Expr::value(operator))
}

/// 布尔型逻辑删除列的未删除条件 `<table>.deleted = false`（代码生成的表：MySQL `bit(1)`、`tinyint(1)` 与
/// PostgreSQL `boolean`）。PostgreSQL 的 `boolean` 不能与整数比较，`deleted = 0` 报 `boolean = integer`；
/// MySQL 把布尔值当 0、1，两种库都按布尔绑定。
pub fn not_deleted_bool<E: EntityTrait>(entity: E) -> Expr {
    Expr::col((entity, Alias::new(DELETED_COLUMN))).eq(false)
}

/// 布尔型逻辑删除列的逻辑删除：`UPDATE ... SET deleted = true WHERE <条件> AND deleted = false`。
pub fn mark_deleted_bool<E: EntityTrait>(update: UpdateMany<E>) -> UpdateMany<E> {
    update
        .col_expr(Alias::new(DELETED_COLUMN), Expr::value(true))
        .filter(not_deleted_bool(E::default()))
}
