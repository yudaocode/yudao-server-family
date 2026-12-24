//! `system_dict_type` 的读写。在忽略租户清单里（`DictTypeDO` 标注 `@TenantIgnore`，表没有 `tenant_id`）。

use chrono::NaiveDateTime;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{not_deleted, select_one};
use yudao_framework::web::paginate;

use crate::entity::dict_type::{ActiveModel, Column, Entity, Model};

fn alive() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

pub(crate) async fn select_by_id<C: ConnectionTrait>(db: &C, id: i64) -> Result<Option<Model>> {
    Ok(alive().filter(Column::Id.eq(id)).one(db).await?)
}

pub(crate) async fn select_by_ids<C: ConnectionTrait>(db: &C, ids: &[i64]) -> Result<Vec<Model>> {
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    Ok(alive()
        .filter(Column::Id.is_in(ids.iter().copied()))
        .all(db)
        .await?)
}

pub(crate) async fn select_by_type<C: ConnectionTrait>(
    db: &C,
    kind: &str,
) -> Result<Option<Model>> {
    select_one(alive().filter(Column::Type.eq(kind)), db).await
}

pub(crate) async fn select_by_name<C: ConnectionTrait>(
    db: &C,
    name: &str,
) -> Result<Option<Model>> {
    select_one(alive().filter(Column::Name.eq(name)), db).await
}

pub(crate) async fn select_list<C: ConnectionTrait>(db: &C) -> Result<Vec<Model>> {
    Ok(alive().all(db).await?)
}

/// Java `DictTypeMapper#selectPage`：`name LIKE`、`type LIKE`、`status =`、`create_time BETWEEN`，`ORDER BY id DESC`。
pub(crate) async fn select_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    name: Option<&str>,
    kind: Option<&str>,
    status: Option<i32>,
    create_time: [Option<NaiveDateTime>; 2],
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(name) = name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(kind) = kind.filter(|value| has_text(value)) {
        select = select.filter(Column::Type.contains(kind));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    select = select.filter(between(Column::CreateTime, create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// MyBatis-Plus `betweenIfPresent`：两端都有用 `BETWEEN`，只有一端用 `>=` 或 `<=`。
pub(crate) fn between<C: ColumnTrait>(
    column: C,
    range: [Option<NaiveDateTime>; 2],
) -> sea_orm::Condition {
    let condition = sea_orm::Condition::all();
    match range {
        [Some(begin), Some(end)] => condition.add(column.between(begin, end)),
        [Some(begin), None] => condition.add(column.gte(begin)),
        [None, Some(end)] => condition.add(column.lte(end)),
        [None, None] => condition,
    }
}

pub(crate) async fn insert<C: ConnectionTrait>(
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

pub(crate) async fn update_by_id<C: ConnectionTrait>(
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

/// Java `updateToDelete`：`UPDATE system_dict_type SET deleted = 1, deleted_time = ? WHERE id = ?`（手写 SQL，不带逻辑删除条件）。
pub(crate) async fn update_to_delete<C: ConnectionTrait>(
    db: &C,
    id: i64,
    deleted_time: NaiveDateTime,
) -> Result<()> {
    Entity::update_many()
        .col_expr(sea_orm::sea_query::Alias::new("deleted"), Expr::value(1))
        .col_expr(Column::DeletedTime, Expr::value(deleted_time))
        .filter(Column::Id.eq(id))
        .exec(db)
        .await?;
    Ok(())
}
