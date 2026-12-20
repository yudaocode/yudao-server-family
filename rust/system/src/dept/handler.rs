use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{DeptRespVo, DeptSaveReqVo, DeptSimpleRespVo};
use super::service;
use crate::Ctx;
use crate::support::Actor;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/dept/create",
                permission(post(create_dept), "system:dept:create"),
            )
            .route(
                "/system/dept/update",
                permission(put(update_dept), "system:dept:update"),
            )
            .route(
                "/system/dept/delete",
                permission(delete(delete_dept), "system:dept:delete"),
            )
            .route(
                "/system/dept/delete-list",
                permission(delete(delete_dept_list), "system:dept:delete"),
            )
            .route(
                "/system/dept/list",
                permission(get(get_dept_list), "system:dept:query"),
            )
            .route("/system/dept/list-all-simple", get(get_simple_dept_list))
            .route("/system/dept/simple-list", get(get_simple_dept_list))
            .route(
                "/system/dept/get",
                permission(get(get_dept), "system:dept:query"),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/system/dept/create", tag = "管理后台 - 部门", summary = "创建部门", request_body = DeptSaveReqVo)]
async fn create_dept(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DeptSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let actor = Actor::load(&ctx, caller).await?;
    let id = service::create_dept(
        &ctx.db,
        &actor.caller.tenant,
        &actor.scope,
        actor.caller.operator(),
        req,
    )
    .await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/dept/update", tag = "管理后台 - 部门", summary = "更新部门", request_body = DeptSaveReqVo)]
async fn update_dept(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DeptSaveReqVo>,
) -> Result<CommonResult<bool>> {
    let actor = Actor::load(&ctx, caller).await?;
    service::update_dept(
        &ctx.db,
        &actor.caller.tenant,
        &actor.scope,
        actor.caller.operator(),
        req,
    )
    .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/dept/delete", tag = "管理后台 - 部门", summary = "删除部门", params(("id" = i64, Query)))]
async fn delete_dept(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    let actor = Actor::load(&ctx, caller).await?;
    service::delete_dept(&ctx.db, &actor.caller.tenant, &actor.scope, id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/dept/delete-list", tag = "管理后台 - 部门", summary = "批量删除部门", params(("ids" = Vec<i64>, Query)))]
async fn delete_dept_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    let actor = Actor::load(&ctx, caller).await?;
    service::delete_dept_list(&ctx.db, &actor.caller.tenant, &actor.scope, &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/dept/list", tag = "管理后台 - 部门", summary = "获取部门列表", params(("name" = Option<String>, Query), ("status" = Option<i32>, Query)))]
async fn get_dept_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<DeptRespVo>>> {
    let name = params.prop_string("name");
    let status = params.prop_i32("status")?;
    let actor = Actor::load(&ctx, caller).await?;
    let list = service::get_dept_list(
        &ctx.db,
        &actor.caller.tenant,
        &actor.scope,
        name.as_deref(),
        status,
    )
    .await?;
    Ok(CommonResult::success(Some(
        list.into_iter().map(Into::into).collect(),
    )))
}

/// 只包含开启的部门，前端自行建树。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/dept/simple-list",
    tag = "管理后台 - 部门",
    summary = "获取部门精简信息列表"
)]
async fn get_simple_dept_list(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<Vec<DeptSimpleRespVo>>> {
    let actor = Actor::load(&ctx, caller).await?;
    let list = service::get_dept_list(
        &ctx.db,
        &actor.caller.tenant,
        &actor.scope,
        None,
        Some(common_status::ENABLE.into()),
    )
    .await?;
    Ok(CommonResult::success(Some(
        list.into_iter().map(Into::into).collect(),
    )))
}

#[utoipa::path(get, path = "/admin-api/system/dept/get", tag = "管理后台 - 部门", summary = "获得部门信息", params(("id" = i64, Query)))]
async fn get_dept(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<DeptRespVo>> {
    let id = params.required_long("id")?;
    let actor = Actor::load(&ctx, caller).await?;
    let dept = service::get_dept(&ctx.db, &actor.caller.tenant, &actor.scope, id).await?;
    Ok(CommonResult::success(dept.map(Into::into)))
}
