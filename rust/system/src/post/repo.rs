//! `system_post` 的读写。`PostDO` 继承 `BaseDO` 但没有 `@TenantIgnore`，Java 的租户拦截器照样
//! 按 `tenant_id` 过滤和写入，所以这里按租户隔离。没有数据权限。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;

use crate::entity::post::{ActiveModel, Column, Entity, Model};

fn scoped(tenant: &TenantCtx) -> sea_orm::Select<Entity> {
    Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
}

pub(super) async fn select_by_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<Model>> {
    Ok(scoped(tenant).filter(Column::Id.eq(id)).one(db).await?)
}

pub(super) async fn select_by_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
) -> Result<Vec<Model>> {
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    Ok(scoped(tenant)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .all(db)
        .await?)
}

pub(super) async fn select_by_name<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    name: &str,
) -> Result<Option<Model>> {
    select_one(scoped(tenant).filter(Column::Name.eq(name)), db).await
}

pub(super) async fn select_by_code<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    code: &str,
) -> Result<Option<Model>> {
    select_one(scoped(tenant).filter(Column::Code.eq(code)), db).await
}

pub(super) async fn select_list_by_status<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    statuses: &[i16],
) -> Result<Vec<Model>> {
    Ok(scoped(tenant)
        .filter(Column::Status.is_in(statuses.iter().copied()))
        .all(db)
        .await?)
}

/// Java `PostMapper#selectPage`：`code LIKE`、`name LIKE`、`status =`，`ORDER BY id DESC`。
pub(super) async fn select_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    code: Option<&str>,
    name: Option<&str>,
    status: Option<i32>,
) -> Result<PageResult<Model>> {
    let mut select = scoped(tenant);
    if let Some(code) = code.filter(|value| has_text(value)) {
        select = select.filter(Column::Code.contains(code));
    }
    if let Some(name) = name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

pub(super) async fn insert<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    mut model: ActiveModel,
    operator: Option<String>,
) -> Result<Model> {
    let now = yudao_framework::common::util::time::now();
    model.creator = Set(operator.clone());
    model.updater = Set(operator);
    model.create_time = Set(now);
    model.update_time = Set(now);
    model.tenant_id = Set(tenant.insert_id()?);
    yudao_framework::db::insert_returning(
        db,
        model,
        tenant.condition(Column::TenantId).add(not_deleted(Entity)),
    )
    .await
}

pub(super) async fn update_by_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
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
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?
        .rows_affected)
}

pub(super) async fn delete_by_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
    operator: Option<String>,
) -> Result<u64> {
    if ids.is_empty() {
        return Ok(0);
    }
    Ok(mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .filter(tenant.condition(Column::TenantId))
        .exec(db)
        .await?
        .rows_affected)
}
