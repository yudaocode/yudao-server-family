//! `system_tenant_package` 的读写。在忽略租户清单里（`TenantPackageDO` 标注 `@TenantIgnore`，表没有 `tenant_id`）。

use chrono::NaiveDateTime;
use sea_orm::sea_query::{Expr, LockType};
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
    QuerySelect,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::web::paginate;

use crate::dict::dict_type::repo::between;
use crate::entity::tenant_package::{ActiveModel, Column, Entity, Model};

fn alive() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

pub(crate) async fn select_by_id<C: ConnectionTrait>(db: &C, id: i64) -> Result<Option<Model>> {
    Ok(alive().filter(Column::Id.eq(id)).one(db).await?)
}

/// 换套餐和批量删除统一按编号升序加锁，避免同时申请多把锁时顺序相反。
pub(crate) async fn lock_by_ids<C: ConnectionTrait>(
    db: &C,
    ids: &[i64],
    lock: LockType,
) -> Result<Vec<Model>> {
    Ok(alive()
        .filter(Column::Id.is_in(ids.iter().copied()))
        .order_by_asc(Column::Id)
        .lock(lock)
        .all(db)
        .await?)
}

pub(crate) async fn select_by_name<C: ConnectionTrait>(
    db: &C,
    name: &str,
) -> Result<Option<Model>> {
    select_one(alive().filter(Column::Name.eq(name)), db).await
}

pub(crate) async fn select_list_by_status<C: ConnectionTrait>(
    db: &C,
    status: i16,
) -> Result<Vec<Model>> {
    Ok(alive().filter(Column::Status.eq(status)).all(db).await?)
}

pub(crate) async fn select_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    name: Option<&str>,
    status: Option<i32>,
    remark: Option<&str>,
    create_time: [Option<NaiveDateTime>; 2],
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(name) = name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    if let Some(remark) = remark.filter(|value| has_text(value)) {
        select = select.filter(Column::Remark.contains(remark));
    }
    select = select.filter(between(Column::CreateTime, create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

pub(crate) async fn insert<C: ConnectionTrait>(
    db: &C,
    mut model: ActiveModel,
    operator: Option<String>,
) -> Result<Model> {
    let now = yudao_framework::common::util::time::now();
    if let Some(operator) = operator {
        model.creator = Set(operator.clone());
        model.updater = Set(Some(operator));
    }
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

pub(crate) async fn delete_by_ids<C: ConnectionTrait>(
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
