//! `system_role` 的读写，按租户隔离（`RoleDO extends TenantBaseDO`），没有数据权限。

use chrono::NaiveDateTime;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, PaginatorTrait, QueryFilter,
    QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;

use crate::dict::dict_type::repo::between;
use crate::entity::role::{ActiveModel, Column, Entity, Model};

fn scoped(tenant: &TenantCtx) -> sea_orm::Select<Entity> {
    Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
}

pub(crate) async fn select_by_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<Model>> {
    Ok(scoped(tenant).filter(Column::Id.eq(id)).one(db).await?)
}

pub(crate) async fn select_one_by<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    column: Column,
    value: &str,
) -> Result<Option<Model>> {
    select_one(scoped(tenant).filter(column.eq(value)), db).await
}

pub(crate) async fn select_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
) -> Result<Vec<Model>> {
    Ok(scoped(tenant).order_by_asc(Column::Id).all(db).await?)
}

pub(crate) async fn select_list_by_status<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    statuses: &[i16],
) -> Result<Vec<Model>> {
    Ok(scoped(tenant)
        .filter(Column::Status.is_in(statuses.iter().copied()))
        .all(db)
        .await?)
}

pub(crate) struct RolePage {
    pub number: Option<i32>,
    pub size: Option<i32>,
}

pub(crate) struct RolePageQuery {
    pub name: Option<String>,
    pub code: Option<String>,
    pub status: Option<i32>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

/// Java `RoleMapper#selectPage`：`ORDER BY sort ASC`。
pub(crate) async fn select_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: RolePage,
    query: RolePageQuery,
) -> Result<PageResult<Model>> {
    let mut select = scoped(tenant);
    if let Some(name) = query.name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(code) = query.code.filter(|value| has_text(value)) {
        select = select.filter(Column::Code.contains(code));
    }
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    let select = select.order_by_asc(Column::Sort);
    let size = page
        .size
        .ok_or_else(|| yudao_framework::Error::internal("pageSize 为空"))?;
    // BaseMapperX 的 -1 直接查全部，不读取 pageNo。其它负值由分页插件跳过计数与 LIMIT。
    if size == -1 {
        return paginate(select, db, PageParam::default().without_paging()).await;
    }
    let number = page
        .number
        .ok_or_else(|| yudao_framework::Error::internal("pageNo 为空"))?;
    if size < 0 {
        return Ok(PageResult::new(select.all(db).await?, 0));
    }
    if size == 0 {
        return Ok(PageResult::new(Vec::new(), select.count(db).await?));
    }
    paginate(
        select,
        db,
        PageParam {
            page_no: number.max(1) as u64,
            page_size: size as u64,
        },
    )
    .await
}

pub(crate) async fn insert<C: ConnectionTrait>(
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

pub(crate) async fn update_by_id<C: ConnectionTrait>(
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

pub(crate) async fn delete_by_ids<C: ConnectionTrait>(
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
