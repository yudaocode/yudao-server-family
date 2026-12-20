//! 授权的写入，对应 Java `PermissionServiceImpl#assignRoleMenu`、`assignUserRole` 与
//! `RoleMenuMapper#selectListByRoleId`。

use std::collections::BTreeSet;

use sea_orm::{ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter};
use yudao_framework::Result;
use yudao_framework::db::{mark_deleted, not_deleted};
use yudao_framework::tenant::TenantCtx;

use crate::entity::{role_menu, user_role};
use crate::permission::service::user_role_ids;

/// 角色在租户内授予的菜单编号，对应 `RoleMenuMapper#selectListByRoleId`。
pub(crate) async fn get_role_menu_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    role_id: i64,
) -> Result<BTreeSet<i64>> {
    Ok(role_menu::Entity::find()
        .filter(role_menu::Column::RoleId.eq(role_id))
        .filter(tenant.condition(role_menu::Column::TenantId))
        .filter(not_deleted(role_menu::Entity))
        .all(db)
        .await?
        .into_iter()
        .map(|row| row.menu_id)
        .collect())
}

/// Java `assignRoleMenu`：按差集新增与删除，交集不动。不校验角色和菜单。
pub(crate) async fn assign_role_menu<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    role_id: i64,
    menu_ids: &BTreeSet<i64>,
) -> Result<()> {
    let existing = get_role_menu_ids(db, tenant, role_id).await?;
    let create: Vec<i64> = menu_ids.difference(&existing).copied().collect();
    let delete: Vec<i64> = existing.difference(menu_ids).copied().collect();
    if !create.is_empty() {
        let now = yudao_framework::common::util::time::now();
        let tenant_id = tenant.insert_id()?;
        let rows = create.iter().map(|menu_id| role_menu::ActiveModel {
            role_id: Set(role_id),
            menu_id: Set(*menu_id),
            creator: Set(operator.clone()),
            updater: Set(operator.clone()),
            create_time: Set(now),
            update_time: Set(now),
            tenant_id: Set(tenant_id),
            ..Default::default()
        });
        yudao_framework::db::insert_many(db, rows)
            .await?
            .exec(db)
            .await?;
    }
    if !delete.is_empty() {
        mark_deleted(role_menu::Entity::update_many())
            .filter(role_menu::Column::RoleId.eq(role_id))
            .filter(role_menu::Column::MenuId.is_in(delete))
            .filter(tenant.condition(role_menu::Column::TenantId))
            .exec(db)
            .await?;
    }
    Ok(())
}

/// Java `assignUserRole`：按差集新增与删除。不校验用户、角色是否存在或启用。
pub(crate) async fn assign_user_role<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    user_id: i64,
    role_ids: &BTreeSet<i64>,
) -> Result<()> {
    let existing: BTreeSet<i64> = user_role_ids(db, tenant, user_id)
        .await?
        .into_iter()
        .collect();
    let create: Vec<i64> = role_ids.difference(&existing).copied().collect();
    let delete: Vec<i64> = existing.difference(role_ids).copied().collect();
    if !create.is_empty() {
        let now = yudao_framework::common::util::time::now();
        let tenant_id = tenant.insert_id()?;
        let rows = create.iter().map(|role_id| user_role::ActiveModel {
            user_id: Set(user_id),
            role_id: Set(*role_id),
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
    }
    if !delete.is_empty() {
        mark_deleted(user_role::Entity::update_many())
            .filter(user_role::Column::UserId.eq(user_id))
            .filter(user_role::Column::RoleId.is_in(delete))
            .filter(tenant.condition(user_role::Column::TenantId))
            .exec(db)
            .await?;
    }
    Ok(())
}
