//! Java `PermissionController`：角色菜单、角色数据范围、用户角色的分配。
//!
//! 分配后不吊销令牌；Rust 的权限判定每次查库，提交后立即生效（Java 依赖缓存失效）。

use yudao_framework::security::Authorize;

use axum::Router;
use axum::extract::State;
use axum::routing::{get, post};
use sea_orm::sea_query::LockType;
use sea_orm::{ConnectionTrait, TransactionTrait};
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::java_set::JavaLongSet;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{
    PermissionAssignRoleDataScopeReqVo, PermissionAssignRoleMenuReqVo,
    PermissionAssignUserRoleReqVo,
};
use super::service;
use crate::Ctx;
use crate::entity::menu;
use crate::enums::role_code;
use crate::permission::role;
use crate::permission::service::menus_by_ids;
use crate::tenant::service as tenant_service;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/permission/list-role-menus",
                get(get_role_menu_list),
            )
            .route(
                "/system/permission/assign-role-menu",
                post(permission(
                    assign_role_menu,
                    "system:permission:assign-role-menu",
                )),
            )
            .route(
                "/system/permission/assign-role-data-scope",
                post(permission(
                    assign_role_data_scope,
                    "system:permission:assign-role-data-scope",
                )),
            )
            .route(
                "/system/permission/list-user-roles",
                get(get_user_role_list),
            )
            .route(
                "/system/permission/assign-user-role",
                post(permission(
                    assign_user_role,
                    "system:permission:assign-user-role",
                )),
            ),
    )
}

/// Java 返回 `Set<Long>`（`HashSet`），按其遍历顺序输出。
fn to_json(ids: &JavaLongSet) -> Vec<JsonLong> {
    ids.ids().into_iter().map(JsonLong).collect()
}

/// 超级管理员角色返回全部菜单（含禁用）；角色不存在时为空集合。
#[utoipa::path(get, path = "/admin-api/system/permission/list-role-menus", tag = "管理后台 - 权限", summary = "获得角色拥有的菜单编号", params(("roleId" = i64, Query)))]
async fn get_role_menu_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<JsonLong>>> {
    let role_id = params.required_long("roleId")?;
    auth.has_permission("system:permission:assign-role-menu")
        .await?;
    let role = role::repo::select_by_id(&ctx.db, &caller.tenant, role_id).await?;
    let ids = match role {
        Some(role) if role.code == role_code::SUPER_ADMIN => JavaLongSet::from_ids(
            menus_by_ids(&ctx.db, &all_menu_ids(&ctx.db).await?)
                .await?
                .into_iter()
                .map(|menu| menu.id),
        ),
        _ => service::get_role_menu_ids(&ctx.db, &caller.tenant, role_id).await?,
    };
    Ok(CommonResult::success(Some(to_json(&ids))))
}

async fn all_menu_ids<C: ConnectionTrait>(db: &C) -> Result<Vec<i64>> {
    use sea_orm::{EntityTrait, QueryFilter};
    Ok(menu::Entity::find()
        .filter(yudao_framework::db::not_deleted(menu::Entity))
        .all(db)
        .await?
        .into_iter()
        .map(|menu| menu.id)
        .collect())
}

/// 先按当前租户的套餐静默剔除不可用的菜单（Java `handleTenantMenu` 的 `removeIf(!contains)`：请求里的 `null`
/// 只在套餐菜单也含 `null` 时保留，随后插入失败），再按差集分配。
#[utoipa::path(post, path = "/admin-api/system/permission/assign-role-menu", tag = "管理后台 - 权限", summary = "赋予角色菜单", request_body = PermissionAssignRoleMenuReqVo)]
async fn assign_role_menu(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PermissionAssignRoleMenuReqVo>,
) -> Result<CommonResult<bool>> {
    let mut menu_ids = req.menu_ids.ok_or_else(|| {
        Error::internal("menuIds 为 null（Java 在 removeIf 处 NullPointerException）")
    })?;
    let tenant_id = caller.tenant.insert_id()?;
    // 租户和套餐的共享锁保持到分配提交，避免套餐缩减后按旧清单再次授予菜单。
    let txn = ctx.db.begin().await?;
    let allowed =
        match tenant_service::get_tenant_menu_ids(&txn, tenant_id, Some(LockType::Share)).await? {
            Some(allowed) => allowed,
            None => JavaLongSet::from_ids(all_menu_ids(&txn).await?),
        };
    menu_ids.retain(|id| allowed.members().contains(id));
    service::assign_role_menu(
        &txn,
        &caller.tenant,
        caller.operator(),
        req.role_id.unwrap_or_default(),
        &menu_ids,
    )
    .await?;
    txn.commit().await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(post, path = "/admin-api/system/permission/assign-role-data-scope", tag = "管理后台 - 权限", summary = "赋予角色数据权限", request_body = PermissionAssignRoleDataScopeReqVo)]
async fn assign_role_data_scope(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PermissionAssignRoleDataScopeReqVo>,
) -> Result<CommonResult<bool>> {
    role::service::RoleService::new(&ctx, &caller)
        .update_role_data_scope(
            req.role_id.unwrap_or_default(),
            req.data_scope.unwrap_or_default() as i16,
            req.data_scope_dept_ids.as_ref(),
        )
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/permission/list-user-roles", tag = "管理后台 - 权限", summary = "获得管理员拥有的角色编号列表", params(("userId" = i64, Query)))]
async fn get_user_role_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<JsonLong>>> {
    let user_id = params.required_long("userId")?;
    auth.has_permission("system:permission:assign-user-role")
        .await?;
    let ids = service::get_user_role_ids(&ctx.db, &caller.tenant, user_id).await?;
    Ok(CommonResult::success(Some(to_json(&ids))))
}

#[utoipa::path(post, path = "/admin-api/system/permission/assign-user-role", tag = "管理后台 - 权限", summary = "赋予用户角色", request_body = PermissionAssignUserRoleReqVo)]
async fn assign_user_role(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PermissionAssignUserRoleReqVo>,
) -> Result<CommonResult<bool>> {
    let txn = ctx.db.begin().await?;
    service::assign_user_role(
        &txn,
        &caller.tenant,
        caller.operator(),
        req.user_id.unwrap_or_default(),
        &req.role_ids.unwrap_or_default(),
    )
    .await?;
    txn.commit().await?;
    Ok(CommonResult::success(Some(true)))
}
