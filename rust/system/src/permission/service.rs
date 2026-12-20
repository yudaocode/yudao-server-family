//! 权限判定，对应 Java `PermissionServiceImpl`、`RoleServiceImpl#hasAnySuperAdmin`、`MenuServiceImpl`。
//!
//! 与 Java 的差异：Java 用 Spring Cache（`user_role_ids`、`role`、`permission_menu_ids`、`menu_role_ids`）
//! 缓存 1 小时；这里每次查库，角色、授权变更提交后立即生效。

use std::collections::{HashMap, HashSet};

use sea_orm::{ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder};
use yudao_framework::Result;
use yudao_framework::db::not_deleted;
use yudao_framework::tenant::TenantCtx;

use yudao_framework::datapermission::DeptDataPermission;

use crate::entity::{menu, role, role_menu, user_role};
use crate::enums::{common_status, data_scope, menu_type, role_code};
use crate::support::parse_long_set;

/// 用户在租户内的角色编号，对应 `UserRoleMapper#selectListByUserId`。
pub(crate) async fn user_role_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
) -> Result<Vec<i64>> {
    Ok(user_role::Entity::find()
        .filter(user_role::Column::UserId.eq(user_id))
        .filter(tenant.condition(user_role::Column::TenantId))
        .filter(not_deleted(user_role::Entity))
        .order_by_asc(user_role::Column::Id)
        .all(db)
        .await?
        .into_iter()
        .map(|row| row.role_id)
        .collect())
}

/// 租户内的角色，对应 `RoleMapper#selectByIds`。
pub(crate) async fn roles_by_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
) -> Result<Vec<role::Model>> {
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    Ok(role::Entity::find()
        .filter(role::Column::Id.is_in(ids.iter().copied()))
        .filter(tenant.condition(role::Column::TenantId))
        .filter(not_deleted(role::Entity))
        .order_by_asc(role::Column::Id)
        .all(db)
        .await?)
}

/// 用户的启用角色，对应 `getEnableUserRoleListByUserIdFromCache`。
pub(crate) async fn enable_user_roles<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
) -> Result<Vec<role::Model>> {
    let ids = user_role_ids(db, tenant, user_id).await?;
    let mut roles = roles_by_ids(db, tenant, &ids).await?;
    roles.retain(|role| role.status == common_status::ENABLE);
    Ok(roles)
}

pub(crate) fn has_any_super_admin(roles: &[role::Model]) -> bool {
    roles.iter().any(|role| role.code == role_code::SUPER_ADMIN)
}

/// Java `PermissionServiceImpl#hasAnyPermissions`：
/// 1. 权限为空时通过；2. 没有启用角色时拒绝；3. 任一权限对应的菜单授予了用户任一角色时通过；
/// 4. 否则看是否有超级管理员角色。不看菜单状态，不按租户套餐过滤（与 Java 一致）。
pub(crate) async fn has_any_permissions<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    permissions: &[&str],
) -> Result<bool> {
    if permissions.is_empty() {
        return Ok(true);
    }
    let roles = enable_user_roles(db, tenant, user_id).await?;
    if roles.is_empty() {
        return Ok(false);
    }
    let role_ids: Vec<i64> = roles.iter().map(|role| role.id).collect();
    for permission in permissions {
        let menu_ids: Vec<i64> = menu::Entity::find()
            .filter(menu::Column::Permission.eq(*permission))
            .filter(not_deleted(menu::Entity))
            .all(db)
            .await?
            .into_iter()
            .map(|menu| menu.id)
            .collect();
        if menu_ids.is_empty() {
            continue;
        }
        let granted = role_menu::Entity::find()
            .filter(role_menu::Column::MenuId.is_in(menu_ids))
            .filter(role_menu::Column::RoleId.is_in(role_ids.iter().copied()))
            .filter(tenant.condition(role_menu::Column::TenantId))
            .filter(not_deleted(role_menu::Entity))
            .one(db)
            .await?;
        if granted.is_some() {
            return Ok(true);
        }
    }
    Ok(has_any_super_admin(&roles))
}

/// Java `hasAnyRoles`：启用角色的编码包含任一给定编码。
pub(crate) async fn has_any_roles<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    codes: &[&str],
) -> Result<bool> {
    if codes.is_empty() {
        return Ok(true);
    }
    let roles = enable_user_roles(db, tenant, user_id).await?;
    Ok(roles.iter().any(|role| codes.contains(&role.code.as_str())))
}

/// Java `PermissionServiceImpl#getDeptDataPermission`（`@DataPermission(enable = false)`）：
/// 合并用户全部启用角色的数据范围；没有启用角色时只能看自己。
pub(crate) async fn get_dept_data_permission<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
) -> Result<DeptDataPermission> {
    let mut result = DeptDataPermission::default();
    let roles = enable_user_roles(db, tenant, user_id).await?;
    if roles.is_empty() {
        result.self_ = true;
        return Ok(result);
    }
    let mut user_dept: Option<Option<i64>> = None;
    for role in &roles {
        let scope = role.data_scope;
        if matches!(
            scope,
            data_scope::DEPT_CUSTOM | data_scope::DEPT_ONLY | data_scope::DEPT_AND_CHILD
        ) && user_dept.is_none()
        {
            let user = crate::user::repo::select_by_id(db, tenant, user_id).await?;
            user_dept = Some(user.and_then(|user| user.dept_id));
        }
        let dept_id = user_dept.flatten();
        match scope {
            data_scope::ALL => result.all = true,
            data_scope::DEPT_CUSTOM => {
                result
                    .dept_ids
                    .extend(parse_long_set(Some(&role.data_scope_dept_ids)));
                result.dept_ids.extend(dept_id);
            }
            data_scope::DEPT_ONLY => result.dept_ids.extend(dept_id),
            data_scope::DEPT_AND_CHILD => {
                if let Some(dept_id) = dept_id {
                    result.dept_ids.extend(
                        crate::dept::dept::service::get_child_dept_ids(db, tenant, dept_id).await?,
                    );
                    result.dept_ids.insert(dept_id);
                }
            }
            data_scope::SELF => result.self_ = true,
            other => tracing::error!(role_id = role.id, data_scope = other, "未知的数据范围"),
        }
    }
    Ok(result)
}

/// Java `getRoleMenuListByRoleId`：超级管理员取全部菜单编号，否则取角色授予的菜单编号。
pub(crate) async fn role_menu_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    roles: &[role::Model],
) -> Result<Vec<i64>> {
    if roles.is_empty() {
        return Ok(Vec::new());
    }
    if has_any_super_admin(roles) {
        return Ok(menu::Entity::find()
            .filter(not_deleted(menu::Entity))
            .order_by_asc(menu::Column::Id)
            .all(db)
            .await?
            .into_iter()
            .map(|menu| menu.id)
            .collect());
    }
    let mut ids: Vec<i64> = role_menu::Entity::find()
        .filter(role_menu::Column::RoleId.is_in(roles.iter().map(|role| role.id)))
        .filter(tenant.condition(role_menu::Column::TenantId))
        .filter(not_deleted(role_menu::Entity))
        .order_by_asc(role_menu::Column::Id)
        .all(db)
        .await?
        .into_iter()
        .map(|row| row.menu_id)
        .collect();
    let mut seen = HashSet::new();
    ids.retain(|id| seen.insert(*id));
    Ok(ids)
}

/// Java `MenuServiceImpl#getMenuList(ids)`：按主键升序（MySQL `IN` 查询的自然顺序）。
pub(crate) async fn menus_by_ids<C: ConnectionTrait>(
    db: &C,
    ids: &[i64],
) -> Result<Vec<menu::Model>> {
    let mut result = Vec::new();
    for chunk in ids.chunks(1000) {
        result.extend(
            menu::Entity::find()
                .filter(menu::Column::Id.is_in(chunk.iter().copied()))
                .filter(not_deleted(menu::Entity))
                .all(db)
                .await?,
        );
    }
    result.sort_by_key(|menu| menu.id);
    result.dedup_by_key(|menu| menu.id);
    Ok(result)
}

/// Java `MenuServiceImpl#filterDisableMenus`：剔除自身禁用、父菜单不在列表中或父菜单被剔除的菜单。
pub(crate) fn filter_disable_menus(menus: Vec<menu::Model>) -> Vec<menu::Model> {
    let by_id: HashMap<i64, &menu::Model> = menus.iter().map(|menu| (menu.id, menu)).collect();
    let mut disabled: HashMap<i64, bool> = HashMap::new();
    fn is_disabled(
        node: &menu::Model,
        by_id: &HashMap<i64, &menu::Model>,
        cache: &mut HashMap<i64, bool>,
        depth: usize,
    ) -> bool {
        if let Some(result) = cache.get(&node.id) {
            return *result;
        }
        let result = if node.status == common_status::DISABLE || depth > by_id.len() {
            true
        } else if node.parent_id == menu_type::ID_ROOT {
            false
        } else {
            match by_id.get(&node.parent_id) {
                Some(parent) => is_disabled(parent, by_id, cache, depth + 1),
                None => true,
            }
        };
        cache.insert(node.id, result);
        result
    }
    let keep: Vec<bool> = menus
        .iter()
        .map(|menu| !is_disabled(menu, &by_id, &mut disabled, 0))
        .collect();
    menus
        .into_iter()
        .zip(keep)
        .filter_map(|(menu, keep)| keep.then_some(menu))
        .collect()
}

#[cfg(test)]
mod tests {
    use chrono::NaiveDateTime;

    use super::filter_disable_menus;
    use crate::entity::menu::Model;

    fn menu(id: i64, parent_id: i64, status: i16) -> Model {
        Model {
            id,
            name: format!("m{id}"),
            permission: String::new(),
            r#type: 2,
            sort: 0,
            parent_id,
            path: None,
            icon: None,
            component: None,
            component_name: None,
            status,
            visible: true,
            keep_alive: true,
            always_show: true,
            creator: None,
            create_time: NaiveDateTime::default(),
            updater: None,
            update_time: NaiveDateTime::default(),
        }
    }

    #[test]
    fn filter_disable_menus_follows_java() {
        let menus = vec![
            menu(1, 0, 0),
            menu(2, 1, 0),
            menu(3, 1, 1),
            menu(4, 3, 0),
            menu(5, 99, 0),
            menu(6, 0, 1),
            menu(7, 6, 0),
        ];
        let kept: Vec<i64> = filter_disable_menus(menus)
            .iter()
            .map(|menu| menu.id)
            .collect();
        assert_eq!(kept, vec![1, 2]);
    }
}

// ---- 授权的写入，对应 Java `PermissionServiceImpl` 的 assign/process 方法 ----

mod write {
    use std::collections::BTreeSet;

    use sea_orm::{ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter};
    use yudao_framework::Result;
    use yudao_framework::db::{mark_deleted, not_deleted};
    use yudao_framework::tenant::TenantCtx;

    use crate::entity::{role_menu, user_role};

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
        let existing: BTreeSet<i64> = super::user_role_ids(db, tenant, user_id)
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

    /// Java `processUserDeleted`：删除用户的角色关联。
    pub(crate) async fn process_user_deleted<C: ConnectionTrait>(
        db: &C,
        tenant: &TenantCtx,
        user_id: i64,
    ) -> Result<()> {
        mark_deleted(user_role::Entity::update_many())
            .filter(user_role::Column::UserId.eq(user_id))
            .filter(tenant.condition(user_role::Column::TenantId))
            .exec(db)
            .await?;
        Ok(())
    }

    /// Java `processRoleDeleted`：删除角色的用户关联与菜单关联。
    pub(crate) async fn process_role_deleted<C: ConnectionTrait>(
        db: &C,
        tenant: &TenantCtx,
        role_id: i64,
    ) -> Result<()> {
        mark_deleted(user_role::Entity::update_many())
            .filter(user_role::Column::RoleId.eq(role_id))
            .filter(tenant.condition(user_role::Column::TenantId))
            .exec(db)
            .await?;
        mark_deleted(role_menu::Entity::update_many())
            .filter(role_menu::Column::RoleId.eq(role_id))
            .filter(tenant.condition(role_menu::Column::TenantId))
            .exec(db)
            .await?;
        Ok(())
    }

    /// Java `processMenuDeleted`：删除当前租户内该菜单的角色关联（其它租户的关联不动，与 Java 一致）。
    pub(crate) async fn process_menu_deleted<C: ConnectionTrait>(
        db: &C,
        tenant: &TenantCtx,
        menu_id: i64,
    ) -> Result<()> {
        mark_deleted(role_menu::Entity::update_many())
            .filter(role_menu::Column::MenuId.eq(menu_id))
            .filter(tenant.condition(role_menu::Column::TenantId))
            .exec(db)
            .await?;
        Ok(())
    }

    /// Java `getUserRoleIdListByRoleId`：拥有任一角色的用户编号。
    pub(crate) async fn get_user_ids_by_role_ids<C: ConnectionTrait>(
        db: &C,
        tenant: &TenantCtx,
        role_ids: &[i64],
    ) -> Result<BTreeSet<i64>> {
        if role_ids.is_empty() {
            return Ok(BTreeSet::new());
        }
        Ok(user_role::Entity::find()
            .filter(user_role::Column::RoleId.is_in(role_ids.iter().copied()))
            .filter(tenant.condition(user_role::Column::TenantId))
            .filter(not_deleted(user_role::Entity))
            .all(db)
            .await?
            .into_iter()
            .map(|row| row.user_id)
            .collect())
    }
}

pub(crate) use write::{
    assign_role_menu, assign_user_role, get_role_menu_ids, get_user_ids_by_role_ids,
    process_menu_deleted, process_role_deleted, process_user_deleted,
};
