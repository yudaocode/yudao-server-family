//! 授权的写入，对应 Java `PermissionServiceImpl#assignRoleMenu`、`assignUserRole` 与
//! `RoleMenuMapper#selectListByRoleId`。
//!
//! 集合按 Java `Set<Long>` 处理（[`LongSet`]）：库里的关联经 `convertSet` 得 `HashSet`，新增与删除按 Hutool
//! `CollUtil.subtract` 的遍历顺序计算，新增的关联按该顺序批量插入（决定自增编号的先后）。请求里的 `null` 成员
//! 走到新增时，Java 插入 `NULL` 违反非空约束、整个事务回滚，这里在插入前按系统异常返回，同样不改库。

use sea_orm::sea_query::LockType;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
    TransactionTrait,
};
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::db::{mark_deleted, not_deleted};
use yudao_framework::security::Caller;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use crate::Ctx;
use crate::entity::{menu, role_menu, user_role};
use crate::enums::role_code;
use crate::permission::role;
use crate::permission::service::{menus_by_ids, user_role_ids};
use crate::tenant::service as tenant_service;

/// 管理接口的授权操作，写方法各开一个事务。
pub(crate) struct GrantService<'a> {
    ctx: &'a Ctx,
    caller: &'a Caller,
}

impl<'a> GrantService<'a> {
    pub(crate) fn new(ctx: &'a Ctx, caller: &'a Caller) -> Self {
        Self { ctx, caller }
    }

    /// 超级管理员角色返回全部菜单（含禁用）；角色不存在时为空集合。
    pub(crate) async fn get_role_menu_list(&self, role_id: i64) -> Result<LongSet> {
        let db = &self.ctx.db;
        let tenant = &self.caller.tenant;
        match role::repo::select_by_id(db, tenant, role_id).await? {
            Some(role) if role.code == role_code::SUPER_ADMIN => Ok(LongSet::from_ids(
                menus_by_ids(db, &all_menu_ids(db).await?)
                    .await?
                    .into_iter()
                    .map(|menu| menu.id),
            )),
            _ => get_role_menu_ids(db, tenant, role_id).await,
        }
    }

    /// 先按当前租户的套餐静默剔除不可用的菜单（Java `handleTenantMenu` 的 `removeIf(!contains)`：请求里的
    /// `null` 只在套餐菜单也含 `null` 时保留，随后插入失败），再按差集分配。
    pub(crate) async fn assign_role_menu(
        &self,
        role_id: i64,
        menu_ids: Option<LongSet>,
    ) -> Result<()> {
        let mut menu_ids = menu_ids.ok_or_else(|| {
            Error::internal("menuIds 为 null（Java 在 removeIf 处 NullPointerException）")
        })?;
        let tenant = &self.caller.tenant;
        let tenant_id = tenant.insert_id()?;
        // 租户和套餐的共享锁保持到分配提交，避免套餐缩减后按旧清单再次授予菜单。
        let txn = self.ctx.db.begin().await?;
        let share = Some(LockType::Share);
        let allowed = match tenant_service::get_tenant_menu_ids(&txn, tenant_id, share).await? {
            Some(allowed) => allowed,
            None => LongSet::from_ids(all_menu_ids(&txn).await?),
        };
        menu_ids.retain(|id| allowed.members().contains(id));
        assign_role_menu(&txn, tenant, self.caller.operator(), role_id, &menu_ids).await?;
        txn.commit().await?;
        Ok(())
    }

    pub(crate) async fn assign_user_role(&self, user_id: i64, role_ids: &LongSet) -> Result<()> {
        let txn = self.ctx.db.begin().await?;
        let operator = self.caller.operator();
        assign_user_role(&txn, &self.caller.tenant, operator, user_id, role_ids).await?;
        txn.commit().await?;
        Ok(())
    }
}

async fn all_menu_ids<C: ConnectionTrait>(db: &C) -> Result<Vec<i64>> {
    Ok(menu::Entity::find()
        .filter(not_deleted(menu::Entity))
        .all(db)
        .await?
        .into_iter()
        .map(|menu| menu.id)
        .collect())
}

/// 角色在租户内授予的菜单编号，对应 `RoleMenuMapper#selectListByRoleId` 后 `convertSet`。
pub(crate) async fn get_role_menu_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    role_id: i64,
) -> Result<LongSet> {
    Ok(LongSet::from_ids(
        role_menu::Entity::find()
            .filter(role_menu::Column::RoleId.eq(role_id))
            .filter(tenant.condition(role_menu::Column::TenantId))
            .filter(not_deleted(role_menu::Entity))
            .order_by_asc(role_menu::Column::Id)
            .all(db)
            .await?
            .into_iter()
            .map(|row| row.menu_id),
    ))
}

/// 用户在租户内的角色编号集合（`convertSet(userRoleMapper.selectListByUserId(userId))`）。
pub(crate) async fn get_user_role_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
) -> Result<LongSet> {
    Ok(LongSet::from_ids(user_role_ids(db, tenant, user_id).await?))
}

/// 新增的编号：含 `null` 时按 Java 插入 `NULL` 失败处理。
fn create_ids(create: &[Option<i64>], column: &str) -> Result<Vec<i64>> {
    create
        .iter()
        .map(|id| {
            id.ok_or_else(|| {
                Error::internal(format!(
                    "{column} 为 null（Java 批量插入违反非空约束，整体回滚）"
                ))
            })
        })
        .collect()
}

/// Java `assignRoleMenu`：按差集新增与删除，交集不动。不校验角色和菜单。
pub(crate) async fn assign_role_menu<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    role_id: i64,
    menu_ids: &LongSet,
) -> Result<()> {
    let existing = get_role_menu_ids(db, tenant, role_id).await?;
    let create = create_ids(&menu_ids.subtract(&existing), "menu_id")?;
    let delete: Vec<i64> = existing.subtract(menu_ids).into_iter().flatten().collect();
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
    role_ids: &LongSet,
) -> Result<()> {
    let existing = get_user_role_ids(db, tenant, user_id).await?;
    let create = create_ids(&role_ids.subtract(&existing), "role_id")?;
    let delete: Vec<i64> = existing.subtract(role_ids).into_iter().flatten().collect();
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
