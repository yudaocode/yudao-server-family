//! `system_tenant` 的查询。该表在忽略租户清单里（见 crate 文档），不加租户条件。

use chrono::NaiveDateTime;
use sea_orm::sea_query::{Expr, LockType};
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, PaginatorTrait, QueryFilter,
    QueryOrder, QuerySelect,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{find_in_set, mark_deleted_by, not_deleted, select_one};
use yudao_framework::web::paginate;

use crate::dict::dict_type::repo::between;
use crate::entity::tenant::{ActiveModel, Column, Entity, Model};

/// Java `TenantMapper#selectByName`：`selectOne(TenantDO::getName, name)`，带逻辑删除条件。
///
/// 名称比较按列的排序规则 `utf8mb4_unicode_ci`，与 Java 在同一个库上的结果一致。
pub(super) async fn select_by_name<C: ConnectionTrait>(
    db: &C,
    name: &str,
) -> Result<Option<Model>> {
    let select = Entity::find()
        .filter(Column::Name.eq(name))
        .filter(not_deleted(Entity));
    select_one(select, db).await
}

/// Java `TenantMapper#selectById`。
pub(crate) async fn select_by_id<C: ConnectionTrait>(db: &C, id: i64) -> Result<Option<Model>> {
    select_by_id_with_lock(db, id, None).await
}

pub(super) async fn select_by_id_with_lock<C: ConnectionTrait>(
    db: &C,
    id: i64,
    lock: Option<LockType>,
) -> Result<Option<Model>> {
    let mut select = Entity::find_by_id(id).filter(not_deleted(Entity));
    if let Some(lock) = lock {
        select = select.lock(lock);
    }
    Ok(select.one(db).await?)
}

/// Java `TenantMapper#selectListByStatus`，不排序。
pub(super) async fn select_list_by_status<C: ConnectionTrait>(
    db: &C,
    status: i16,
) -> Result<Vec<Model>> {
    Ok(Entity::find()
        .filter(Column::Status.eq(status))
        .filter(not_deleted(Entity))
        .all(db)
        .await?)
}

/// Java `TenantMapper#selectListByWebsite`：`FIND_IN_SET(website, websites)`，不排序。
pub(super) async fn select_list_by_website<C: ConnectionTrait>(
    db: &C,
    website: &str,
) -> Result<Vec<Model>> {
    Ok(Entity::find()
        .filter(find_in_set(db.get_database_backend(), "websites", website))
        .filter(not_deleted(Entity))
        .all(db)
        .await?)
}

pub(super) async fn select_list_by_package_id<C: ConnectionTrait>(
    db: &C,
    package_id: i64,
) -> Result<Vec<Model>> {
    Ok(Entity::find()
        .filter(Column::PackageId.eq(package_id))
        .filter(not_deleted(Entity))
        .all(db)
        .await?)
}

pub(super) async fn count_by_package_id<C: ConnectionTrait>(
    db: &C,
    package_id: i64,
) -> Result<u64> {
    Ok(Entity::find()
        .filter(Column::PackageId.eq(package_id))
        .filter(not_deleted(Entity))
        .count(db)
        .await?)
}

pub(super) struct TenantPageQuery {
    pub name: Option<String>,
    pub contact_name: Option<String>,
    pub contact_mobile: Option<String>,
    pub status: Option<i32>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

/// Java `TenantMapper#selectPage`，`ORDER BY id DESC`。
pub(super) async fn select_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: TenantPageQuery,
) -> Result<PageResult<Model>> {
    let mut select = Entity::find().filter(not_deleted(Entity));
    for (column, value) in [
        (Column::Name, query.name),
        (Column::ContactName, query.contact_name),
        (Column::ContactMobile, query.contact_mobile),
    ] {
        if let Some(value) = value.filter(|value| has_text(value)) {
            select = select.filter(column.contains(value));
        }
    }
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

pub(super) async fn insert<C: ConnectionTrait>(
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
