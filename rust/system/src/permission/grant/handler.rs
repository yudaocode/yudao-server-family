//! Java `PermissionController`：角色菜单、角色数据范围、用户角色的分配。
//!
//! 分配后不吊销令牌；Rust 的权限判定每次查库，提交后立即生效（Java 依赖缓存失效）。

use yudao_framework::security::Authorize;

use axum::Router;
use axum::extract::State;
use axum::routing::{get, post};
use yudao_framework::Result;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{
    PermissionAssignRoleDataScopeReqVo, PermissionAssignRoleMenuReqVo,
    PermissionAssignUserRoleReqVo,
};
use super::service::{self, GrantService};
use crate::Ctx;
use crate::permission::role;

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
fn to_json(ids: &LongSet) -> Vec<JsonLong> {
    ids.ids().into_iter().map(JsonLong).collect()
}

/// 超级管理员角色返回全部菜单（含禁用）；角色不存在时为空集合。
#[utoipa::path(get, path = "/admin-api/system/permission/list-role-menus", tag = "管理后台 - 权限", summary = "获得角色拥有的菜单编号", params(("roleId" = i64, Query)), responses((status = 200, body = CommonResult<Vec<i64>>)))]
async fn get_role_menu_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<JsonLong>>> {
    let role_id = params.required_long("roleId")?;
    auth.has_permission("system:permission:assign-role-menu")
        .await?;
    let ids = GrantService::new(&ctx, &caller)
        .get_role_menu_list(role_id)
        .await?;
    Ok(CommonResult::success(Some(to_json(&ids))))
}

#[utoipa::path(post, path = "/admin-api/system/permission/assign-role-menu", tag = "管理后台 - 权限", summary = "赋予角色菜单", request_body = PermissionAssignRoleMenuReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn assign_role_menu(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PermissionAssignRoleMenuReqVo>,
) -> Result<CommonResult<bool>> {
    GrantService::new(&ctx, &caller)
        .assign_role_menu(req.role_id.unwrap_or_default(), req.menu_ids)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(post, path = "/admin-api/system/permission/assign-role-data-scope", tag = "管理后台 - 权限", summary = "赋予角色数据权限", request_body = PermissionAssignRoleDataScopeReqVo, responses((status = 200, body = CommonResult<bool>)))]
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

#[utoipa::path(get, path = "/admin-api/system/permission/list-user-roles", tag = "管理后台 - 权限", summary = "获得管理员拥有的角色编号列表", params(("userId" = i64, Query)), responses((status = 200, body = CommonResult<Vec<i64>>)))]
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

#[utoipa::path(post, path = "/admin-api/system/permission/assign-user-role", tag = "管理后台 - 权限", summary = "赋予用户角色", request_body = PermissionAssignUserRoleReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn assign_user_role(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PermissionAssignUserRoleReqVo>,
) -> Result<CommonResult<bool>> {
    GrantService::new(&ctx, &caller)
        .assign_user_role(
            req.user_id.unwrap_or_default(),
            &req.role_ids.unwrap_or_default(),
        )
        .await?;
    Ok(CommonResult::success(Some(true)))
}
