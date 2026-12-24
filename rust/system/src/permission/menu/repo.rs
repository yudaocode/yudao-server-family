//! `system_menu` 的读写。在忽略租户清单里（`MenuDO` 标注 `@TenantIgnore`，表没有 `tenant_id`）。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, PaginatorTrait, QueryFilter,
};
use yudao_framework::Result;
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};

use crate::entity::menu::{ActiveModel, Column, Entity, Model};

fn alive() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

pub(super) async fn select_by_id<C: ConnectionTrait>(db: &C, id: i64) -> Result<Option<Model>> {
    Ok(alive().filter(Column::Id.eq(id)).one(db).await?)
}

pub(super) async fn select_by_parent_id_and_name<C: ConnectionTrait>(
    db: &C,
    parent_id: i64,
    name: &str,
) -> Result<Option<Model>> {
    select_one(
        alive()
            .filter(Column::ParentId.eq(parent_id))
            .filter(Column::Name.eq(name)),
        db,
    )
    .await
}

pub(super) async fn select_by_component_name<C: ConnectionTrait>(
    db: &C,
    component_name: &str,
) -> Result<Option<Model>> {
    select_one(alive().filter(Column::ComponentName.eq(component_name)), db).await
}

pub(super) async fn count_by_parent_id<C: ConnectionTrait>(db: &C, parent_id: i64) -> Result<u64> {
    Ok(alive()
        .filter(Column::ParentId.eq(parent_id))
        .count(db)
        .await?)
}

/// Java `MenuMapper#selectList(MenuListReqVO)`：`name LIKE`、`status =`，SQL 不排序。
pub(super) async fn select_list<C: ConnectionTrait>(
    db: &C,
    name: Option<&str>,
    status: Option<i32>,
) -> Result<Vec<Model>> {
    let mut select = alive();
    if let Some(name) = name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    Ok(select.all(db).await?)
}

pub(super) async fn insert<C: ConnectionTrait>(
    db: &C,
    mut model: ActiveModel,
    operator: Option<String>,
) -> Result<Model> {
    let now = yudao_framework::common::util::time::now();
    model.creator = Set(operator.clone());
    model.updater = Set(operator);
    model.create_time = Set(now);
    model.update_time = Set(now);
    yudao_framework::db::insert_returning(db, model, not_deleted(Entity)).await
}

pub(super) async fn update_by_id<C: ConnectionTrait>(
    db: &C,
    id: i64,
    columns: Vec<(Column, sea_orm::Value)>,
    operator: Option<String>,
) -> Result<u64> {
    let mut update = Entity::update_many()
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    for (column, value) in columns {
        update = update.col_expr(column, Expr::value(value));
    }
    Ok(update
        .filter(Column::Id.eq(id))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?
        .rows_affected)
}

pub(super) async fn delete_by_ids<C: ConnectionTrait>(
    db: &C,
    ids: &[i64],
    operator: Option<String>,
) -> Result<u64> {
    if ids.is_empty() {
        return Ok(0);
    }
    Ok(mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?
        .rows_affected)
}
