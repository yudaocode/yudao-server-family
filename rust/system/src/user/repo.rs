//! `system_users` 的查询。该表按租户隔离（Java `AdminUserDO extends TenantBaseDO`），每个函数显式带租户条件；
//! 管理接口另带部门数据范围（`DataScope`）。登录、令牌用的函数不带数据范围，对应 Java 未登录时规则不生效。

use sea_orm::sea_query::Expr;
use sea_orm::{ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QuerySelect};
use yudao_framework::Result;
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{not_deleted, select_one};
use yudao_framework::tenant::TenantCtx;

use crate::entity::user::{Column, Entity, Model};

/// Java `AdminUserMapper#selectByUsername`。
pub(crate) async fn select_by_username<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    username: &str,
) -> Result<Option<Model>> {
    let select = Entity::find()
        .filter(Column::Username.eq(username))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity));
    select_one(select, db).await
}

/// Java `AdminUserMapper#selectByMobile`（租户内，免登录的短信登录、找回密码用，不带数据范围）。
pub(crate) async fn select_by_mobile<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    mobile: &str,
) -> Result<Option<Model>> {
    let select = Entity::find()
        .filter(Column::Mobile.eq(mobile))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity));
    select_one(select, db).await
}

/// 免登录的找回密码：只更新密码（Java `updateUserPassword` 在未登录时没有操作人，操作日志也写不进去）。
pub(crate) async fn update_password<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
    encoded_password: &str,
) -> Result<u64> {
    Ok(Entity::update_many()
        .col_expr(Column::Password, Expr::value(encoded_password))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        )
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?
        .rows_affected)
}

/// Java `AdminUserMapper#selectById`（租户内）。
pub(crate) async fn select_by_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<Model>> {
    Ok(Entity::find()
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
        .one(db)
        .await?)
}

/// 签发令牌前对用户行加共享锁（`FOR SHARE`）并返回最新状态。
///
/// 禁用、删除用户在同一事务里先改用户行再吊销令牌；签发方先拿共享锁，两者按用户行串行：
/// 吊销先提交时这里读到禁用或已删除，签发先提交时吊销方随后能查到新令牌。
pub(crate) async fn lock_for_token<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<Model>> {
    Ok(Entity::find()
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
        .lock_shared()
        .one(db)
        .await?)
}

/// Java `AdminUserServiceImpl#updateUserLogin`：记录登录 IP 与时间。
pub(crate) async fn update_login<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
    login_ip: &str,
    operator: Option<String>,
) -> Result<()> {
    let now = yudao_framework::common::util::time::now();
    Entity::update_many()
        .col_expr(Column::LoginIp, Expr::value(login_ip))
        .col_expr(Column::LoginDate, Expr::value(now))
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(Column::UpdateTime, Expr::value(now))
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?;
    Ok(())
}

// ---- 管理接口：带数据范围（`system_users` 的 `dept_id`、`id` 列）----

use std::collections::HashMap;

use chrono::NaiveDateTime;
use sea_orm::{ActiveValue::Set, PaginatorTrait, QueryOrder};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::datapermission::DataScope;
use yudao_framework::db::{mark_deleted, mark_deleted_by};
use yudao_framework::web::paginate;

use crate::dict::dict_type::repo::between;
use crate::entity::user::ActiveModel;
use crate::entity::user_post;

/// 数据范围的部门编号含 `null` 时报系统异常（见 [`DataScope::users_condition`]）。
fn scoped(tenant: &TenantCtx, scope: &DataScope) -> Result<sea_orm::Select<Entity>> {
    Ok(Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(scope.users_condition(Column::DeptId, Column::Id)?)
        .filter(not_deleted(Entity)))
}

pub(crate) async fn select_by_id_scoped<C: ConnectionTrait>(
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

/// Java `selectByMobile` / `selectByEmail` / `selectByUsername` 的通用形态（带数据范围）。
pub(crate) async fn select_one_by<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    column: Column,
    value: &str,
) -> Result<Option<Model>> {
    select_one(scoped(tenant, scope)?.filter(column.eq(value)), db).await
}

pub(crate) struct UserPageQuery {
    pub username: Option<String>,
    pub mobile: Option<String>,
    pub status: Option<i32>,
    pub create_time: [Option<NaiveDateTime>; 2],
    pub dept_ids: Option<Vec<i64>>,
    pub user_ids: Option<Vec<i64>>,
}

/// Java `AdminUserMapper#selectPage(reqVO, deptIds, userIds)`，`ORDER BY id DESC`。
pub(crate) async fn select_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    page: PageParam,
    query: UserPageQuery,
) -> Result<PageResult<Model>> {
    let mut select = scoped(tenant, scope)?;
    if let Some(username) = query.username.filter(|value| has_text(value)) {
        select = select.filter(Column::Username.contains(username));
    }
    if let Some(mobile) = query.mobile.filter(|value| has_text(value)) {
        select = select.filter(Column::Mobile.contains(mobile));
    }
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    if let Some(dept_ids) = query.dept_ids.filter(|ids| !ids.is_empty()) {
        select = select.filter(Column::DeptId.is_in(dept_ids));
    }
    if let Some(user_ids) = query.user_ids.filter(|ids| !ids.is_empty()) {
        select = select.filter(Column::Id.is_in(user_ids));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// Java `selectListByStatus` / `selectListByDeptIds`（simple-list）：不含子部门，不排序。
pub(crate) async fn select_simple_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    status: i16,
    dept_id: Option<i64>,
) -> Result<Vec<Model>> {
    let mut select = scoped(tenant, scope)?.filter(Column::Status.eq(status));
    if let Some(dept_id) = dept_id {
        select = select.filter(Column::DeptId.eq(dept_id));
    }
    Ok(select.all(db).await?)
}

pub(crate) async fn select_list_by_nickname<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    nickname: &str,
) -> Result<Vec<Model>> {
    Ok(scoped(tenant, scope)?
        .filter(Column::Nickname.contains(nickname))
        .all(db)
        .await?)
}

pub(crate) async fn count<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
) -> Result<u64> {
    Ok(scoped(tenant, scope)?.count(db).await?)
}

/// 按编号取昵称（easy-trans 翻译用，不受数据范围约束）。
pub(crate) async fn select_nicknames<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
) -> Result<HashMap<i64, String>> {
    let scope = DataScope::Ignore("easy-trans 翻译时 Java 数据权限不生效");
    Ok(select_by_ids(db, tenant, &scope, ids)
        .await?
        .into_iter()
        .map(|user| (user.id, user.nickname))
        .collect())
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

/// `updateById`：只更新给出的列；租户或数据范围外影响 0 行。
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
        .filter(scope.users_condition(Column::DeptId, Column::Id)?)
        .filter(not_deleted(Entity))
        .exec(db)
        .await?
        .rows_affected)
}

pub(crate) async fn delete_by_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: i64,
    operator: Option<String>,
) -> Result<u64> {
    Ok(mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(scope.users_condition(Column::DeptId, Column::Id)?)
        .exec(db)
        .await?
        .rows_affected)
}

// ---- `system_user_post`：`UserPostDO extends BaseDO`，没有 `@TenantIgnore`，按租户隔离 ----

pub(crate) async fn select_post_ids_by_user_id<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
) -> Result<Vec<i64>> {
    Ok(user_post::Entity::find()
        .filter(user_post::Column::UserId.eq(user_id))
        .filter(tenant.condition(user_post::Column::TenantId))
        .filter(not_deleted(user_post::Entity))
        .order_by_asc(user_post::Column::Id)
        .all(db)
        .await?
        .into_iter()
        .map(|row| row.post_id)
        .collect())
}

pub(crate) async fn insert_user_posts<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    post_ids: &[i64],
    operator: Option<String>,
) -> Result<()> {
    if post_ids.is_empty() {
        return Ok(());
    }
    let now = yudao_framework::common::util::time::now();
    let tenant_id = tenant.insert_id()?;
    let rows = post_ids.iter().map(|post_id| user_post::ActiveModel {
        user_id: Set(user_id),
        post_id: Set(*post_id),
        creator: Set(operator.clone()),
        updater: Set(operator.clone()),
        create_time: Set(Some(now)),
        update_time: Set(Some(now)),
        tenant_id: Set(tenant_id),
        ..Default::default()
    });
    yudao_framework::db::insert_many(db, rows)
        .await?
        .exec(db)
        .await?;
    Ok(())
}

/// `post_ids` 为 `None` 时删除该用户的全部岗位关联。
pub(crate) async fn delete_user_posts<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    post_ids: Option<&[i64]>,
) -> Result<()> {
    let mut delete = mark_deleted(user_post::Entity::update_many())
        .filter(user_post::Column::UserId.eq(user_id))
        .filter(tenant.condition(user_post::Column::TenantId));
    if let Some(post_ids) = post_ids {
        if post_ids.is_empty() {
            return Ok(());
        }
        delete = delete.filter(user_post::Column::PostId.is_in(post_ids.iter().copied()));
    }
    delete.exec(db).await?;
    Ok(())
}
