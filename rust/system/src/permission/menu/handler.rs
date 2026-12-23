use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{MenuRespVo, MenuSaveVo, MenuSimpleRespVo};
use super::service::MenuService;
use crate::Ctx;
use crate::permission::service::filter_disable_menus;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/menu/create",
                post(permission(create_menu, "system:menu:create")),
            )
            .route(
                "/system/menu/update",
                put(permission(update_menu, "system:menu:update")),
            )
            .route("/system/menu/delete", delete(delete_menu))
            .route("/system/menu/delete-list", delete(delete_menu_list))
            .route("/system/menu/list", get(get_menu_list))
            .route("/system/menu/list-all-simple", get(get_simple_menu_list))
            .route("/system/menu/simple-list", get(get_simple_menu_list))
            .route("/system/menu/get", get(get_menu)),
    )
}

#[utoipa::path(post, path = "/admin-api/system/menu/create", tag = "管理后台 - 菜单", summary = "创建菜单", request_body = MenuSaveVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_menu(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MenuSaveVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = MenuService::new(&ctx, &caller).create_menu(req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/menu/update", tag = "管理后台 - 菜单", summary = "修改菜单", request_body = MenuSaveVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_menu(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MenuSaveVo>,
) -> Result<CommonResult<bool>> {
    MenuService::new(&ctx, &caller).update_menu(req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/menu/delete", tag = "管理后台 - 菜单", summary = "删除菜单", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_menu(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:menu:delete").await?;
    MenuService::new(&ctx, &caller).delete_menu(id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/menu/delete-list", tag = "管理后台 - 菜单", summary = "批量删除菜单", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_menu_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("system:menu:delete").await?;
    MenuService::new(&ctx, &caller)
        .delete_menu_list(&ids)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/menu/list",
    tag = "管理后台 - 菜单",
    summary = "获取菜单列表",
    params(
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    ),
    responses((status = 200, body = CommonResult<Vec<MenuRespVo>>))
)]
async fn get_menu_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<MenuRespVo>>> {
    let name = params.prop_string("name");
    let status = params.prop_i32("status")?;
    auth.has_permission("system:menu:query").await?;
    let mut list = MenuService::new(&ctx, &caller)
        .get_menu_list_by_tenant(name.as_deref(), status)
        .await?;
    list.sort_by_key(|menu| menu.sort);
    Ok(CommonResult::success(Some(
        list.into_iter().map(Into::into).collect(),
    )))
}

/// 只包含开启的菜单；超级管理员不受租户套餐限制。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/menu/simple-list",
    tag = "管理后台 - 菜单",
    summary = "获取菜单精简信息列表",
    responses((status = 200, body = CommonResult<Vec<MenuSimpleRespVo>>))
)]
async fn get_simple_menu_list(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<Vec<MenuSimpleRespVo>>> {
    let list = MenuService::new(&ctx, &caller)
        .get_menu_list_by_tenant(None, Some(common_status::ENABLE.into()))
        .await?;
    let mut list = filter_disable_menus(list);
    list.sort_by_key(|menu| menu.sort);
    Ok(CommonResult::success(Some(
        list.into_iter()
            .map(|menu| MenuSimpleRespVo {
                id: JsonLong(menu.id),
                name: menu.name,
                parent_id: JsonLong(menu.parent_id),
                r#type: menu.r#type.into(),
            })
            .collect(),
    )))
}

#[utoipa::path(get, path = "/admin-api/system/menu/get", tag = "管理后台 - 菜单", summary = "获取菜单信息", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<MenuRespVo>)))]
async fn get_menu(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<MenuRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:menu:query").await?;
    let menu = MenuService::new(&ctx, &caller).get_menu(id).await?;
    Ok(CommonResult::success(menu.map(Into::into)))
}
