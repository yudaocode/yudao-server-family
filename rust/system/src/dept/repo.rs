//! `system_dept` 的读写。按租户隔离（`DeptDO extends TenantBaseDO`），并受部门数据权限约束
//! （`id` 列，见 `DataPermissionConfiguration`）。每个函数显式带租户与数据范围条件。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, PaginatorTrait, QueryFilter,
};
use yudao_framework::Result;
use yudao_framework::common::util::str::has_text;
use yudao_framework::datapermission::DataScope;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::tenant::TenantCtx;

use crate::entity::dept::{ActiveModel, Column, Entity, Model};

/// 数据范围的部门编号含 `null` 时报系统异常（见 [`DataScope::dept_condition`]）。
fn scoped(tenant: &TenantCtx, scope: &DataScope) -> Result<sea_orm::Select<Entity>> {
    Ok(Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(scope.dept_condition(Column::Id)?)
        .filter(not_deleted(Entity)))
}

pub(crate) async fn select_by_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: i64,
) -> Result<Option<Model>> {
    Ok(scoped(tenant, scope)?
        .filter(Column::Id.eq(id))
        .one(db)
        .await?)
}

pub(crate) async fn select_by_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    ids: &[i64],
) -> Result<Vec<Model>> {
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    Ok(scoped(tenant, scope)?
        .filter(Column::Id.is_in(ids.iter().copied()))
        .all(db)
        .await?)
}

/// Java `DeptMapper#selectList(DeptListReqVO)`：`name LIKE`、`status =`，SQL 不排序。
pub(crate) async fn select_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    name: Option<&str>,
    status: Option<i32>,
) -> Result<Vec<Model>> {
    let mut select = scoped(tenant, scope)?;
    if let Some(name) = name.filter(|name| has_text(name)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    Ok(select.all(db).await?)
}

pub(crate) async fn select_by_parent_id_and_name<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    parent_id: i64,
    name: &str,
) -> Result<Option<Model>> {
    select_one(
        scoped(tenant, scope)?
            .filter(Column::ParentId.eq(parent_id))
            .filter(Column::Name.eq(name)),
        db,
    )
    .await
}

pub(crate) async fn count_by_parent_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    parent_id: i64,
) -> Result<u64> {
    Ok(scoped(tenant, scope)?
        .filter(Column::ParentId.eq(parent_id))
        .count(db)
        .await?)
}

pub(crate) async fn select_list_by_parent_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    parent_ids: &[i64],
) -> Result<Vec<Model>> {
    if parent_ids.is_empty() {
        return Ok(Vec::new());
    }
    Ok(scoped(tenant, scope)?
        .filter(Column::ParentId.is_in(parent_ids.iter().copied()))
        .all(db)
        .await?)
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

/// `updateById`：只更新给出的列（`Set`），租户与数据范围外影响 0 行。
pub(crate) async fn update_by_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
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
        .filter(scope.dept_condition(Column::Id)?)
        .filter(not_deleted(Entity))
        .exec(db)
        .await?
        .rows_affected)
}

pub(crate) async fn delete_by_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    ids: &[i64],
    operator: Option<String>,
) -> Result<u64> {
    if ids.is_empty() {
        return Ok(0);
    }
    // MyBatis-Plus `deleteById`/`deleteByIds` 带更新填充：写 updater 与 update_time
    Ok(mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .filter(tenant.condition(Column::TenantId))
        .filter(scope.dept_condition(Column::Id)?)
        .exec(db)
        .await?
        .rows_affected)
}
